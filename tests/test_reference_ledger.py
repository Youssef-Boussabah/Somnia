"""A2.1 reference owners on the existing gateway and ledger: D044-D049 equivalents, C01 (billing release is not
request resolution), C02 (only the actual permit winner sends), stale-worker refusal. Mock providers only;
disposable PostgreSQL only."""

from __future__ import annotations

import threading
import uuid

import psycopg
import pytest

from conftest import make_run
from reference_support import (bind, GatedProvider, UnknownOutcomeProvider, admit_new, counts, ref_env, slot,
                               wait_ref_lease_expired)
from somnia import budget
from somnia.errors import (AdmissionRejected, BudgetFrozen, IntegrityFailure, InvalidRequestResolution, LeaseLost,
                           OwnershipViolation, PermitNotAcquired, RequestOutstanding, translating)
from somnia.gateway import CallContext, ModelGateway, OperatorRecord, ReferenceCallContext, record_response
from somnia.interfaces import ProviderResponse
from somnia.mock import MockProvider, load_mock_script
from somnia.reference import (ReferenceWorker, accounting_snapshot, admit, block_reason, capture_code_provenance,
                              claim, close_blocked, guard, recover, verify_reference_run)
from somnia.reference_profile import TEMPLATE_ID, build_request
from somnia.wire import model_bytes, sha256_hex

BOUND = 2000 * 1 + 200 * 4  # a21 gateway: max_input * in_rate + max_output * out_rate = 2,800 MOCK_MICRO


def held_confirmed(conn, env):
    st = budget.envelope_status(conn, env)
    return st["reserved_micro"], st["confirmed_micro"]


class LateScenario:
    """Worker A sends turn 1; the provider accepts (and bills) it but the response reaches A only after A's 1 s
    lease has expired (A's heartbeat is disabled; 3 s lease). Worker B recovers the run: A's hold becomes uncertain and the
    run blocks. Tests then deliver A's response at different points."""

    def __init__(self, connect_db, artifacts, provider: GatedProvider):
        self.connect_db, self.artifacts = connect_db, artifacts
        self.conn = connect_db()
        self.e = ref_env(self.conn, artifacts)
        receipt, _ = admit_new(self.e)
        self.run_id, self.prov, self.out = receipt.run_id, provider, {}
        self.thread = threading.Thread(target=self._a)
        self.thread.start()
        assert provider.computed.wait(30)
        wait_ref_lease_expired(self.conn, self.run_id)
        assert recover(self.conn, artifacts, self.run_id, worker_id="B") == "blocked:uncertain_billing"
        [self.hold] = [r["id"] for r in self.conn.execute("SELECT id FROM reservations WHERE run_id = %s",
                                                          (self.run_id,)).fetchall()]
        self.before = counts(self.conn, self.run_id)

    def _a(self):
        try:
            self.out["a"] = ReferenceWorker(self.connect_db, self.artifacts, self.e.runner, self.prov, worker_id="A",
                                            ttl_s=3, heartbeat_s=1000).execute(self.run_id)
        except BaseException as exc:  # noqa: BLE001
            self.out["a_err"] = exc

    @property
    def usage(self) -> int:
        r = self.prov.responses[0]
        return r.input_tokens * 1 + r.output_tokens * 4

    def deliver(self):
        self.prov.deliver.set()
        self.thread.join(60)
        assert not self.thread.is_alive()
        assert self.out.get("a") == {"status": "lease_lost", "termination": None}, self.out  # A cannot advance

    def state(self):
        return self.conn.execute("SELECT state, actual_micro FROM reservations WHERE id = %s", (self.hold,)).fetchone()


# ---------------------------------------------------------------- D044-D049 equivalents for reference owners
def test_late_response_after_lease_loss_is_recorded_once_and_never_advances_the_run(connect_db, artifacts):
    s = LateScenario(connect_db, artifacts, GatedProvider(load_mock_script("reference_turns_v1")))
    assert s.state()["state"] == "uncertain"
    s.deliver()
    after = counts(s.conn, s.run_id)
    assert (after["calls"], after["events"]) == (1, s.before["events"])   # evidence recorded; no event by A
    assert (s.state()["state"], s.state()["actual_micro"]) == ("settled", s.usage)
    assert s.conn.execute("SELECT status FROM reference_runs WHERE id = %s", (s.run_id,)).fetchone()["status"] == "blocked"
    assert block_reason(s.conn, s.run_id) is None
    close_blocked(s.conn, artifacts, s.run_id, actor="op", reason="late response recorded; closing")
    assert verify_reference_run(s.conn, artifacts, s.run_id) == []
    assert len(s.prov.responses) == 1                                    # never re-sent
    assert budget.ledger_mismatches(s.conn, s.e.project_id) == []


