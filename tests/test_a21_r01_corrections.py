"""A2.1-R01 regressions: one focused group per finding of the independent A2.1 implementation review (A21-R01..R10).
Each test fails against the uncorrected A2.1 implementation (see the R01 report's reproduction and negative-control
sections). Disposable PostgreSQL only; mock providers and labelled fault-injection adapters only; CAD 0."""

from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path

import psycopg
import pytest
from pydantic import ValidationError

from conftest import make_run, wait_lease_expired
from reference_support import (FaultAdapter, GatedProvider, SlowProvider, UnknownOutcomeProvider, admit_new, bind,
                               counts, ref_env, wait_ref_lease_expired)
from test_d048_legacy_and_races import legacy_rows
from test_migration_0004 import db_at, ledger_state  # noqa: F401  (fixture)
from somnia import budget, reference
from somnia.artifacts import ArtifactStore
from somnia.contracts import GatewayConfig
from somnia.engine import SimulatedCrash
from somnia.errors import (BudgetFrozen, ExecutionConfigurationRejected, ImmutableRecordError, IntegrityFailure,
                           LeaseLost, LeaseUnavailable, OwnershipViolation, ReferenceLifecycleViolation, translating)
from somnia.events import record_event
from somnia.gateway import CallContext, ModelGateway, ReferenceCallContext, completed_receipt, record_response
from somnia.interfaces import ProviderResponse
from somnia.migrate import migrate, status as migration_status
from somnia.mock import MockProvider, load_mock_script
from somnia.projects import create_project
from somnia.reference import (LeaseKeeper, ReferenceWorker, _authorize, accounting_snapshot, capture_code_provenance,
                              claim, close_blocked, load_result, recover, status, verify_reference_run)
from somnia.reference_profile import TEMPLATE_ID, LoadedRunner, a21_limits
from somnia.wire import document_digest

SCRIPT = load_mock_script("reference_turns_v1")


def _worker(connect_db, artifacts, runner, prov=None, **kw):
    return ReferenceWorker(connect_db, artifacts, runner, prov, worker_id=kw.pop("worker_id", "W"), **kw)


def _manifest(conn, artifacts, run_id) -> dict:
    return json.loads(artifacts.get(load_result(conn, artifacts, run_id).manifest.canonical_sha256))


def _untouched(conn, receipt) -> None:
    """Nothing was claimed, reserved, recorded or sent for this run."""
    st = conn.execute("SELECT status, execution_binding FROM reference_runs WHERE id = %s",
                      (receipt.run_id,)).fetchone()
    assert (st["status"], st["execution_binding"]) == ("admitted", None)
    c = counts(conn, receipt.run_id)
    assert (c["reservations"], c["requests"], c["calls"], c["permits"], c["events"]) == (0, 0, 0, 0, 1)


def _runner(base: LoadedRunner, *, gateway=None, model=None, config=None) -> LoadedRunner:
    return LoadedRunner(config or base.runner_config, base.tool_profile, base.capabilities, gateway or base.gateway,
                        model or base.model, base.script_snapshot)


