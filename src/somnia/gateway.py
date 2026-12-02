"""The single budget-guarded path for model calls.

Every call has two separate durable facts (DECISIONS.md D044, D046; BUDGET.md):
  * billing -- the reservation: reserved -> settled | released | uncertain; uncertain -> settled (reconcile);
  * request -- a ``provider_requests`` row written with the reservation, BEFORE the send (identity + prompt).
    It is completed when a ``provider_calls`` row exists; it is resolved without a response only by an
    evidence-backed abandonment (``budget.abandon_request``).

All decisions about one LOGICAL request (run, request key) take the same transaction-scoped lock
(``lock_logical_request``): admission (reuse / block / reserve), the send permit, recording a response and
abandonment. So a response that commits while a replacement is deciding is either seen (reused) or waits
until the replacement has decided; it can never slip between two checks.

``ModelGateway.call``:
  1. fast path: a completed call for the logical request is reused, never re-sent;
  2. admission, under the lock (and the lease guard): re-check for a completed call (reuse); pause if the
     only receipt is operator-recorded -> ``OperatorReceiptOnly`` (D049); refuse if an
     earlier send is OUTSTANDING (no response, not released, not abandoned) -> ``RequestOutstanding``;
     otherwise reserve the upper bound and record the request identity;
  3. send permit, under the lock and the lease guard: refused if the lease was lost or the request was
     abandoned, so a sender that was fenced out (e.g. paused before sending) can never send later;
  4. send: the permit is ended in every case once the provider call has returned, with its outcome. While the
     hold is still 'reserved': definitively not sent -> release; outcome unknown -> 'uncertain', BillingUncertain.
     If a successor or operator already took the hold over, its billing is left untouched (D048);
  5. ``record_response`` persists the response exactly once in whatever billing state the hold is by then.

A2.1 (DECISIONS D065-D069):
  * every call has an execution owner: a sleep run (``CallContext``) or a reference run (``ReferenceCallContext``).
    A reference call is one immutable ``reference_call_attempts`` row (one per turn; no in-run resend), bound to
    its reservation; the database checks the live fenced lease at attempt, reservation and permit;
  * a send happens only if THIS caller inserted the new open permit (C02). A conflicting insert never authorizes a
    send: the caller re-reads durable state under the lock and either reuses a legitimate completed receipt or
    raises ``PermitNotAcquired``;
  * a reused receipt is validated against the caller's owner envelope, provider, model and mock flag;
  * a permit refused because the envelope tree froze after the reservation releases the hold as definitively
    unsent (no permit exists, so nothing was sent) and raises ``BudgetFrozen``. Billing release is not request
    resolution (C01): a reference run never resends that turn.

A2.1-R01 corrections (DECISIONS D071-D076):
  * a completed receipt is returned on the execution path only to the caller's live lease holder, for sleep and
    reference owners alike (C02). Read-only inspection uses ``completed_receipt``, which takes no lease;
  * a reference call with a whole-run deadline waits for the provider at most until that deadline. If the call is
    still pending, the caller stops waiting: the hold becomes 'uncertain' (never released), the send permit stays
    OPEN (the send is not claimed to have stopped), and ``DeadlineExceeded(sent=True)`` is raised. The provider
    thread keeps the only handle on the call; when it returns, its outcome is recorded once on a separate connection
    through the ordinary paths (``record_response`` / ``record_provider_error``). A deadline that passes before the
    permit releases the still-unsent hold and raises ``DeadlineExceeded(sent=False)``.

A2.1-R02 dispatch boundary (DECISIONS D077). A deadline-bounded call starts new provider work only through
**dispatch admission** (``_PendingSend``): the provider thread, holding the hand-over lock, marks the call dispatched
only if the caller is still waiting and the monotonic deadline has not passed. The deadline is re-checked at each
point where time can pass before that:
  * after the permit INSERT (which can wait on the envelope-root lock), inside its transaction, together with the
    caller's lease guard: past the deadline the permit rolls back and the hold is released as definitively unsent;
  * after the permit commits and before the provider thread starts: the provider is never invoked; the permit ends
    'not_sent' through ``record_provider_error`` (provenance kept; the hold released only if still 'reserved');
  * in the provider thread itself, so a thread scheduled late can never dispatch expired work; whichever of the
    thread and the waiting caller takes the lock first decides, once.
Only a call admitted before the deadline is "dispatched": if it is still running at the deadline the caller stops
waiting, its hold becomes uncertain and its permit stays open, and its outcome is recorded once when it returns.
When the provider actually receives a dispatched request is not observable locally; no real-time guarantee is made
about the short gap between dispatch admission and the provider's receipt.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Callable
from uuid import UUID

import psycopg

from . import budget
from .artifacts import ArtifactStore
from .contracts import GatewayConfig
from .errors import (BillingUncertain, BudgetFrozen, DeadlineExceeded, IntegrityFailure, InvalidRequestResolution,
                     LeaseLost, OperatorReceiptOnly, PermitNotAcquired, RequestOutstanding, TurnAlreadyAttempted,
                     translating)
from .hashing import hash_obj, sha256_text
from .interfaces import ModelProvider, ProviderNotSent, ProviderResponse

Hook = Callable[[str, dict], None]


@dataclass(frozen=True)
class CallContext:
    run_id: UUID
    stage: str
    stage_attempt_id: UUID
    envelope_id: UUID
    guard: Callable[[psycopg.Connection], None]
    fence: int | None = None
    worker_id: str | None = None


@dataclass(frozen=True)
class ReferenceCallContext:
    """A call made by the live lease holder of a reference run, for one turn (A2.1).

    ``deadline`` (a ``time.monotonic()`` instant) bounds how long this caller advances: the gateway refuses to start
    a send after it and stops waiting for a pending send at it. ``late_connect`` opens the separate connection on
    which a send that outlives the deadline is recorded; ``on_late`` receives a diagnostic dict once it has been."""
    run_id: UUID
    turn_ordinal: int
    envelope_id: UUID
    fence: int
    worker_id: str
    guard: Callable[[psycopg.Connection], None]
    deadline: float | None = None
    late_connect: Callable[[], psycopg.Connection] | None = None
    on_late: Callable[[dict], None] | None = None

    @property
    def stage(self) -> str:
        return f"reference-turn-{self.turn_ordinal}"


@dataclass(frozen=True)
class GatewayResult:
    text: str
    provider_call_id: UUID
    reused: bool


@dataclass(frozen=True)
class CompletionReceipt:
    """Durable receipt for a recorded response. ``created`` is False for a duplicate delivery;
    ``discrepancy_id`` is set only when THIS delivery opened a billing discrepancy."""
    provider_call_id: UUID
    created: bool
    reported_micro: int
    discrepancy_id: UUID | None


def lock_logical_request(conn: psycopg.Connection, run_id: UUID | None, request_key: str) -> None:
    """Serialize every decision about one logical request until the end of the current transaction."""
    conn.execute("SELECT lock_logical_request(%s, %s)", (run_id, request_key))


def _completed_call(conn: psycopg.Connection, run_id: UUID, request_key: str) -> dict[str, Any] | None:
    """The gateway's own receipt for the logical request. Operator-recorded responses complete their request
    and count for billing, but are never reused as model output (D048)."""
    return conn.execute("SELECT c.id, c.response_artifact, c.provider, c.model, c.is_mock, r.envelope_id"
                        " FROM provider_calls c JOIN reservations r ON r.id = c.reservation_id WHERE c.run_id = %s"
                        " AND c.request_key = %s AND NOT EXISTS (SELECT 1 FROM operator_recorded_responses o"
                        " WHERE o.provider_call_id = c.id) ORDER BY c.created_at LIMIT 1",
                        (run_id, request_key)).fetchone()


def completed_receipt(conn: psycopg.Connection, run_id: UUID, request_key: str) -> dict[str, Any] | None:
    """READ-ONLY inspection of the gateway's own receipt for a logical request. Takes no lease and authorizes
    nothing: the execution path (``ModelGateway.call``) returns a receipt only to the live lease holder."""
    return _completed_call(conn, run_id, request_key)


def _operator_receipt(conn: psycopg.Connection, run_id: UUID, request_key: str) -> dict[str, Any] | None:
    """An operator-recorded receipt for the logical request (D048/D049)."""
    return conn.execute("SELECT c.id, c.reservation_id FROM provider_calls c JOIN operator_recorded_responses o"
                        " ON o.provider_call_id = c.id WHERE c.run_id = %s AND c.request_key = %s"
                        " ORDER BY c.created_at LIMIT 1", (run_id, request_key)).fetchone()


def outstanding_request(conn: psycopg.Connection, run_id: UUID, request_key: str) -> dict[str, Any] | None:
    """An earlier send of this request that may still produce (or may already have billed) a response."""
    return conn.execute(
        "SELECT q.reservation_id, r.state FROM provider_requests q JOIN reservations r ON r.id = q.reservation_id"
        " WHERE q.run_id = %s AND q.request_key = %s AND r.state <> 'released'"
        " AND NOT EXISTS (SELECT 1 FROM provider_calls c WHERE c.reservation_id = q.reservation_id)"
        " AND NOT EXISTS (SELECT 1 FROM provider_request_abandonments a WHERE a.reservation_id = q.reservation_id)"
        " ORDER BY q.created_at LIMIT 1", (run_id, request_key)).fetchone()


def reported_usage_micro(pricing_snapshot: dict[str, Any], resp: ProviderResponse) -> int:
    """Cost of the provider-reported usage at the pricing recorded with the reservation."""
    return (resp.input_tokens * int(pricing_snapshot["input_micro_per_token"])
            + resp.output_tokens * int(pricing_snapshot["output_micro_per_token"]))


@dataclass(frozen=True)
class OperatorRecord:
    """Who recorded a response that reached the operator instead of the gateway, and on what evidence."""
    actor: str
    evidence: str


def record_provider_error(conn: psycopg.Connection, reservation_id: UUID, *, outcome: str, note: str) -> str:
    """The sender's provider call returned an error. Ends the send permit with ``outcome`` ('not_sent' or
    'outcome_unknown') and returns the hold's billing state afterwards. No lease is required: this is evidence.

    Billing is changed only while the hold is still 'reserved' (its owner never lost it): not_sent releases it,
    outcome_unknown marks it uncertain. Once a successor marked it uncertain, or an operator reconciled it,
    the billing record, the residual hold and the request's outstanding status are left exactly as they are:
    the error is recorded on the permit for the operator, and an unknown outcome (e.g. a timeout) never
    resolves the request, so it never authorizes another send (D048)."""
    if outcome not in ("not_sent", "outcome_unknown"):
        raise ValueError(f"unknown provider error outcome {outcome!r}")
    with translating(), conn.transaction():
        ident = conn.execute("SELECT run_id, request_key FROM provider_requests WHERE reservation_id = %s",
                             (reservation_id,)).fetchone()
        lock_logical_request(conn, ident["run_id"], ident["request_key"])
        state = conn.execute("SELECT state FROM reservations WHERE id = %s FOR UPDATE",
                             (reservation_id,)).fetchone()["state"]
        conn.execute("UPDATE provider_request_sends SET ended_at = clock_timestamp(), outcome = %s, end_note = %s"
                     " WHERE reservation_id = %s AND ended_at IS NULL", (outcome, note, reservation_id))
        if state == "reserved":
            if outcome == "not_sent":
                budget.release_unsent(conn, reservation_id, note=f"provider rejected before acceptance: {note}")
                return "released"
            budget.mark_uncertain(conn, reservation_id, note=note)
            return "uncertain"
        return state


def record_response(conn: psycopg.Connection, artifacts: ArtifactStore, reservation_id: UUID,
                    resp: ProviderResponse, *, operator: OperatorRecord | None = None) -> CompletionReceipt:
    """Persist a provider response for a recorded request exactly once, in any billing state.

    No lease is required: a worker whose lease expired still holds the evidence and must record it (it remains
    unable to commit the stage). Runs under the logical-request lock. Recording ends the send permit and
    releases any residual hold (database triggers). Outcomes by the hold's billing state:
      reserved  -> settle with the reported usage (the normal path);
      uncertain -> reconcile with the reported usage (the hold was orphaned while the call was in flight);
      settled / released (an operator reconciled first, or the hold was released) -> keep the operator's
        record; if its amount differs from the reported usage, open a billing discrepancy, which applies
        the difference to the ledger once and freezes new spending in the envelope tree until resolved.
    A duplicate delivery of the same response returns the existing receipt and changes nothing; a
    different response for the same request raises IntegrityFailure and changes nothing.

    ``operator`` marks a response that reached an operator rather than the gateway (``budget record-response``).
    It is required for a request created before 0003, whose prompt was never stored: the call is then recorded
    with no prompt ("prompt not recorded") instead of an invented one. Operator-recorded responses settle
    billing and complete the request exactly like the gateway's, but are never reused as model output (D048).

    Reported token counts must each be nonnegative (zero is valid). A negative count is rejected here, before
    anything is written -- even when the weighted total would be zero or positive -- and again by PostgreSQL
    (D049)."""
    for name, value in (("input_tokens", resp.input_tokens), ("output_tokens", resp.output_tokens)):
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise ValueError(f"reported {name} must be a nonnegative integer, got {value!r}; nothing was recorded")
    with translating(), conn.transaction():
        ident = conn.execute("SELECT run_id, request_key FROM provider_requests WHERE reservation_id = %s",
                             (reservation_id,)).fetchone()
        if ident is None:
            raise LookupError(f"no recorded provider request for reservation {reservation_id}")
        lock_logical_request(conn, ident["run_id"], ident["request_key"])
        q = conn.execute(
            "SELECT q.*, r.state, r.actual_micro, r.envelope_id, r.pricing_snapshot FROM provider_requests q"
            " JOIN reservations r ON r.id = q.reservation_id WHERE q.reservation_id = %s FOR UPDATE OF r",
            (reservation_id,)).fetchone()
        reported = reported_usage_micro(q["pricing_snapshot"], resp)
        r_sha = artifacts.put(conn, resp.text.encode("utf-8"), media_type="application/json",
                              origin="mock" if q["is_mock"] else "observed")
        existing = conn.execute("SELECT id, response_artifact, input_tokens, output_tokens, request_id FROM provider_calls"
                                " WHERE reservation_id = %s", (reservation_id,)).fetchone()
        if existing is not None:
            same = (existing["response_artifact"], existing["input_tokens"], existing["output_tokens"],
                    existing["request_id"]) == (r_sha, resp.input_tokens, resp.output_tokens, resp.request_id)
            if not same:
                raise IntegrityFailure(f"a different response is already recorded for reservation {reservation_id}")
            return CompletionReceipt(existing["id"], False, reported, None)
        if q["prompt_artifact"] is None and operator is None:
            raise IntegrityFailure(f"request {reservation_id} predates prompt recording; an operator must record its"
                                   " response with `somnia budget record-response` (prompt stays unrecorded)")
        call_id = conn.execute(
            "INSERT INTO provider_calls (reservation_id, run_id, stage_attempt_id, request_key, provider, model,"
            " is_mock, prompt_artifact, response_artifact, input_tokens, output_tokens, request_id)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (reservation_id, q["run_id"], q["stage_attempt_id"], q["request_key"], q["provider"], q["model"],
             q["is_mock"], q["prompt_artifact"], r_sha, resp.input_tokens, resp.output_tokens, resp.request_id),
        ).fetchone()["id"]
        if operator is not None:
            conn.execute("INSERT INTO operator_recorded_responses (provider_call_id, reservation_id, actor, evidence,"
                         " prompt_recorded) VALUES (%s, %s, %s, %s, %s)",
                         (call_id, reservation_id, operator.actor, operator.evidence, q["prompt_artifact"] is not None))
        discrepancy = None
        if q["state"] == "reserved":
            budget.settle(conn, reservation_id, actual_micro=reported, request_id=resp.request_id)
        elif q["state"] == "uncertain":
            budget.reconcile(conn, reservation_id, actual_micro=reported, request_id=resp.request_id,
                             note="provider-reported usage recorded by the original caller after its lease was lost")
        elif (q["actual_micro"] or 0) != reported:
            discrepancy = conn.execute(
                "INSERT INTO billing_discrepancies (reservation_id, provider_call_id, envelope_id, root_envelope_id,"
                " operator_micro, reported_micro, delta_micro, status)"
                " VALUES (%s, %s, %s, envelope_root(%s), %s, %s, %s, 'open') RETURNING id",
                (reservation_id, call_id, q["envelope_id"], q["envelope_id"], q["actual_micro"] or 0, reported,
                 reported - (q["actual_micro"] or 0))).fetchone()["id"]
    return CompletionReceipt(call_id, True, reported, discrepancy)


class _GrantPastDeadline(Exception):
    """Internal: rolls back a send permit whose grant completed after the whole-run deadline."""


class _PendingSend:
    """One deadline-bounded provider call on its own thread (A2.1-R01/R02; DECISIONS D073, D077).

    States, changed only under ``_lock``: ``waiting`` -> ``dispatched`` -> ``done``, or ``waiting`` ->
    ``not_dispatched``. **Dispatch admission** is the single point where the provider thread, holding the lock, finds
    the state still ``waiting`` and the monotonic clock still before the deadline, and marks the call ``dispatched``;
    ``provider.complete`` is invoked right after the lock is released. A thread scheduled late (at or after the
    deadline), or one that finds the caller already gave up, marks ``not_dispatched`` and never invokes the provider.
    Dispatch admission is a local event: when the provider actually receives the request is not observable here, and
    the short gap between admission and the provider receiving it is not bounded by any real-time guarantee.

    ``wait`` returns ``done`` (outcome available), ``not_dispatched`` (the provider was never invoked and never will
    be: the caller claims the call if it is still waiting), or ``pending`` (dispatched before the deadline and still
    running: the late handler is attached under the same lock, so exactly one side receives the outcome). The thread
    is never interrupted."""

    def __init__(self, provider: ModelProvider, kw: dict[str, Any], deadline: float,
                 late_handler: Callable[[tuple], None], hook: Callable[[str, dict], None]):
        self._lock, self._done = threading.Lock(), threading.Event()
        self._deadline = deadline
        self._late: Callable[[tuple], None] | None = None
        self._handler, self._hook = late_handler, hook
        self.state = "waiting"
        self.dispatched_at: float | None = None
        self._resp: Any = None
        self._exc: BaseException | None = None
        self.thread = threading.Thread(target=self._run, args=(provider, kw), daemon=True, name="somnia-provider-send")
        self.thread.start()

    def _run(self, provider: ModelProvider, kw: dict[str, Any]) -> None:
        self._hook("gateway.provider_thread_started", {"request_key": kw["request_key"]})
        with self._lock:  # ---- dispatch admission
            if self.state != "waiting" or time.monotonic() >= self._deadline:
                self.state = "not_dispatched"
                self._done.set()
                return
            self.state, self.dispatched_at = "dispatched", time.monotonic()
        try:
            resp, exc = provider.complete(**kw), None
        except BaseException as err:  # noqa: BLE001 -- handed to whichever side owns the outcome
            resp, exc = None, err
        with self._lock:
            self._resp, self._exc, self.state = resp, exc, "done"
            late = self._late
            self._done.set()
        if late is not None:
            late((resp, exc))

    def wait(self) -> str:
        self._done.wait(max(self._deadline - time.monotonic(), 0.0))
        with self._lock:
            if self.state == "done":
                return "done"
            if self.state in ("waiting", "not_dispatched"):
                self.state = "not_dispatched"  # the thread, if it runs later, finds this and never dispatches
                return "not_dispatched"
            self._late = self._handler
            return "pending"

    def result(self):
        if self._exc is not None:
            raise self._exc
        return self._resp


class ModelGateway:
    def __init__(self, conn: psycopg.Connection, artifacts: ArtifactStore, provider: ModelProvider,
                 cfg: GatewayConfig, hook: Hook | None = None):
        self.conn, self.artifacts, self.provider, self.cfg = conn, artifacts, provider, cfg
        self._hook = hook or (lambda name, info: None)
        self.late_sends: list[threading.Thread] = []  # provider threads that outlived their caller's deadline

    def upper_bound_micro(self) -> int:
        c = self.cfg
        return c.max_input_tokens * c.input_micro_per_token + c.max_output_tokens * c.output_micro_per_token

    def _raise_if_fenced_out(self, ctx: CallContext, exc: BaseException) -> None:
        """After the error is recorded: a worker that lost its lease reports LeaseLost, not an operator block."""
        with translating(), self.conn.transaction():
            try:
                ctx.guard(self.conn)
            except LeaseLost as lost:
                raise lost from exc

    def _release_if_unsent(self, ctx: CallContext | ReferenceCallContext, request_key: str, reservation_id: UUID,
                           note: str) -> None:
        """Release a hold that provably was never sent: still 'reserved' and no send permit was ever created."""
        with translating(), self.conn.transaction():
            lock_logical_request(self.conn, ctx.run_id, request_key)
            st = self.conn.execute("SELECT state FROM reservations WHERE id = %s FOR UPDATE",
                                   (reservation_id,)).fetchone()
            no_permit = self.conn.execute("SELECT 1 FROM provider_request_sends WHERE reservation_id = %s",
                                          (reservation_id,)).fetchone() is None
            if st["state"] == "reserved" and no_permit:
                budget.release_unsent(self.conn, reservation_id, note=note)

    def _complete(self, ctx: CallContext | ReferenceCallContext, reservation_id: UUID, request_key: str,
                  template_id: str, prompt: str):
        """Contact the provider. Without a deadline this is a plain synchronous call. With one (reference runs), the
        call runs on its own thread and this caller waits at most until the deadline (see the module docstring)."""
        kw = dict(model=self.cfg.model, template_id=template_id, prompt=prompt,
                  max_output_tokens=self.cfg.max_output_tokens, request_key=request_key)
        deadline = getattr(ctx, "deadline", None)
        if deadline is None:
            return self.provider.complete(**kw)
        if ctx.late_connect is None:
            raise ValueError("a deadline-bounded call needs a separate connection for its late outcome")
        if time.monotonic() >= deadline:  # permit committed, provider never invoked: no thread is started
            self._not_dispatched(ctx, reservation_id, "the deadline passed after the send permit committed and before"
                                 " the provider dispatch")
        pending = _PendingSend(self.provider, kw, deadline,
                               lambda outcome: self._record_late(ctx, reservation_id, outcome), self._hook)
        outcome = pending.wait()
        if outcome == "done":
            return pending.result()
        self.late_sends.append(pending.thread)  # joinable by tests; a not-dispatched thread exits without sending
        if outcome == "not_dispatched":
            self._not_dispatched(ctx, reservation_id, "the deadline passed before the provider thread reached"
                                 " dispatch admission")
        # Still pending at the deadline: the caller stops advancing. Conservative billing: the hold becomes uncertain
        # (a concurrent late receipt that already settled it wins). The permit stays open: the send has NOT stopped.
        with translating(), self.conn.transaction():
            lock_logical_request(self.conn, ctx.run_id, request_key)
            self.conn.execute(
                "UPDATE reservations SET state = 'uncertain', resolution_note = %s WHERE id = %s AND state = 'reserved'",
                ("whole-run deadline passed while the provider call was pending; the send permit stays open and the"
                 " call's own outcome is recorded when it returns", reservation_id))
        raise DeadlineExceeded(f"whole-run deadline passed with the provider call under reservation {reservation_id}"
                               " still pending; it is recorded when it returns", sent=True,
                               reservation_id=reservation_id, stage="pending")

    def _not_dispatched(self, ctx: ReferenceCallContext, reservation_id: UUID, why: str) -> None:
        """A committed send permit whose provider call was never invoked (and never will be): record the definitive
        local not-sent disposition through the ordinary request lifecycle (``record_provider_error``: the permit ends
        'not_sent', keeping its provenance; the hold is released only if still 'reserved'). Not request resolution
        and no retry (C01): the reference run does not resend this turn."""
        record_provider_error(self.conn, reservation_id, outcome="not_sent",
                              note=f"not dispatched: {why}; the provider was never invoked")
        raise DeadlineExceeded(f"whole-run deadline passed: {why}; nothing sent", sent=False,
                               reservation_id=reservation_id, stage="not_dispatched_after_permit")

    def _record_late(self, ctx: ReferenceCallContext, reservation_id: UUID, outcome: tuple[Any, BaseException | None]
                     ) -> None:
        """Record, once, the outcome of a send that outlived its caller's deadline (runs on the provider thread)."""
        resp, exc = outcome
        info: dict[str, Any] = {"reservation_id": str(reservation_id)}
        try:
            conn = ctx.late_connect()
        except Exception as err:  # noqa: BLE001 -- nothing could be written; the permit stays open
            info["recorded"] = f"connection_failed:{type(err).__name__}"
        else:
            try:
                if exc is None:
                    try:
                        receipt = record_response(conn, self.artifacts, reservation_id, resp)
                        info |= {"recorded": "response", "provider_call_id": str(receipt.provider_call_id),
                                 "created": receipt.created}
                    except Exception as bad:  # malformed or conflicting: nothing recorded; the sender is done
                        info["rejected"] = f"{type(bad).__name__}: {bad}"[:300]
                        info["recorded"] = "permit_ended_outcome_unknown"
                        record_provider_error(conn, reservation_id, outcome="outcome_unknown",
                                              note=f"late response could not be recorded ({info['rejected']})")
                elif isinstance(exc, ProviderNotSent):
                    info["recorded"] = "permit_ended_not_sent:" + record_provider_error(
                        conn, reservation_id, outcome="not_sent", note=f"late: not sent: {exc}")
                else:
                    info["recorded"] = "permit_ended_outcome_unknown:" + record_provider_error(
                        conn, reservation_id, outcome="outcome_unknown",
                        note=f"late: outcome unknown: {type(exc).__name__}: {exc}")
            except Exception as err:  # noqa: BLE001 -- record what failed; the operator path stays available
                info["recorded"] = f"failed:{type(err).__name__}"
            finally:
                conn.close()
        if ctx.on_late is not None:
            ctx.on_late(info)

    def _reuse(self, prior: dict[str, Any], ctx: CallContext | ReferenceCallContext) -> GatewayResult:
        """Return a completed receipt, but only one that belongs to this caller's owner configuration."""
        if (prior["envelope_id"], prior["provider"], prior["model"], prior["is_mock"]) != (
                ctx.envelope_id, self.provider.name, self.cfg.model, self.provider.is_mock):
            raise IntegrityFailure(f"receipt {prior['id']} does not match this caller's envelope/provider/model")
        return GatewayResult(self.artifacts.get(prior["response_artifact"]).decode("utf-8"), prior["id"], True)

    def call(self, ctx: CallContext | ReferenceCallContext, template_id: str, prompt: str) -> GatewayResult:
        conn, cfg = self.conn, self.cfg
        if ctx.run_id is None:  # a null owner would void the outstanding/completed lookups (D044/D046)
            raise ValueError("gateway calls require an execution owner")
        is_ref = isinstance(ctx, ReferenceCallContext)
        request_key = hash_obj({"run": ctx.run_id, "stage": ctx.stage, "template": template_id,
                                "provider": self.provider.name, "model": cfg.model, "prompt": sha256_text(prompt)})
        prior = _completed_call(conn, ctx.run_id, request_key)  # fast path only; re-checked under the lock
        if prior is not None:
            # Execution path: a receipt is returned only to the caller's current live lease holder, sleep or
            # reference (C02; A2.1-R01). An expired or superseded worker gets LeaseLost and nothing else.
            with translating(), conn.transaction():
                ctx.guard(conn)
            return self._reuse(prior, ctx)
        self._hook("gateway.after_reuse_lookup", {"stage": ctx.stage, "request_key": request_key})
        deadline = getattr(ctx, "deadline", None)
        if deadline is not None and time.monotonic() >= deadline:
            raise DeadlineExceeded("whole-run deadline passed before the call was admitted; nothing reserved or sent",
                                   sent=False, stage="before_admission")

        env_unit = conn.execute("SELECT unit FROM budget_envelopes WHERE id = %s", (ctx.envelope_id,)).fetchone()["unit"]
        if not (self.provider.unit == cfg.unit == env_unit):
            raise ValueError(f"unit mismatch: provider {self.provider.unit}, config {cfg.unit}, envelope {env_unit}")
        if self.provider.is_mock != (cfg.unit == "MOCK_MICRO"):
            raise ValueError("mock providers must use MOCK_MICRO and real providers CAD_MICRO")
        in_tokens = self.provider.count_tokens(prompt)
        if in_tokens > cfg.max_input_tokens:
            raise ValueError(f"prompt ({in_tokens} tokens) exceeds the reserved input bound {cfg.max_input_tokens}")

        # ---- admission: one decision (reuse / block / reserve) per logical request
        with translating(), conn.transaction():
            ctx.guard(conn)  # an expired worker cannot reserve or send
            lock_logical_request(conn, ctx.run_id, request_key)
            prior = _completed_call(conn, ctx.run_id, request_key)
            if prior is None:
                self._hook("gateway.admission_after_completion_check", {"stage": ctx.stage, "request_key": request_key})
                op = _operator_receipt(conn, ctx.run_id, request_key)
                if op is not None:  # keep its billing and provenance; neither reuse it nor send again (D049)
                    raise OperatorReceiptOnly(
                        f"request {request_key[:16]}... has only an operator-recorded receipt (provider call"
                        f" {op['id']}, reservation {op['reservation_id']}); it is not reused as model output and"
                        " does not authorize another send. The run stays paused until a retry is authorized")
                pending = outstanding_request(conn, ctx.run_id, request_key)
                if pending is not None:
                    raise RequestOutstanding(
                        f"request {request_key[:16]}... was sent under reservation {pending['reservation_id']}"
                        f" (hold {pending['state']}) and has neither a recorded response nor an evidence-backed"
                        " abandonment; billing reconciliation alone does not permit another send")
                pricing = {**cfg.model_dump(mode="json"), "bound": "max_input*in_rate + max_output*out_rate"}
                if is_ref:
                    if conn.execute("SELECT 1 FROM reference_call_attempts WHERE run_id = %s AND turn_ordinal = %s",
                                    (ctx.run_id, ctx.turn_ordinal)).fetchone() is not None:
                        raise TurnAlreadyAttempted(f"turn {ctx.turn_ordinal} of reference run {ctx.run_id} was already"
                                                   " attempted; A2 reference runs never resend within a run")
                    attempt_id = conn.execute(
                        "INSERT INTO reference_call_attempts (run_id, turn_ordinal, fence, worker_id, logical_request_key)"
                        " VALUES (%s, %s, %s, %s, %s) RETURNING id",
                        (ctx.run_id, ctx.turn_ordinal, ctx.fence, ctx.worker_id, request_key)).fetchone()["id"]
                    res = budget.reserve(
                        conn, envelope_id=ctx.envelope_id, amount_micro=self.upper_bound_micro(),
                        idempotency_key=f"{request_key}:{attempt_id}", purpose=f"{ctx.stage}:{template_id}",
                        provider=self.provider.name, model=cfg.model, pricing_snapshot=pricing,
                        run_id=ctx.run_id, reference_call_attempt_id=attempt_id)
                    stage_attempt_id = None
                else:
                    res = budget.reserve(
                        conn, envelope_id=ctx.envelope_id, amount_micro=self.upper_bound_micro(),
                        idempotency_key=f"{request_key}:{ctx.stage_attempt_id}", purpose=f"{ctx.stage}:{template_id}",
                        provider=self.provider.name, model=cfg.model, pricing_snapshot=pricing,
                        run_id=ctx.run_id, stage_attempt_id=ctx.stage_attempt_id)
                    stage_attempt_id = ctx.stage_attempt_id
                if res.state != "reserved":
                    raise BillingUncertain(f"reservation {res.id} for this attempt is already {res.state}")
                if res.created:
                    p_sha = self.artifacts.put(conn, prompt.encode("utf-8"), media_type="text/plain",
                                               origin="mock" if self.provider.is_mock else "observed")
                    conn.execute(
                        "INSERT INTO provider_requests (reservation_id, run_id, stage_attempt_id, request_key, provider,"
                        " model, is_mock, prompt_artifact) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                        (res.id, ctx.run_id, stage_attempt_id, request_key, self.provider.name, cfg.model,
                         self.provider.is_mock, p_sha))
        if prior is not None:  # completed while we were deciding: reuse, no reservation was made
            return self._reuse(prior, ctx)
        self._hook("gateway.after_reserve", {"reservation_id": res.id, "stage": ctx.stage})

        # ---- whole-run deadline before the permit: nothing has been sent and no permit exists, so the hold is
        # released as definitively unsent (if still reserved and still permit-less). Not request resolution (C01).
        if deadline is not None and time.monotonic() >= deadline:
            self._release_if_unsent(ctx, request_key, res.id,
                                    "whole-run deadline passed before the send permit; nothing sent")
            raise DeadlineExceeded("whole-run deadline passed before the send permit; nothing sent", sent=False,
                                   reservation_id=res.id, stage="before_permit")

        # ---- send permit: fenced, immediately before contacting the provider. Only a caller whose INSERT
        # actually created the open permit may send (C02); the database re-checks lease, state and freeze.
        granted = False
        try:
            with translating(), conn.transaction():
                ctx.guard(conn)  # LeaseLost if this worker was fenced out meanwhile: it never sends
                lock_logical_request(conn, ctx.run_id, request_key)
                if conn.execute("SELECT 1 FROM provider_request_abandonments WHERE reservation_id = %s",
                                (res.id,)).fetchone() is not None:
                    raise InvalidRequestResolution(f"request under reservation {res.id} was abandoned; not sending")
                prior = _completed_call(conn, ctx.run_id, request_key)  # completed meanwhile: reuse, never send
                if prior is None:
                    granted = conn.execute(
                        "INSERT INTO provider_request_sends (reservation_id, fence, worker_id) VALUES (%s, %s, %s)"
                        " ON CONFLICT (reservation_id) DO NOTHING RETURNING reservation_id",
                        (res.id, ctx.fence, ctx.worker_id)).fetchone() is not None
                if granted:
                    # Final grant boundary (A2.1-R02). The INSERT may have waited on the envelope-root lock (freeze
                    # ordering) after its trigger checked the lease, so authorization is re-checked now, and the
                    # monotonic deadline too, while the new permit can still roll back.
                    ctx.guard(conn)
                    if deadline is not None and time.monotonic() >= deadline:
                        raise _GrantPastDeadline()
        except _GrantPastDeadline:
            # The permit rolled back with its transaction: no permit exists and nothing was sent. Dispose of the hold
            # through the definitively-unsent path. Not request resolution and no retry (C01).
            self._release_if_unsent(ctx, request_key, res.id,
                                    "whole-run deadline passed while the send permit was being granted; permit rolled"
                                    " back; nothing sent")
            raise DeadlineExceeded("whole-run deadline passed while the send permit was being granted; nothing sent",
                                   sent=False, reservation_id=res.id, stage="before_permit_commit")
        except BudgetFrozen:
            # The tree froze after this hold was reserved. No permit exists, so nothing was sent: release the
            # hold as definitively unsent (if still ours to release) and report the freeze. Not request resolution.
            self._release_if_unsent(ctx, request_key, res.id, "send permit refused: envelope tree frozen; nothing sent")
            raise
        if not granted:
            if prior is not None:
                return self._reuse(prior, ctx)
            raise PermitNotAcquired(f"send permit for reservation {res.id} is held by another sender; not sending")
        self._hook("gateway.after_send_permit", {"reservation_id": res.id, "stage": ctx.stage})

        try:
            resp = self._complete(ctx, res.id, request_key, template_id, prompt)
        except ProviderNotSent as exc:
            state = record_provider_error(conn, res.id, outcome="not_sent", note=f"not sent: {exc}")
            if state != "released":  # a successor or operator owns this hold now
                self._raise_if_fenced_out(ctx, exc)
            raise
        except DeadlineExceeded:
            raise  # the send outlived the deadline; its outcome is recorded by the provider thread when it returns
        except Exception as exc:  # outcome unknown: keep the hold; the local sender is done
            state = record_provider_error(conn, res.id, outcome="outcome_unknown",
                                          note=f"outcome unknown: {type(exc).__name__}: {exc}")
            self._raise_if_fenced_out(ctx, exc)
            raise BillingUncertain(f"reservation {res.id} retained ({state}): call outcome unknown ({exc})") from exc
        self._hook("gateway.after_send", {"reservation_id": res.id})

        receipt = record_response(conn, self.artifacts, res.id, resp)
        self._hook("gateway.after_settle", {"reservation_id": res.id, "provider_call_id": receipt.provider_call_id})
        return GatewayResult(resp.text, receipt.provider_call_id, False)