@pytest.mark.parametrize("amount", ["exact", "zero"])
def test_reconciliation_settles_billing_but_does_not_resolve_the_request(connect_db, artifacts, amount):
    s = LateScenario(connect_db, artifacts, GatedProvider(load_mock_script("reference_turns_v1"), usage=(300, 40)))
    x = 300 + 40 * 4 if amount == "exact" else 0
    budget.reconcile(s.conn, s.hold, actual_micro=x, note="operator billing evidence")
    snap = accounting_snapshot(s.conn, s.run_id)
    assert snap.outstanding_request_count == 1                           # C01: billing is not request resolution
    assert snap.residual_hold_micro == BOUND - x                         # remaining possible charge still held
    assert held_confirmed(s.conn, s.e.envelope_id) == (BOUND - x, x)
    assert block_reason(s.conn, s.run_id) == "request_outstanding"
    s.deliver()                                                          # the genuine response still arrives
    snap = accounting_snapshot(s.conn, s.run_id)
    assert (snap.outstanding_request_count, snap.residual_hold_micro) == (0, 0)
    assert snap.open_discrepancy_count == (0 if amount == "exact" else 1)
    assert held_confirmed(s.conn, s.e.envelope_id) == (0, s.usage)       # counted once, at the reported usage
    if amount == "zero":                                                 # the envelope tree freezes
        with pytest.raises(BudgetFrozen):
            budget.reserve(s.conn, envelope_id=s.e.envelope_id, amount_micro=1, idempotency_key=uuid.uuid4().hex,
                           purpose="probe", provider="mock", model="m", pricing_snapshot={})
    assert budget.ledger_mismatches(s.conn, s.e.project_id) == []


def test_late_response_after_abandonment_needs_attestation_and_is_still_recorded(connect_db, artifacts):
    s = LateScenario(connect_db, artifacts, GatedProvider(load_mock_script("reference_turns_v1")))
    with pytest.raises(InvalidRequestResolution, match="sender"):        # A's permit is still open (D046)
        budget.abandon_request(s.conn, s.hold, evidence="provider log shows no such request", actor="op")
    budget.abandon_request(s.conn, s.hold, evidence="provider log shows no such request", actor="op",
                           sender_stopped_evidence="worker A confirmed paused in a test harness")
    s.deliver()
    assert counts(s.conn, s.run_id)["calls"] == 1                         # the late response is recorded anyway
    assert s.state()["state"] == "settled" and budget.ledger_mismatches(s.conn, s.e.project_id) == []


def test_duplicate_delivery_is_a_noop_and_a_conflicting_response_is_refused(connect_db, artifacts):
    s = LateScenario(connect_db, artifacts, GatedProvider(load_mock_script("reference_turns_v1")))
    s.deliver()
    first = s.prov.responses[0]
    again = record_response(s.conn, artifacts, s.hold, first)
    assert again.created is False
    with pytest.raises(IntegrityFailure):
        record_response(s.conn, artifacts, s.hold, ProviderResponse('{"other": 1}', first.input_tokens,
                                                                     first.output_tokens, first.request_id))
    assert counts(s.conn, s.run_id)["calls"] == 1 and budget.ledger_mismatches(s.conn, s.e.project_id) == []


def test_exact_response_bytes_and_nonnegative_token_counts(connect_db, artifacts):
    text = '{"action": "continue"}\r\nsecond line: café ✓'
    s = LateScenario(connect_db, artifacts, GatedProvider(load_mock_script("reference_turns_v1"), text=text))
    with pytest.raises(ValueError, match="nonnegative"):
        record_response(s.conn, artifacts, s.hold, ProviderResponse(text, -1, 5, "r"))
    assert counts(s.conn, s.run_id)["calls"] == 0 and s.state()["state"] == "uncertain"  # nothing written
    s.deliver()
    sha = s.conn.execute("SELECT response_artifact FROM provider_calls WHERE reservation_id = %s",
                         (s.hold,)).fetchone()["response_artifact"]
    assert artifacts.get(sha) == text.encode("utf-8")


