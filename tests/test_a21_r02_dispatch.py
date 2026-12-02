"""A2.1-R02 regressions: no new provider work starts after the whole-run deadline (DECISIONS D077).

Codex's final A2.1-R01 review observed new mock dispatches 2,104 ms and 2,101 ms into an 1,800 ms watchdog, after a
permit-acquisition lock wait and after a delay between permit commit and dispatch. These tests require zero provider
invocations in every pre-dispatch case, truthful ledger evidence, and unchanged behaviour for a call genuinely
dispatched before the deadline. Disposable PostgreSQL only; labelled fault-injection mock adapters only; CAD 0."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

from reference_support import (FaultAdapter, GatedProvider, admit_new, bind, counts, ref_env,
                               wait_ref_lease_expired)
from somnia import budget
from somnia.errors import DeadlineExceeded, LeaseLost
from somnia.gateway import ModelGateway, ReferenceCallContext, _PendingSend
from somnia.reference import (ReferenceWorker, accounting_snapshot, capture_code_provenance, claim, close_blocked,
                              guard, verify_reference_run)
from somnia.reference_profile import TEMPLATE_ID, a21_limits, a21_runner

WATCHDOG_MS = 1200


class DispatchClock(FaultAdapter):
    """Records the monotonic time of every provider invocation (the mock's dispatch)."""
    fault_injection = "dispatch-clock"

    def __init__(self, script):
        super().__init__(script)
        self.dispatched_at: list[float] = []

    def complete(self, **kw):
        self.dispatched_at.append(time.monotonic())
        return super().complete(**kw)


def _ledger(conn, run_id) -> dict:
    row = conn.execute(
        "SELECT x.state, s.reservation_id AS permit, s.outcome, s.ended_at IS NOT NULL AS ended, q.prompt_artifact"
        " FROM reservations x JOIN provider_requests q ON q.reservation_id = x.id"
        " LEFT JOIN provider_request_sends s ON s.reservation_id = x.id WHERE x.run_id = %s", (run_id,)).fetchone()
    return dict(row)


def _deadline_event(conn, session_id) -> dict:
    return conn.execute("SELECT payload FROM events WHERE session_id = %s AND event_type = 'run.deadline_exceeded'",
                        (session_id,)).fetchone()["payload"]


def _assert_definitively_unsent(conn, artifacts, e, receipt, out, stage, *, permit: bool):
    """Zero dispatch, truthful request/permit evidence, released hold, nothing outstanding, clean verification."""
    assert (out["status"], out["termination"], out["provider_call"]) == ("infrastructure_failed", "run_watchdog", stage)
    c = counts(conn, receipt.run_id)
    assert (c["reservations"], c["requests"], c["calls"], c["permits"]) == (1, 1, 0, 1 if permit else 0)
    led = _ledger(conn, receipt.run_id)
    assert led["state"] == "released" and led["prompt_artifact"] is not None          # request provenance kept
    if permit:
        assert (led["outcome"], led["ended"]) == ("not_sent", True)                    # definitive local disposition
    snap = accounting_snapshot(conn, receipt.run_id)
    assert (snap.ordinary_hold_micro, snap.outstanding_request_count, snap.open_permit_count) == (0, 0, 0)
    ev = _deadline_event(conn, receipt.session_id)
    assert ev["provider_call"] == stage and ev["elapsed_ms"] >= WATCHDOG_MS
    assert verify_reference_run(conn, artifacts, receipt.run_id) == []
    assert budget.ledger_mismatches(conn, e.project_id) == []


# ---------------------------------------------------------------- 1. expiry during permit acquisition
def test_deadline_expiring_during_permit_acquisition_dispatches_nothing(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e, limits=a21_limits(run_watchdog_ms=WATCHDOG_MS))
    prov = DispatchClock(e.runner.script)
    reserved, ready, times, pids = threading.Event(), threading.Event(), {}, []

    def connect():
        c = connect_db()
        pids.append(c.info.backend_pid)
        return c

    def hook(name, info):
        if name == "worker.before_call":
            times["before_call"] = time.monotonic()
        if name == "gateway.after_reserve":
            reserved.set()
            assert ready.wait(10)
    w = ReferenceWorker(connect, artifacts, e.runner, prov, worker_id="W", ttl_s=12, heartbeat_s=0.2, hook=hook)
    locker = connect_db()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(w.execute, receipt.run_id)
        try:
            assert reserved.wait(10)
            with locker.transaction():                                   # hold the envelope-tree root row
                locker.execute("SELECT 1 FROM budget_envelopes WHERE id = %s FOR UPDATE", (e.envelope_id,))
                ready.set()
                while locker.info.backend_pid not in conn.execute(
                        "SELECT pg_blocking_pids(%s) AS b", (pids[0],)).fetchone()["b"]:
                    assert time.monotonic() - times["before_call"] < 5
                    time.sleep(0.01)                                     # the permit INSERT now waits on the lock
                time.sleep(max(0.0, times["before_call"] + WATCHDOG_MS / 1000 + 0.3 - time.monotonic()))
                assert prov.dispatched_at == []
        finally:
            ready.set()
        out = future.result(timeout=20)
    assert w.join_late(10)
    assert prov.dispatched_at == [] and prov.calls == []                 # zero provider sends
    _assert_definitively_unsent(conn, artifacts, e, receipt, out, "before_permit_commit", permit=False)


# ---------------------------------------------------------------- 2. expiry after the permit committed
def test_deadline_expiring_after_permit_commit_dispatches_nothing(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e, limits=a21_limits(run_watchdog_ms=WATCHDOG_MS))
    prov = DispatchClock(e.runner.script)
    times = {}

    def hook(name, info):
        if name == "worker.before_call":
            times["before_call"] = time.monotonic()
        if name == "gateway.after_send_permit":                          # committed permit, delayed before dispatch
            time.sleep(max(0.0, times["before_call"] + WATCHDOG_MS / 1000 + 0.3 - time.monotonic()))
    w = ReferenceWorker(connect_db, artifacts, e.runner, prov, worker_id="W", ttl_s=12, heartbeat_s=0.2, hook=hook)
    out = w.execute(receipt.run_id)
    assert w.join_late(10)
    assert prov.dispatched_at == [] and prov.calls == []
    _assert_definitively_unsent(conn, artifacts, e, receipt, out, "not_dispatched_after_permit", permit=True)


# ---------------------------------------------------------------- 3. delayed provider-thread scheduling
def test_a_provider_thread_scheduled_after_the_deadline_never_dispatches(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e, limits=a21_limits(run_watchdog_ms=WATCHDOG_MS))
    prov = DispatchClock(e.runner.script)
    times = {}

    def hook(name, info):
        if name == "worker.before_call":
            times["before_call"] = time.monotonic()
        if name == "gateway.provider_thread_started":                    # runs IN the provider thread
            time.sleep(max(0.0, times["before_call"] + WATCHDOG_MS / 1000 + 0.6 - time.monotonic()))
    w = ReferenceWorker(connect_db, artifacts, e.runner, prov, worker_id="W", ttl_s=12, heartbeat_s=0.2, hook=hook)
    out = w.execute(receipt.run_id)
    assert w.late_threads and w.join_late(10)                            # the delayed thread has finished
    assert prov.dispatched_at == [] and prov.calls == []                 # ... without invoking the provider
    _assert_definitively_unsent(conn, artifacts, e, receipt, out, "not_dispatched_after_permit", permit=True)


def test_the_dispatch_admission_check_runs_in_the_provider_thread_itself():
    """Without any waiting caller: a thread that reaches dispatch admission at or after the deadline does not
    invoke the provider; one that reaches it before the deadline does."""
    late_kw = dict(model="m", template_id=TEMPLATE_ID, prompt="p", max_output_tokens=200, request_key="k")
    prov = DispatchClock(a21_runner().script)
    expired = _PendingSend(prov, late_kw, time.monotonic() - 0.001, lambda o: None, lambda n, i: None)
    expired.thread.join(5)
    assert (expired.state, prov.calls, expired.wait()) == ("not_dispatched", [], "not_dispatched")
    timely = _PendingSend(prov, late_kw, time.monotonic() + 10, lambda o: None, lambda n, i: None)
    assert timely.wait() == "done" and timely.state == "done" and len(prov.calls) == 1
    assert timely.dispatched_at is not None


# ---------------------------------------------------------------- 4. final grant boundary: authorization
def test_a_lease_expiring_while_the_permit_waits_grants_nothing(connect_db, artifacts):
    conn = connect_db()
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    fence = claim(conn, receipt.run_id, "W", 2, capture_code_provenance(), bind(e, receipt.run_id))
    ctx = ReferenceCallContext(run_id=receipt.run_id, turn_ordinal=1, envelope_id=e.envelope_id, fence=fence,
                               worker_id="W", guard=lambda c: guard(c, receipt.run_id, fence, "W"))
    prov = e.runner.provider()
    reserved, ready = threading.Event(), threading.Event()

    def hook(name, info):
        if name == "gateway.after_reserve":
            reserved.set()
            assert ready.wait(10)
    gw = ModelGateway(connect_db(), artifacts, prov, e.runner.gateway, hook=hook)
    locker, result = connect_db(), {}

    def call():
        try:
            gw.call(ctx, TEMPLATE_ID, "p")
            result["outcome"] = "sent"
        except LeaseLost:
            result["outcome"] = "lease_lost"
    t = threading.Thread(target=call)
    t.start()
    try:
        assert reserved.wait(10)
        with locker.transaction():
            locker.execute("SELECT 1 FROM budget_envelopes WHERE id = %s FOR UPDATE", (e.envelope_id,))
            ready.set()
            while locker.info.backend_pid not in conn.execute(
                    "SELECT pg_blocking_pids(%s) AS b", (gw.conn.info.backend_pid,)).fetchone()["b"]:
                time.sleep(0.01)                                         # the INSERT passed its lease check, waits
            wait_ref_lease_expired(conn, receipt.run_id)                 # ... while the lease expires
    finally:
        ready.set()
    t.join(20)
    assert result == {"outcome": "lease_lost"} and prov.calls == []
    assert counts(conn, receipt.run_id)["permits"] == 0                  # the late grant rolled back


# ---------------------------------------------------------------- 5/6. a call dispatched before the deadline
def test_a_call_dispatched_before_the_deadline_stays_covered_and_its_late_reply_is_recorded_once(
        conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e, limits=a21_limits(run_watchdog_ms=300))

    class Gated(GatedProvider):
        def complete(self, **kw):
            self.dispatched = time.monotonic()
            return super().complete(**kw)
    prov = Gated(e.runner.script)
    times: dict = {}

    def hook(name, info):
        if name == "worker.before_call":
            times.setdefault("loop", time.monotonic())
    w = ReferenceWorker(connect_db, artifacts, e.runner, prov, worker_id="W", ttl_s=4, heartbeat_s=0.2, hook=hook)
    t0 = time.monotonic()
    out = w.execute(receipt.run_id)
    assert time.monotonic() - t0 < 5 and (out["status"], out["provider_call"]) == ("blocked", "pending")
    assert prov.dispatched < times["loop"] + 0.3                         # it was admitted before the deadline
    assert _deadline_event(conn, receipt.session_id)["provider_call"] == "pending"
    snap = accounting_snapshot(conn, receipt.run_id)
    assert (snap.open_permit_count, snap.ordinary_hold_micro, snap.outstanding_request_count) == (1, 2800, 1)
    events = counts(conn, receipt.run_id)["events"]
    prov.deliver.set()
    assert w.join_late(30)
    assert [(o["recorded"], o["created"]) for o in w.late_outcomes] == [("response", True)]   # exactly once
    assert counts(conn, receipt.run_id)["calls"] == 1 and len(prov.calls) == 1                # no resend
    assert counts(conn, receipt.run_id)["events"] == events                                   # no agent advance
    snap = accounting_snapshot(conn, receipt.run_id)
    assert (snap.open_permit_count, snap.ordinary_hold_micro, snap.outstanding_request_count) == (0, 0, 0)
    close_blocked(conn, artifacts, receipt.run_id, actor="op", reason="dispatched-before-deadline test")
    assert verify_reference_run(conn, artifacts, receipt.run_id) == []


# ---------------------------------------------------------------- 8. verifier: the recorded stage must match the ledger
def test_the_verifier_rejects_a_deadline_stage_that_contradicts_the_ledger(conn, connect_db, artifacts, monkeypatch):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e, limits=a21_limits(run_watchdog_ms=WATCHDOG_MS))
    real = ModelGateway._not_dispatched

    def mislabelled(self, ctx, reservation_id, why):
        try:
            real(self, ctx, reservation_id, why)
        except DeadlineExceeded as exc:   # claims no permit was ever granted although one was committed and ended
            raise DeadlineExceeded(str(exc), sent=False, reservation_id=exc.reservation_id,
                                   stage="before_permit_commit") from None
    monkeypatch.setattr(ModelGateway, "_not_dispatched", mislabelled)
    times = {}

    def hook(name, info):
        if name == "worker.before_call":
            times["before_call"] = time.monotonic()
        if name == "gateway.after_send_permit":
            time.sleep(max(0.0, times["before_call"] + WATCHDOG_MS / 1000 + 0.3 - time.monotonic()))
    ReferenceWorker(connect_db, artifacts, e.runner, e.runner.provider(), worker_id="W", hook=hook).execute(
        receipt.run_id)
    problems = verify_reference_run(conn, artifacts, receipt.run_id)
    assert any("provider_call 'before_permit_commit' is not supported" in p for p in problems)