# ================================================================ A21-R01 runtime configuration binding
def test_r01_altered_runner_config_is_rejected_before_any_reservation_or_send(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    drift = _runner(e.runner, config=e.runner.runner_config.model_copy(update={"max_unparseable_actions": 5}))
    prov = drift.provider()
    with pytest.raises(ExecutionConfigurationRejected) as exc:
        _worker(connect_db, artifacts, drift, prov).execute(receipt.run_id)
    assert exc.value.reason == "config_mismatch" and prov.calls == []
    _untouched(conn, receipt)


def test_r01_a_different_mock_script_is_rejected_and_arbitrary_providers_are_refused(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    other = json.loads(json.dumps(SCRIPT))
    other["responses"][TEMPLATE_ID] = {"action": "continue", "note": "different script"}
    prov = FaultAdapter(other)
    with pytest.raises(ExecutionConfigurationRejected) as exc:
        _worker(connect_db, artifacts, e.runner, prov).execute(receipt.run_id)
    assert exc.value.reason == "script_mismatch" and prov.calls == []
    with pytest.raises(ValueError, match="frozen-script"):           # a plain (mutable-script) mock is not accepted
        _worker(connect_db, artifacts, e.runner, MockProvider(SCRIPT))
    _untouched(conn, receipt)


@pytest.mark.parametrize("change", [{"input_micro_per_token": 8}, {"max_output_tokens": 250},
                                    {"model": "different-mock-model"}])
def test_r01_altered_gateway_pricing_bound_or_model_is_rejected(conn, connect_db, artifacts, change):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    gw = e.runner.gateway.model_copy(update=change)
    if "model" in change:
        with pytest.raises(IntegrityFailure, match="gateway's provider and model"):
            _runner(e.runner, gateway=gw)                              # a runner cannot even be assembled
        drift = _runner(e.runner, gateway=gw, model=e.runner.model.model_copy(update={"model_id": gw.model}))
    else:
        drift = _runner(e.runner, gateway=gw)
    prov = drift.provider()
    with pytest.raises(ExecutionConfigurationRejected) as exc:
        _worker(connect_db, artifacts, drift, prov).execute(receipt.run_id)
    assert exc.value.reason == "config_mismatch" and prov.calls == []
    _untouched(conn, receipt)


def test_r01_the_database_refuses_reservations_that_differ_from_the_bound_gateway(conn, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    fence = claim(conn, receipt.run_id, "W", 60, capture_code_provenance(), bind(e, receipt.run_id))
    ctx = ReferenceCallContext(run_id=receipt.run_id, turn_ordinal=1, envelope_id=e.envelope_id, fence=fence,
                               worker_id="W", guard=lambda c: reference.guard(c, receipt.run_id, fence, "W"))
    prov = e.runner.provider()
    for change in ({"input_micro_per_token": 8}, {"max_output_tokens": 250}, {"model": "different-mock-model"}):
        with pytest.raises(OwnershipViolation, match="bound"):
            ModelGateway(conn, artifacts, prov, e.runner.gateway.model_copy(update=change)).call(ctx, TEMPLATE_ID, "p")
    assert prov.calls == [] and counts(conn, receipt.run_id)["reservations"] == 0


def test_r01_mutation_after_commitment_cannot_influence_the_frozen_execution(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    e.runner.script["responses"][TEMPLATE_ID] = {"action": "continue", "mutated": True}   # a fresh copy: no effect
    with pytest.raises(ValidationError):
        e.runner.gateway.input_micro_per_token = 8                        # the gateway configuration is frozen
    prov = e.runner.provider()
    out = _worker(connect_db, artifacts, e.runner, prov).execute(receipt.run_id)
    assert out == {"status": "task_failed", "termination": "turn_limit"} and len(prov.calls) == 2
    for r in conn.execute("SELECT response_artifact FROM provider_calls WHERE run_id = %s", (receipt.run_id,)):
        assert b"mutated" not in artifacts.get(r["response_artifact"])
    assert verify_reference_run(conn, artifacts, receipt.run_id) == []
    row = conn.execute("SELECT execution_binding, execution_binding_sha256 FROM reference_runs WHERE id = %s",
                       (receipt.run_id,)).fetchone()
    b = row["execution_binding"]
    assert document_digest(b) == row["execution_binding_sha256"] and b["adapter"] == {"kind": "frozen_mock_script",
                                                                                     "label": None}
    assert artifacts.get(b["script_sha256"]) == e.runner.script_snapshot  # the snapshot is retained for verification
    m = _manifest(conn, artifacts, receipt.run_id)
    assert "fault_injection" not in m["labels"] and m["gateway_config_sha256"] == b["gateway_config_sha256"]


def test_r01_tampering_with_the_adapter_after_claim_stops_before_any_reservation(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    prov = e.runner.provider()

    def tamper(name, info):
        if name == "worker.after_claim":
            prov._snapshot = json.dumps({"tampered": True}).encode()
    out = _worker(connect_db, artifacts, e.runner, prov, hook=tamper).execute(receipt.run_id)
    assert out["status"] == "infrastructure_failed" and out["termination"] == "supervisor_error"
    assert out["error"] == "ExecutionConfigurationRejected" and prov.calls == []
    assert counts(conn, receipt.run_id)["reservations"] == 0
    assert verify_reference_run(conn, artifacts, receipt.run_id) == []


def test_r01_fault_injection_adapters_are_labelled_in_the_binding_and_the_manifest(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    out = _worker(connect_db, artifacts, e.runner, UnknownOutcomeProvider(e.runner.script)).execute(receipt.run_id)
    assert out["status"] == "blocked"
    close_blocked(conn, artifacts, receipt.run_id, actor="op", reason="fault-injection test")
    b = conn.execute("SELECT execution_binding FROM reference_runs WHERE id = %s",
                     (receipt.run_id,)).fetchone()["execution_binding"]
    assert b["adapter"] == {"kind": "fault_injection", "label": "unknown-outcome"}
    assert "fault_injection" in _manifest(conn, artifacts, receipt.run_id)["labels"]
    assert verify_reference_run(conn, artifacts, receipt.run_id) == []


# ================================================================ A21-R02 whole-run watchdog
def _run_in_thread(fn):
    out: dict = {}
    t = threading.Thread(target=lambda: out.setdefault("r", fn()))
    t.start()
    return t, out


def _event_types(conn, session_id) -> list[str]:
    return [r["event_type"] for r in conn.execute("SELECT event_type FROM events WHERE session_id = %s ORDER BY seq",
                                                  (session_id,)).fetchall()]


def test_r02_deadline_stops_advancement_while_a_call_is_pending_and_keeps_its_liability(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e, limits=a21_limits(run_watchdog_ms=300))
    prov = GatedProvider(e.runner.script)
    w = _worker(connect_db, artifacts, e.runner, prov, ttl_s=4, heartbeat_s=0.2)
    t0 = time.monotonic()
    t, out = _run_in_thread(lambda: w.execute(receipt.run_id))
    t.join(10)
    assert not t.is_alive() and time.monotonic() - t0 < 5                # returned although the call is still pending
    assert out["r"]["status"] == "blocked" and out["r"]["provider_call"] == "pending"
    st = status(conn, receipt.run_id)
    assert (st["status"], st["blocked_reason"], st["lease_owner"]) == ("blocked", "uncertain_billing", None)
    snap = accounting_snapshot(conn, receipt.run_id)
    assert (snap.open_permit_count, snap.ordinary_hold_micro, snap.outstanding_request_count) == (1, 2800, 1)
    assert _event_types(conn, receipt.session_id)[-3:] == ["model.request", "run.deadline_exceeded", "run.blocked"]
    events_before = counts(conn, receipt.run_id)["events"]
    prov.deliver.set()                                                   # the genuine reply arrives late
    assert w.join_late(30)
    assert [o["recorded"] for o in w.late_outcomes] == ["response"]
    snap = accounting_snapshot(conn, receipt.run_id)
    assert (snap.open_permit_count, snap.ordinary_hold_micro, snap.outstanding_request_count) == (0, 0, 0)
    assert counts(conn, receipt.run_id)["calls"] == 1 and len(prov.calls) == 1        # recorded once; no resend
    assert counts(conn, receipt.run_id)["events"] == events_before       # the late reply authorized no agent action
    call = conn.execute("SELECT response_artifact FROM provider_calls WHERE run_id = %s", (receipt.run_id,)).fetchone()
    assert artifacts.get(call["response_artifact"]) == prov.responses[0].text.encode()  # exact late bytes
    close_blocked(conn, artifacts, receipt.run_id, actor="op", reason="watchdog test")
    assert verify_reference_run(conn, artifacts, receipt.run_id) == []


def test_r02_a_late_malformed_reply_is_not_recorded_and_keeps_the_hold(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e, limits=a21_limits(run_watchdog_ms=300))
    prov = GatedProvider(e.runner.script, usage=(-5, 3))                 # negative usage: not a valid receipt
    w = _worker(connect_db, artifacts, e.runner, prov, ttl_s=4)
    t, out = _run_in_thread(lambda: w.execute(receipt.run_id))
    t.join(10)
    assert out["r"]["status"] == "blocked"
    prov.deliver.set()
    assert w.join_late(30)
    [late] = w.late_outcomes
    assert late["recorded"] == "permit_ended_outcome_unknown" and "rejected" in late
    snap = accounting_snapshot(conn, receipt.run_id)
    assert (snap.open_permit_count, snap.ordinary_hold_micro, snap.outstanding_request_count) == (0, 2800, 1)
    assert counts(conn, receipt.run_id)["calls"] == 0 and len(prov.calls) == 1
    close_blocked(conn, artifacts, receipt.run_id, actor="op", reason="malformed late reply")
    assert accounting_snapshot(conn, receipt.run_id).ordinary_hold_micro == 2800          # still covered
    assert verify_reference_run(conn, artifacts, receipt.run_id) == []


def test_r02_a_delayed_reply_after_the_deadline_is_ledger_evidence_only(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e, limits=a21_limits(run_watchdog_ms=300))
    prov = SlowProvider(e.runner.script, delay_s=0.9)
    w = _worker(connect_db, artifacts, e.runner, prov, ttl_s=4)
    out = w.execute(receipt.run_id)
    assert out.get("deadline_exceeded") is True
    assert w.join_late(30) and [o["recorded"] for o in w.late_outcomes] == ["response"]
    assert counts(conn, receipt.run_id)["calls"] == 1 and len(prov.calls) == 1
    assert "model.response" not in _event_types(conn, receipt.session_id)


def test_r02_deadline_before_the_call_reserves_and_sends_nothing(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e, limits=a21_limits(run_watchdog_ms=200))
    prov = e.runner.provider()
    out = _worker(connect_db, artifacts, e.runner, prov,
                  hook=lambda n, i: time.sleep(0.4) if n == "worker.before_call" else None).execute(receipt.run_id)
    assert out["status"] == "infrastructure_failed" and out["termination"] == "run_watchdog"
    assert prov.calls == [] and counts(conn, receipt.run_id)["reservations"] == 0
    assert verify_reference_run(conn, artifacts, receipt.run_id) == []


def test_r02_a_reply_returned_after_the_deadline_takes_precedence_over_the_turn(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e, limits=a21_limits(run_watchdog_ms=300))
    prov = e.runner.provider()
    out = _worker(connect_db, artifacts, e.runner, prov,
                  hook=lambda n, i: time.sleep(0.5) if n == "gateway.after_settle" else None).execute(receipt.run_id)
    assert (out["status"], out["termination"], out["provider_call"]) == ("infrastructure_failed", "run_watchdog",
                                                                         "returned_after_deadline")
    assert len(prov.calls) == 1 and counts(conn, receipt.run_id)["calls"] == 1    # receipt kept as ledger evidence
    assert "model.response" not in _event_types(conn, receipt.session_id)        # ... but not as an observation
    assert verify_reference_run(conn, artifacts, receipt.run_id) == []


# ================================================================ A21-R03 sleep receipt reuse (C02)
def _sleep_call(conn, artifacts, project_id, ttl="1 second"):
    run = make_run(conn, project_id)
    rid = run["run_id"]
    conn.execute("UPDATE sleep_runs SET status = 'running', fence = 1, lease_owner = 'W',"
                 f" lease_expires_at = clock_timestamp() + interval '{ttl}' WHERE id = %s", (rid,))
    att = conn.execute("INSERT INTO stage_attempts (run_id, stage, fence, worker_id, status, input_hash)"
                       " VALUES (%s, 'consolidate', 1, 'W', 'running', 'x') RETURNING id", (rid,)).fetchone()["id"]

    def g(c, fence=1):
        if c.execute("SELECT 1 FROM sleep_runs WHERE id = %s AND fence = %s AND lease_expires_at > clock_timestamp()"
                     " FOR SHARE", (rid, fence)).fetchone() is None:
            raise LeaseLost("sleep lease not held")
    import conftest
    prov = MockProvider(load_mock_script("indexer_checkpoint_v1"))
    gw = ModelGateway(conn, artifacts, prov, conftest.load_config().gateway)
    ctx = CallContext(run_id=rid, stage="consolidate", stage_attempt_id=att, envelope_id=run["envelope_id"], guard=g,
                      fence=1, worker_id="W")
    return run, att, prov, gw, ctx, g


def test_r03_an_expired_sleep_worker_cannot_reuse_a_completed_receipt(conn, artifacts, project):
    run, att, prov, gw, ctx, _ = _sleep_call(conn, artifacts, project["id"])
    first = gw.call(ctx, "consolidate.v2", "p")
    q = lambda sql: conn.execute(sql, (run["run_id"],)).fetchall()  # noqa: E731
    state = lambda: (q("SELECT id, state, actual_micro FROM reservations WHERE run_id = %s ORDER BY id"),  # noqa: E731
                     q("SELECT id FROM provider_calls WHERE run_id = %s ORDER BY id"),
                     q("SELECT id, status FROM stage_attempts WHERE run_id = %s ORDER BY id"),
                     q("SELECT status, current_stage, fence FROM sleep_runs WHERE id = %s"))
    before = state()
    wait_lease_expired(conn, run["run_id"])
    with pytest.raises(LeaseLost):
        gw.call(ctx, "consolidate.v2", "p")                              # execution path: refused
    assert state() == before and len(prov.calls) == 1                    # no send, no stage or ledger advancement
    key = conn.execute("SELECT request_key FROM provider_calls WHERE id = %s",
                       (first.provider_call_id,)).fetchone()["request_key"]
    assert completed_receipt(conn, run["run_id"], key)["id"] == first.provider_call_id   # read-only inspection


def test_r03_the_current_sleep_lease_holder_still_reuses_its_receipt(conn, artifacts, project):
    run, att, prov, gw, ctx, _ = _sleep_call(conn, artifacts, project["id"], ttl="60 seconds")
    first = gw.call(ctx, "consolidate.v2", "p")
    again = gw.call(ctx, "consolidate.v2", "p")
    assert again.reused and again.provider_call_id == first.provider_call_id and len(prov.calls) == 1


# ================================================================ A21-R04 reference event attribution and fencing
def _append(conn, run_id, session_id, seq, event_type, payload, writer=None):
    with translating(), conn.transaction():
        if writer is not None:
            _authorize(conn, run_id, *writer)
        return record_event(conn, session_id=session_id, seq=seq, event_type=event_type, payload=payload,
                            idempotency_key=f"probe-{uuid.uuid4()}")


def test_r04_reference_events_need_the_authorized_fenced_writer(conn, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    fence = claim(conn, receipt.run_id, "A", 60, capture_code_provenance(), bind(e, receipt.run_id))
    rid, sid = receipt.run_id, receipt.session_id
    own = {"turn": 1, "fence": fence, "worker": "A"}
    cases = [
        (None, own, "authorized, fenced writer"),                                 # the generic event API
        (("worker", fence + 5, "A"), {**own, "fence": fence + 5}, "stale or unauthorized"),
        (("worker", fence, "B"), {**own, "worker": "B"}, "stale or unauthorized"),
        (("worker", fence, "A"), {"turn": 1}, "carry their writer"),              # attribution in the payload
        (("recovery", fence, "A"), own, "may not append"),                        # wrong role for an action
        (("admission", 0, "-"), own, "admission writer"),
        (("operator_close", 0, "-"), own, "operator-close writer"),
        (("mystery", fence, "A"), own, "unknown reference event writer role"),
    ]
    for writer, payload, msg in cases:
        with pytest.raises(ReferenceLifecycleViolation, match=msg):
            _append(conn, rid, sid, 3, "model.request", payload, writer)
    _append(conn, rid, sid, 3, "model.request", own, ("worker", fence, "A"))   # the authorized writer may
    conn.execute("UPDATE reference_runs SET lease_expires_at = clock_timestamp() - interval '1 second' WHERE id = %s",
                 (rid,))
    with pytest.raises(ReferenceLifecycleViolation, match="stale or unauthorized"):  # expired: refused by the DB
        _append(conn, rid, sid, 4, "model.response", {**own}, ("worker", fence, "A"))
    assert counts(conn, rid)["events"] == 3


def test_r04_a_generic_append_after_expiry_cannot_create_unbound_action_evidence(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    claim(conn, receipt.run_id, "A", 1, capture_code_provenance(), bind(e, receipt.run_id))
    wait_ref_lease_expired(conn, receipt.run_id)
    with pytest.raises(ReferenceLifecycleViolation, match="authorized, fenced writer"), translating():
        record_event(conn, session_id=receipt.session_id, seq=3, event_type="model.request", payload={"turn": 1},
                     idempotency_key="generic")
    assert recover(conn, artifacts, receipt.run_id, worker_id="B") == "finalized:lease_lost"
    assert _manifest(conn, artifacts, receipt.run_id)["measures"]["turns"]["value"] == 0
    assert verify_reference_run(conn, artifacts, receipt.run_id) == []


def test_r04_an_append_racing_finalization_waits_for_the_owner_and_is_refused(connect_db, artifacts):
    conn = connect_db()
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    fence = claim(conn, receipt.run_id, "A", 60, capture_code_provenance(), bind(e, receipt.run_id))
    fin = connect_db()
    rec = reference.Recorder(connect_db(), receipt.run_id, receipt.session_id, fence, "A")
    result: dict = {}
    with fin.transaction():                                              # finalization holds the owner row first
        reference.guard(fin, receipt.run_id, fence, "A", lock="UPDATE")
        fin.execute("SELECT 1 FROM sessions WHERE id = %s FOR UPDATE", (receipt.session_id,))
        n, head = reference._prefix(fin, receipt.session_id)

        def append():
            t0 = time.monotonic()
            try:
                rec.append("model.request", {"turn": 1}, ordinal="1")
                result["outcome"] = "appended"
            except LeaseLost:
                result["outcome"] = "refused"
            result["waited"] = time.monotonic() - t0
        t = threading.Thread(target=append)
        t.start()
        time.sleep(0.5)
        assert t.is_alive()                                              # blocked behind the owner row lock
        fin.execute("UPDATE reference_runs SET status = 'finalizing', final_status = 'infrastructure_failed',"
                    " final_termination = 'supervisor_error', prefix_length = %s, prefix_head = %s,"
                    " ended_at = clock_timestamp() WHERE id = %s", (n, head, receipt.run_id))
    t.join(30)
    assert result["outcome"] == "refused" and result["waited"] >= 0.4
    assert counts(conn, receipt.run_id)["events"] == n                   # the frozen prefix is intact


def test_r04_the_verifier_checks_action_attribution_independently_of_the_chain(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    _worker(connect_db, artifacts, e.runner).execute(receipt.run_id)
    assert verify_reference_run(conn, artifacts, receipt.run_id) == []
    with conn.transaction():
        conn.execute("SET LOCAL session_replication_role = replica")
        conn.execute("UPDATE reference_call_attempts SET worker_id = 'intruder' WHERE run_id = %s AND turn_ordinal = 2",
                     (receipt.run_id,))
    problems = verify_reference_run(conn, artifacts, receipt.run_id)
    assert any("not made by the claiming worker" in p for p in problems)
    assert not any(p.startswith("chain") for p in problems)              # the chain itself is still valid


# ================================================================ A21-R05 semantic terminal verification
def _normal_run(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    assert _worker(connect_db, artifacts, e.runner).execute(receipt.run_id)["termination"] == "turn_limit"
    assert verify_reference_run(conn, artifacts, receipt.run_id) == []
    return e, receipt


def test_r05_a_contradictory_manifest_is_reported(conn, connect_db, artifacts, monkeypatch):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    real = reference._manifest

    def lying(c, row, req):
        m = real(c, row, req)
        bad = m.measures.model_copy(update={"turns": m.measures.turns.model_copy(update={"value": 77})})
        return m.model_copy(update={"measures": bad, "gateway_config_sha256": "0" * 64,
                                    "task": m.task.model_copy(update={"task_id": "some-other-task"})})
    monkeypatch.setattr(reference, "_manifest", lying)
    assert _worker(connect_db, artifacts, e.runner).execute(receipt.run_id)["termination"] == "turn_limit"
    problems = " | ".join(verify_reference_run(conn, artifacts, receipt.run_id))
    for field in ("manifest task", "manifest gateway_config_sha256", "manifest measures"):
        assert field in problems


def test_r05_missing_prompt_and_corrupt_response_bytes_are_reported(conn, connect_db, artifacts):
    e, receipt = _normal_run(conn, connect_db, artifacts)
    ev = conn.execute("SELECT artifact_sha256 FROM events WHERE session_id = %s AND event_type LIKE 'model.%%'"
                      " ORDER BY seq", (receipt.session_id,)).fetchall()
    path = lambda sha: Path(artifacts.root) / sha[:2] / sha  # noqa: E731
    path(ev[0]["artifact_sha256"]).unlink()
    path(ev[1]["artifact_sha256"]).write_bytes(b'{"tampered": 1}')
    problems = " | ".join(verify_reference_run(conn, artifacts, receipt.run_id))
    assert "turn 1 prompt bytes missing" in problems and "turn 1 response bytes missing or corrupted" in problems


@pytest.mark.parametrize("change", ["origin = 'observed'", "partition = 'validation'", "project_id = %(other)s"])
def test_r05_a_changed_session_identity_is_reported(conn, connect_db, artifacts, change):
    e, receipt = _normal_run(conn, connect_db, artifacts)
    other = create_project(conn, f"other-{uuid.uuid4().hex[:8]}")
    with conn.transaction():
        conn.execute("SET LOCAL session_replication_role = replica")
        conn.execute(f"UPDATE sessions SET {change} WHERE id = %(s)s", {"s": receipt.session_id, "other": other})
    assert any("session project, partition, origin" in p for p in verify_reference_run(conn, artifacts, receipt.run_id))


def test_r05_a_response_naming_another_runs_ledger_evidence_is_reported(conn, connect_db, artifacts, monkeypatch):
    e, donor = _normal_run(conn, connect_db, artifacts)
    donor_call = conn.execute("SELECT id FROM provider_calls WHERE run_id = %s LIMIT 1",
                              (donor.run_id,)).fetchone()["id"]

    class Misattributing(ModelGateway):
        def call(self, ctx, template_id, prompt):
            res = super().call(ctx, template_id, prompt)
            return type(res)(res.text, donor_call, res.reused)
    monkeypatch.setattr(reference, "ModelGateway", Misattributing)
    receipt, _ = admit_new(e)
    assert _worker(connect_db, artifacts, e.runner).execute(receipt.run_id)["termination"] == "turn_limit"
    problems = verify_reference_run(conn, artifacts, receipt.run_id)
    assert any("does not refer to this turn's own gateway receipt" in p for p in problems)
    assert not any(p.startswith("chain") for p in problems)


def test_r05_a_binding_that_differs_from_the_admitted_gateway_is_reported(conn, connect_db, artifacts):
    e, receipt = _normal_run(conn, connect_db, artifacts)
    b = conn.execute("SELECT execution_binding FROM reference_runs WHERE id = %s",
                     (receipt.run_id,)).fetchone()["execution_binding"]
    b["gateway_config"]["input_micro_per_token"] = 8
    with conn.transaction():
        conn.execute("SET LOCAL session_replication_role = replica")
        conn.execute("UPDATE reference_runs SET execution_binding = %s, execution_binding_sha256 = %s WHERE id = %s",
                     (psycopg.types.json.Jsonb(b), document_digest(b), receipt.run_id))
    assert any("bound gateway configuration" in p for p in verify_reference_run(conn, artifacts, receipt.run_id))


def test_r05_an_unsupported_termination_reason_is_reported(conn, connect_db, artifacts, monkeypatch):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    real = reference.finalize

    def mislabel(*a, **kw):                    # claims output_token_limit although 2 turns used little output
        if kw.get("termination") == "turn_limit":
            kw["termination"] = "output_token_limit"
        return real(*a, **kw)
    monkeypatch.setattr(reference, "finalize", mislabel)
    _worker(connect_db, artifacts, e.runner).execute(receipt.run_id)
    problems = verify_reference_run(conn, artifacts, receipt.run_id)
    assert any("not supported by the retained evidence" in p for p in problems)


# ================================================================ A21-R07 freeze vs permit synchronization
def _sibling_setup(connect_db, artifacts):
    """Two sibling envelopes under one root. Run X (envelope A) has a reconciled-at-zero unknown-outcome hold whose
    late reply will open a discrepancy; run Y (envelope B) has a reserved hold without a send permit."""
    c = connect_db()
    e = ref_env(c, artifacts)
    env_a = budget.create_envelope(c, e.project_id, "sib-a", unit="MOCK_MICRO", limit_micro=50_000,
                                   parent_id=e.envelope_id)
    env_b = budget.create_envelope(c, e.project_id, "sib-b", unit="MOCK_MICRO", limit_micro=50_000,
                                   parent_id=e.envelope_id)
    rx, _ = admit_new(e, envelope_id=env_a)
    _worker(connect_db, artifacts, e.runner, UnknownOutcomeProvider(e.runner.script), worker_id="X").execute(rx.run_id)
    x_hold = uuid.UUID(accounting_snapshot(c, rx.run_id).reservation_ids[0])
    budget.reconcile(c, x_hold, actual_micro=0, note="operator figure")
    ry, _ = admit_new(e, envelope_id=env_b)
    fence = claim(c, ry.run_id, "Y", 60, capture_code_provenance(), bind(e, ry.run_id))
    ctx = ReferenceCallContext(run_id=ry.run_id, turn_ordinal=1, envelope_id=env_b, fence=fence, worker_id="Y",
                               guard=lambda cc: reference.guard(cc, ry.run_id, fence, "Y"))

    def stop(name, info):
        if name == "gateway.after_reserve":
            raise RuntimeError("stop before the permit")
    with pytest.raises(RuntimeError):
        ModelGateway(c, artifacts, e.runner.provider(), e.runner.gateway, hook=stop).call(ctx, TEMPLATE_ID, "p")
    y_hold = c.execute("SELECT id FROM reservations WHERE run_id = %s", (ry.run_id,)).fetchone()["id"]
    return e, c, x_hold, y_hold, fence


LATE_X = ProviderResponse('{"action": "continue"}', 100, 50, "x-late")
PERMIT = "INSERT INTO provider_request_sends (reservation_id, fence, worker_id) VALUES (%s, %s, 'Y')"


def test_r07_freeze_first_a_concurrent_permit_waits_and_is_refused(connect_db, artifacts):
    e, c, x_hold, y_hold, fence = _sibling_setup(connect_db, artifacts)
    d, p = connect_db(), connect_db()
    result: dict = {}
    with d.transaction():                                                # the discrepancy opens, uncommitted
        record_response(d, artifacts, x_hold, LATE_X)

        def grant():
            t0 = time.monotonic()
            try:
                with translating():
                    p.execute(PERMIT, (y_hold, fence))
                result["outcome"] = "granted"
            except BudgetFrozen:
                result["outcome"] = "frozen"
            result["waited"] = time.monotonic() - t0
        t = threading.Thread(target=grant)
        t.start()
        time.sleep(0.5)
        assert t.is_alive()                                              # ordered behind the freeze by the root lock
    t.join(30)
    assert result == {"outcome": "frozen", "waited": result["waited"]} and result["waited"] >= 0.4
    assert c.execute("SELECT count(*) AS n FROM provider_request_sends WHERE reservation_id = %s",
                     (y_hold,)).fetchone()["n"] == 0
    assert budget.ledger_mismatches(c, e.project_id) == []


def test_r07_grant_first_the_freeze_waits_and_the_earlier_grant_is_preserved(connect_db, artifacts):
    e, c, x_hold, y_hold, fence = _sibling_setup(connect_db, artifacts)
    d, p = connect_db(), connect_db()
    result: dict = {}
    with p.transaction():                                                # the permit is granted, uncommitted
        p.execute(PERMIT, (y_hold, fence))

        def freeze():
            t0 = time.monotonic()
            record_response(d, artifacts, x_hold, LATE_X)
            result["waited"] = time.monotonic() - t0
        t = threading.Thread(target=freeze)
        t.start()
        time.sleep(0.5)
        assert t.is_alive()                                              # the freeze waits for the earlier grant
    t.join(30)
    assert result["waited"] >= 0.4
    [disc] = budget.open_discrepancies(c, e.project_id)
    assert c.execute("SELECT ended_at FROM provider_request_sends WHERE reservation_id = %s",
                     (y_hold,)).fetchone()["ended_at"] is None           # the legitimately earlier grant stands
    # its genuine late response settles under the freeze; new spending stays frozen until resolution
    record_response(c, artifacts, y_hold, ProviderResponse('{"action": "continue"}', 40, 6, "y-late"))
    assert c.execute("SELECT state FROM reservations WHERE id = %s", (y_hold,)).fetchone()["state"] == "settled"
    with pytest.raises(BudgetFrozen):
        budget.reserve(c, envelope_id=e.envelope_id, amount_micro=5, idempotency_key=uuid.uuid4().hex, purpose="x",
                       provider="mock", model="m", pricing_snapshot={})
    budget.resolve_discrepancy(c, disc["id"], note="operator reviewed both figures", actor="op")
    budget.reserve(c, envelope_id=e.envelope_id, amount_micro=5, idempotency_key=uuid.uuid4().hex, purpose="x",
                   provider="mock", model="m", pricing_snapshot={})
    assert budget.ledger_mismatches(c, e.project_id) == []


# ================================================================ A21-R08 migration history validation
@pytest.mark.parametrize("case, message", [
    ("key_suffix", "provider request"), ("mock_flag", "provider request"),
    ("promptless_call", "provider call"), ("open_permit_completed", "open send permit"),
    ("abandoned_reserved", "abandonment"), ("residual_amount", "residual hold"),
    ("discrepancy_operator", "billing discrepanc"),
])
def test_r08_inconsistent_history_is_refused_atomically(db_at, tmp_path, case, message):  # noqa: F811
    open_db = db_at(2)
    conn, art = open_db(), ArtifactStore(tmp_path / "artifacts")
    a = legacy_rows(conn, art, retried=False, operator_micro=0)          # residual hold
    b = legacy_rows(conn, art, retried=True, operator_micro=0)           # retried, completed retry receipt
    assert migrate(conn, target=3) == [3]
    late = ProviderResponse('{"legacy": "late (synthetic)"}', 400, 250, "legacy-req-1")
    from somnia.gateway import OperatorRecord
    record_response(conn, art, b["orphan"], late, operator=OperatorRecord("op", "provider export of this request"))
    with conn.transaction():
        conn.execute("SET LOCAL session_replication_role = replica")
        if case == "key_suffix":
            conn.execute("UPDATE reservations SET idempotency_key = idempotency_key || 'x' WHERE id = %s", (a["orphan"],))
        elif case == "mock_flag":
            conn.execute("UPDATE provider_requests SET is_mock = false WHERE reservation_id = %s", (a["orphan"],))
        elif case == "promptless_call":
            conn.execute("UPDATE provider_calls SET prompt_artifact = NULL WHERE id = %s", (b["retry_call"],))
        elif case == "open_permit_completed":
            conn.execute("INSERT INTO provider_request_sends (reservation_id, fence, worker_id) VALUES (%s, 2, 'x')"
                         " ON CONFLICT (reservation_id) DO UPDATE SET ended_at = NULL, outcome = NULL, end_note = NULL",
                         (b["retry"],))
        elif case == "abandoned_reserved":
            hold = budget.reserve(conn, envelope_id=a["run"]["envelope_id"], amount_micro=5,
                                  idempotency_key=f"{'b' * 64}:{a['attempts'][1]}", purpose="x", provider="mock",
                                  model="m", pricing_snapshot={}, run_id=a["run"]["run_id"],
                                  stage_attempt_id=a["attempts"][1])
            conn.execute("INSERT INTO provider_requests (reservation_id, run_id, stage_attempt_id, request_key, provider,"
                         " model, is_mock, prompt_artifact) VALUES (%s, %s, %s, %s, 'mock', 'm', true, NULL)",
                         (hold.id, a["run"]["run_id"], a["attempts"][1], "b" * 64))
            conn.execute("INSERT INTO provider_request_abandonments (reservation_id, evidence, actor)"
                         " VALUES (%s, 'abandoned while still reserved', 'op')", (hold.id,))
        elif case == "residual_amount":
            conn.execute("UPDATE request_residual_holds SET amount_micro = amount_micro + 1 WHERE reservation_id = %s",
                         (a["orphan"],))
        elif case == "discrepancy_operator":
            conn.execute("UPDATE billing_discrepancies SET operator_micro = operator_micro + 1,"
                         " delta_micro = delta_micro - 1 WHERE reservation_id = %s", (b["orphan"],))
    before = ledger_state(conn)
    with pytest.raises(psycopg.Error, match=message) as exc:
        migrate(conn)
    assert exc.value.sqlstate == "SO001"
    assert [(s["version"], s["state"]) for s in migration_status(conn)][-1] == (4, "pending")
    assert conn.execute("SELECT to_regclass('somnia.execution_owners') AS t").fetchone()["t"] is None
    assert ledger_state(conn) == before                                  # nothing installed, nothing repaired


# ================================================================ A21-R09 lifetime ownership consistency
def test_r09_sleep_runs_cannot_be_deleted_away_from_their_owner(conn, project):
    run = make_run(conn, project["id"])
    for sql in ("DELETE FROM sleep_runs WHERE id = %s", "TRUNCATE sleep_runs CASCADE"):
        with pytest.raises(ImmutableRecordError), translating():
            conn.execute(sql, (run["run_id"],) if "%s" in sql else None)
    assert conn.execute("SELECT count(*) AS n FROM sleep_runs WHERE id = %s", (run["run_id"],)).fetchone()["n"] == 1


def test_r09_an_attempt_with_ledger_rows_cannot_be_reparented(conn, project):
    r1, r2 = make_run(conn, project["id"], envelope="e1"), make_run(conn, project["id"], envelope="e2")
    att = conn.execute("INSERT INTO stage_attempts (run_id, stage, fence, worker_id, status, input_hash)"
                       " VALUES (%s, 'consolidate', 1, 'w', 'running', 'x') RETURNING id", (r1["run_id"],)).fetchone()["id"]
    budget.reserve(conn, envelope_id=r1["envelope_id"], amount_micro=5, idempotency_key=uuid.uuid4().hex, purpose="x",
                   provider="mock", model="m", pricing_snapshot={}, run_id=r1["run_id"], stage_attempt_id=att)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        conn.execute("UPDATE stage_attempts SET run_id = %s WHERE id = %s", (r2["run_id"], att))
    with pytest.raises(OwnershipViolation):                             # nor can a hold name another run's attempt
        budget.reserve(conn, envelope_id=r2["envelope_id"], amount_micro=5, idempotency_key=uuid.uuid4().hex,
                       purpose="x", provider="mock", model="m", pricing_snapshot={}, run_id=r2["run_id"],
                       stage_attempt_id=att)


# ================================================================ A21-R10 worker resources and unexpected errors
def _tracking(connect_db):
    opened: list = []

    def connect():
        c = connect_db()
        opened.append(c)
        return c
    return connect, opened


def test_r10_an_unexpected_error_stops_records_and_releases_everything(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    connect, opened = _tracking(connect_db)

    def boom(name, info):
        if name == "worker.before_call":
            raise ValueError("unexpected (injected)")
    w = ReferenceWorker(connect, artifacts, e.runner, worker_id="W", ttl_s=30, hook=boom)
    out = w.execute(receipt.run_id)
    assert (out["status"], out["termination"], out["phase"], out["error"]) == (
        "infrastructure_failed", "supervisor_error", "call", "ValueError")
    assert opened and all(c.closed for c in opened)                      # main and heartbeat connections closed
    assert w.keeper.stopped_cleanly is True
    assert "run.worker_error" in _event_types(conn, receipt.session_id)
    assert verify_reference_run(conn, artifacts, receipt.run_id) == []


def test_r10_an_error_after_the_permit_blocks_with_the_hold_kept(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    prov = e.runner.provider()

    def boom(name, info):
        if name == "gateway.after_send_permit":
            raise ValueError("unexpected after the permit (injected)")
    out = _worker(connect_db, artifacts, e.runner, prov, hook=boom).execute(receipt.run_id)
    assert (out["status"], out["blocked_reason"]) == ("blocked", "uncertain_billing")
    snap = accounting_snapshot(conn, receipt.run_id)
    assert (snap.ordinary_hold_micro, snap.open_permit_count) == (2800, 1) and prov.calls == []
    close_blocked(conn, artifacts, receipt.run_id, actor="op", reason="worker error test")
    assert accounting_snapshot(conn, receipt.run_id).ordinary_hold_micro == 2800        # not released by closing
    assert verify_reference_run(conn, artifacts, receipt.run_id) == []


def test_r10_a_storage_failure_is_a_recorder_error(conn, connect_db, artifacts, monkeypatch):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    real = artifacts.put

    def failing(c, data, **kw):
        if kw.get("media_type") == "text/plain":
            raise OSError("artifact store unavailable (injected)")
        return real(c, data, **kw)
    monkeypatch.setattr(artifacts, "put", failing)
    out = _worker(connect_db, artifacts, e.runner).execute(receipt.run_id)
    assert (out["status"], out["termination"], out["phase"]) == ("infrastructure_failed", "recorder_error",
                                                                 "store_prompt")
    monkeypatch.undo()
    assert verify_reference_run(conn, artifacts, receipt.run_id) == []


def test_r10_a_finalization_failure_is_left_for_recovery_without_resuming(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    prov = e.runner.provider()

    def boom(name, info):
        if name == "finalize.after_manifest_written":
            raise ValueError("storage failed during finalization (injected)")
    out = _worker(connect_db, artifacts, e.runner, prov, ttl_s=3, hook=boom).execute(receipt.run_id)
    assert out["status"] == "finalization_incomplete"
    assert status(conn, receipt.run_id)["status"] == "finalizing"
    wait_ref_lease_expired(conn, receipt.run_id)
    assert recover(conn, artifacts, receipt.run_id, worker_id="B") == "finalized"
    assert len(prov.calls) == 2 and verify_reference_run(conn, artifacts, receipt.run_id) == []


def test_r10_claim_failure_and_process_death_close_the_connections(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    claim(conn, receipt.run_id, "X", 60, capture_code_provenance(), bind(e, receipt.run_id))
    connect, opened = _tracking(connect_db)
    with pytest.raises(LeaseUnavailable):
        ReferenceWorker(connect, artifacts, e.runner, worker_id="W").execute(receipt.run_id)
    assert opened and all(c.closed for c in opened)
    r2, _ = admit_new(e)
    connect, opened = _tracking(connect_db)

    def die(name, info):
        if name == "worker.after_turn":
            raise SimulatedCrash()
    with pytest.raises(SimulatedCrash):
        ReferenceWorker(connect, artifacts, e.runner, worker_id="W", hook=die).execute(r2.run_id)
    assert opened and all(c.closed for c in opened)


def test_r10_heartbeat_shutdown_is_bounded_even_while_a_renewal_waits(connect_db, artifacts):
    conn = connect_db()
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    fence = claim(conn, receipt.run_id, "W", 30, capture_code_provenance(), bind(e, receipt.run_id))
    keeper = LeaseKeeper(connect_db, receipt.run_id, fence, "W", 30, interval_s=0.05).start()
    blocker = connect_db()
    with blocker.transaction():
        blocker.execute("SELECT 1 FROM reference_runs WHERE id = %s FOR UPDATE", (receipt.run_id,))
        time.sleep(0.5)                                                  # a renewal is now waiting on the row lock
        t0 = time.monotonic()
        assert keeper.stop(wait_s=0.2) is True
        assert time.monotonic() - t0 < 3
    assert keeper.stopped_cleanly is True