def test_unknown_outcome_blocks_keeps_liability_and_close_never_authorizes_resend(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    the_slot = slot()
    receipt, _ = admit_new(e, slot_commitment=the_slot)
    prov = UnknownOutcomeProvider(e.runner.script)
    out = ReferenceWorker(connect_db, artifacts, e.runner, prov, worker_id="A").execute(receipt.run_id)
    assert out == {"status": "blocked", "termination": None, "blocked_reason": "uncertain_billing"}
    snap = accounting_snapshot(conn, receipt.run_id)
    assert (snap.ordinary_hold_micro, snap.outstanding_request_count, snap.confirmed_micro) == (BOUND, 1, 0)
    assert recover(conn, artifacts, receipt.run_id, worker_id="B") == "blocked"  # recovery never resumes it
    budget.reconcile(conn, snap.reservation_ids[0], actual_micro=0, note="provider billing export shows no charge yet")
    assert accounting_snapshot(conn, receipt.run_id).outstanding_request_count == 1
    res = close_blocked(conn, artifacts, receipt.run_id, actor="op", reason="outcome unknown")
    assert (res.status, res.termination) == ("infrastructure_failed", "operator_closed_while_blocked")
    after = accounting_snapshot(conn, receipt.run_id)
    assert (after.outstanding_request_count, after.residual_hold_micro) == (1, BOUND)  # liability retained
    assert len(prov.calls) == 1
    # Closure is not a retry authorization: no new execution for the same slot, no attempt 2.
    for kw in ({"slot_commitment": the_slot}, {"attempt_no": 2}):
        req = build_request(e.docs, e.runner, run_id=uuid.uuid4())
        data = model_bytes(req)
        with pytest.raises(AdmissionRejected) as rej:
            admit(conn, artifacts, e.runner, request_bytes=data, expected_request_sha256=sha256_hex(data),
                  project_id=e.project_id, envelope_id=e.envelope_id,
                  **({"slot_commitment": slot()} | kw))
        assert rej.value.reason in ("slot_already_admitted", "retry_not_implemented")
    assert verify_reference_run(conn, artifacts, receipt.run_id) == []
    assert budget.ledger_mismatches(conn, e.project_id) == []


def test_operator_only_receipt_settles_billing_but_is_never_reused_and_still_blocks(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    prov = UnknownOutcomeProvider(e.runner.script)
    ReferenceWorker(connect_db, artifacts, e.runner, prov, worker_id="A").execute(receipt.run_id)
    hold = accounting_snapshot(conn, receipt.run_id).reservation_ids[0]
    record_response(conn, artifacts, uuid.UUID(hold), ProviderResponse('{"action": "continue"}', 10, 5, "op-req"),
                    operator=OperatorRecord("op", "provider dashboard export of this request"))
    snap = accounting_snapshot(conn, receipt.run_id)
    assert (snap.operator_only_count, snap.outstanding_request_count, snap.ordinary_hold_micro) == (1, 0, 0)
    assert block_reason(conn, receipt.run_id) == "operator_recorded_response"
    close_blocked(conn, artifacts, receipt.run_id, actor="op", reason="operator-only receipt; closing")
    assert len(prov.calls) == 1 and verify_reference_run(conn, artifacts, receipt.run_id) == []


# ---------------------------------------------------------------- C02: only the actual permit winner sends
def _sleep_ctx(conn, project_id):
    run = make_run(conn, project_id)
    conn.execute("UPDATE sleep_runs SET status = 'running', fence = 1, lease_owner = 'W',"
                 " lease_expires_at = clock_timestamp() + interval '60 seconds' WHERE id = %s", (run["run_id"],))
    att = conn.execute("INSERT INTO stage_attempts (run_id, stage, fence, worker_id, status, input_hash)"
                       " VALUES (%s, 'consolidate', 1, 'W', 'running', 'x') RETURNING id", (run["run_id"],)).fetchone()["id"]

    def g(c):
        if c.execute("SELECT 1 FROM sleep_runs WHERE id = %s AND fence = 1 AND lease_expires_at > clock_timestamp()"
                     " FOR SHARE", (run["run_id"],)).fetchone() is None:
            raise LeaseLost("test guard")
    return run, CallContext(run_id=run["run_id"], stage="consolidate", stage_attempt_id=att,
                            envelope_id=run["envelope_id"], guard=g, fence=1, worker_id="W")


def _ref_ctx(e, receipt, turn=1, fence=None, worker="W"):
    f = fence if fence is not None else claim(e.conn, receipt.run_id, worker, 60, capture_code_provenance(), bind(e, receipt.run_id))
    return ReferenceCallContext(run_id=receipt.run_id, turn_ordinal=turn, envelope_id=e.envelope_id, fence=f,
                                worker_id=worker, guard=lambda c: guard(c, receipt.run_id, f, worker))


@pytest.mark.parametrize("owner", ["sleep", "reference"])
@pytest.mark.parametrize("competitor", ["holds_open_permit", "already_completed"])
def test_a_conflicting_permit_insert_never_authorizes_a_send(connect_db, artifacts, project, owner, competitor):
    conn = connect_db()
    if owner == "sleep":
        script = load_mock_script("indexer_checkpoint_v1")
        run, ctx = _sleep_ctx(conn, project["id"])
        cfg, template, prompt = __import__("conftest").load_config().gateway, "consolidate.v2", "p"
    else:
        e = ref_env(conn, artifacts)
        receipt, _ = admit_new(e)
        ctx, script = _ref_ctx(e, receipt), e.runner.script
        cfg, template, prompt = e.runner.gateway, TEMPLATE_ID, "p"
    other = connect_db()

    def hook(name, info):
        if name != "gateway.after_reserve":
            return
        rid = info["reservation_id"]  # a competing claimant takes the permit first (and maybe completes)
        other.execute("INSERT INTO provider_request_sends (reservation_id, fence, worker_id) VALUES (%s, %s, %s)",
                      (rid, ctx.fence, ctx.worker_id))
        if competitor == "already_completed":
            record_response(other, artifacts, rid, ProviderResponse(
                '{"action": "continue"}' if owner == "reference" else "{}", 3, 2, "competitor"))
    prov = MockProvider(script)
    gw = ModelGateway(conn, artifacts, prov, cfg, hook=hook)
    if competitor == "holds_open_permit":
        with pytest.raises(PermitNotAcquired):
            gw.call(ctx, template, prompt)
    else:
        res = gw.call(ctx, template, prompt)
        assert res.reused is True
    assert prov.calls == []                                               # the losing claimant never contacts it


def test_concurrent_permit_inserts_have_exactly_one_winner(connect_db, artifacts):
    e = ref_env(connect_db(), artifacts)
    receipt, _ = admit_new(e)
    ctx = _ref_ctx(e, receipt)
    gw = ModelGateway(e.conn, artifacts, MockProvider(e.runner.script), e.runner.gateway,
                      hook=lambda n, i: (_ for _ in ()).throw(RuntimeError("stop")) if n == "gateway.after_reserve" else None)
    with pytest.raises(RuntimeError):
        gw.call(ctx, TEMPLATE_ID, "p")                                    # reserved, request recorded, no permit
    rid = e.conn.execute("SELECT id FROM reservations WHERE run_id = %s", (receipt.run_id,)).fetchone()["id"]
    barrier, won = threading.Barrier(4), []

    def contender():
        c = connect_db()
        barrier.wait()
        row = c.execute("INSERT INTO provider_request_sends (reservation_id, fence, worker_id) VALUES (%s, %s, %s)"
                        " ON CONFLICT (reservation_id) DO NOTHING RETURNING reservation_id",
                        (rid, ctx.fence, ctx.worker_id)).fetchone()
        won.append(row is not None)
    ts = [threading.Thread(target=contender) for _ in range(4)]
    [t.start() for t in ts]
    [t.join(30) for t in ts]
    assert sorted(won) == [False, False, False, True]


# ---------------------------------------------------------------- stale / unauthorized workers
def test_stale_reference_worker_cannot_attempt_reserve_or_grant(connect_db, artifacts):
    conn = connect_db()
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    fence = claim(conn, receipt.run_id, "W", 1, capture_code_provenance(), bind(e, receipt.run_id))
    wait_ref_lease_expired(conn, receipt.run_id)
    prov = e.runner.provider()
    stale = ReferenceCallContext(run_id=receipt.run_id, turn_ordinal=1, envelope_id=e.envelope_id, fence=fence,
                                 worker_id="W", guard=lambda c: None)  # Python guard bypassed on purpose
    with pytest.raises(OwnershipViolation, match="stale or unauthorized"):  # the database refuses on its own
        ModelGateway(conn, artifacts, prov, e.runner.gateway).call(stale, TEMPLATE_ID, "p")
    with pytest.raises(LeaseLost):                                          # with the real guard
        ModelGateway(conn, artifacts, prov, e.runner.gateway).call(
            ReferenceCallContext(run_id=receipt.run_id, turn_ordinal=1, envelope_id=e.envelope_id, fence=fence,
                                 worker_id="W", guard=lambda c: guard(c, receipt.run_id, fence, "W")),
            TEMPLATE_ID, "p")
    assert prov.calls == [] and counts(conn, receipt.run_id)["reservations"] == 0


def test_fenced_out_worker_between_reserve_and_grant_never_sends(connect_db, artifacts):
    conn = connect_db()
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    fence = claim(conn, receipt.run_id, "A", 3, capture_code_provenance(), bind(e, receipt.run_id))
    other = connect_db()

    def hook(name, info):
        if name == "gateway.after_reserve":  # A pauses after reserving; B takes over meanwhile
            wait_ref_lease_expired(other, receipt.run_id)
            recover(other, artifacts, receipt.run_id, worker_id="B")
    prov = e.runner.provider()
    ctx = ReferenceCallContext(run_id=receipt.run_id, turn_ordinal=1, envelope_id=e.envelope_id, fence=fence,
                               worker_id="A", guard=lambda c: None)  # bypass Python guard: DB must refuse
    with pytest.raises((OwnershipViolation, InvalidRequestResolution)):
        ModelGateway(conn, artifacts, prov, e.runner.gateway, hook=hook).call(ctx, TEMPLATE_ID, "p")
    assert prov.calls == [] and counts(conn, receipt.run_id)["permits"] == 0
    st = conn.execute("SELECT status, blocked_reason FROM reference_runs WHERE id = %s", (receipt.run_id,)).fetchone()
    assert (st["status"], st["blocked_reason"]) == ("blocked", "uncertain_billing")  # conservatively held


def test_freeze_between_reserve_and_grant_releases_the_unsent_hold_and_blocks(connect_db, artifacts):
    conn = connect_db()
    e = ref_env(conn, artifacts)
    # run X produces a billing discrepancy later; run Y is reserving when it opens
    rx, _ = admit_new(e)
    ReferenceWorker(connect_db, artifacts, e.runner, UnknownOutcomeProvider(e.runner.script), worker_id="X").execute(rx.run_id)
    x_hold = uuid.UUID(accounting_snapshot(conn, rx.run_id).reservation_ids[0])
    budget.reconcile(conn, x_hold, actual_micro=0, note="operator figure")
    ry, _ = admit_new(e)
    other = connect_db()
    prov = e.runner.provider()

    def hook(name, info):
        if name == "gateway.after_reserve":
            record_response(other, artifacts, x_hold, ProviderResponse('{"action": "continue"}', 100, 50, "x-late"))
    worker = ReferenceWorker(connect_db, artifacts, e.runner, prov, worker_id="Y", hook=hook)
    out = worker.execute(ry.run_id)
    assert out["status"] == "blocked" and out["blocked_reason"] == "billing_discrepancy"
    assert prov.calls == []                                                 # nothing was sent
    [y_state] = [r["state"] for r in conn.execute("SELECT state FROM reservations WHERE run_id = %s",
                                                  (ry.run_id,)).fetchall()]
    assert y_state == "released"                                            # no permit existed: provably unsent
    assert accounting_snapshot(conn, ry.run_id).outstanding_request_count == 0
    assert budget.ledger_mismatches(conn, e.project_id) == []


def test_reuse_is_validated_against_the_callers_owner_configuration(conn, artifacts, project):
    from somnia.engine import SleepWorker
    run = make_run(conn, project["id"])
    SleepWorker(conn, artifacts, worker_id="W").work(run["run_id"])
    call = conn.execute("SELECT request_key FROM provider_calls WHERE run_id = %s LIMIT 1", (run["run_id"],)).fetchone()
    other_env = budget.create_envelope(conn, project["id"], "other", unit="MOCK_MICRO", limit_micro=10)
    gw = ModelGateway(conn, artifacts, MockProvider(load_mock_script("indexer_checkpoint_v1")),
                      __import__("conftest").load_config().gateway)
    from somnia.gateway import _completed_call
    prior = _completed_call(conn, run["run_id"], call["request_key"])
    ctx = CallContext(run_id=run["run_id"], stage="x", stage_attempt_id=None, envelope_id=other_env, guard=lambda c: None)
    with pytest.raises(IntegrityFailure, match="envelope"):
        gw._reuse(prior, ctx)
    with pytest.raises(ValueError, match="owner"):
        gw.call(CallContext(run_id=None, stage="x", stage_attempt_id=None, envelope_id=other_env,
                            guard=lambda c: None), "t", "p")


def _reserved_without_permit(conn, artifacts, e, worker="W", ttl=60):
    receipt, _ = admit_new(e)
    fence = claim(conn, receipt.run_id, worker, ttl, capture_code_provenance(), bind(e, receipt.run_id))
    ctx = ReferenceCallContext(run_id=receipt.run_id, turn_ordinal=1, envelope_id=e.envelope_id, fence=fence,
                               worker_id=worker, guard=lambda c: guard(c, receipt.run_id, fence, worker))

    def stop(name, info):
        if name == "gateway.after_reserve":
            raise RuntimeError("stop before the permit")
    with pytest.raises(RuntimeError):
        ModelGateway(conn, artifacts, MockProvider(e.runner.script), e.runner.gateway, hook=stop).call(ctx, TEMPLATE_ID, "p")
    rid = conn.execute("SELECT id FROM reservations WHERE run_id = %s", (receipt.run_id,)).fetchone()["id"]
    return receipt, fence, rid


def test_call_attempt_rows_require_the_live_fenced_lease_holder(conn, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    fence = claim(conn, receipt.run_id, "W", 60, capture_code_provenance(), bind(e, receipt.run_id))
    ins = "INSERT INTO reference_call_attempts (run_id, turn_ordinal, fence, worker_id, logical_request_key) VALUES (%s, %s, %s, %s, %s)"
    for turn, f, w in ((1, fence + 1, "W"), (2, fence, "intruder")):
        with pytest.raises(OwnershipViolation, match="stale or unauthorized"), translating():
            conn.execute(ins, (receipt.run_id, turn, f, w, "a" * 64))
    conn.execute(ins, (receipt.run_id, 3, fence, "W", "a" * 64))          # the live holder may
    conn.execute("UPDATE reference_runs SET lease_expires_at = clock_timestamp() - interval '1 second'"
                 " WHERE id = %s", (receipt.run_id,))                      # expire it by the DB clock
    with pytest.raises(OwnershipViolation, match="stale or unauthorized"), translating():
        conn.execute(ins, (receipt.run_id, 4, fence, "W", "a" * 64))


def test_send_permit_rows_require_the_live_fenced_lease_holder(conn, artifacts):
    e = ref_env(conn, artifacts)
    receipt, fence, rid = _reserved_without_permit(conn, artifacts, e)
    ins = "INSERT INTO provider_request_sends (reservation_id, fence, worker_id) VALUES (%s, %s, %s)"
    for f, w in ((fence + 1, "W"), (fence, "intruder"), (None, None)):
        with pytest.raises(OwnershipViolation, match="stale or unauthorized"), translating():
            conn.execute(ins, (rid, f, w))
    conn.execute("UPDATE reference_runs SET lease_expires_at = clock_timestamp() - interval '1 second'"
                 " WHERE id = %s", (receipt.run_id,))
    with pytest.raises(OwnershipViolation, match="stale or unauthorized"), translating():
        conn.execute(ins, (rid, fence, "W"))
    assert counts(conn, receipt.run_id)["permits"] == 0
