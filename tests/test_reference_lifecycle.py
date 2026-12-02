"""A2.1 reference-run admission, lease, ordered recording, acyclic finalization, recovery and verification.
Mock providers only; disposable PostgreSQL only; no sandbox (none exists in A2.1)."""

from __future__ import annotations

import json
import threading
import uuid
from pathlib import Path

import psycopg
import pytest

from reference_support import bind, SlowProvider, admit_new, counts, new_request, ref_env, slot, wait_ref_lease_expired
from somnia import budget
from somnia.engine import SimulatedCrash
from somnia.errors import (AdmissionRejected, LeaseLost, LeaseUnavailable, ReferenceLifecycleViolation, translating)
from somnia.events import record_event
from somnia.mock import MockProvider
from somnia.reference import (ReferenceWorker, admit, capture_code_provenance, claim, close_blocked,
                              complete_finalization, load_result, recover, render_prompt, status,
                              verify_reference_run)
from somnia.reference_contracts import KnowledgeContext, ToolProfile, ToolSpec
from somnia.reference_demo import run_demo
from somnia.reference_profile import LoadedRunner, a21_limits, build_request, publish_public_documents
from somnia.wire import model_bytes, sha256_hex


def run_to_turn_limit(connect_db, artifacts, e, **worker_kw):
    receipt, data = admit_new(e)
    prov = e.runner.provider()
    out = ReferenceWorker(connect_db, artifacts, e.runner, prov, worker_id="W", **worker_kw).execute(receipt.run_id)
    return receipt, data, prov, out


# ---------------------------------------------------------------- happy path and verification
def test_bounded_mock_run_finalizes_and_verifies_independently(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, data, prov, out = run_to_turn_limit(connect_db, artifacts, e)
    assert out == {"status": "task_failed", "termination": "turn_limit"}
    assert len(prov.calls) == 2                                            # max_turns = 2, one attempt per turn
    assert verify_reference_run(conn, artifacts, receipt.run_id, expected_request_sha256=sha256_hex(data)) == []
    res = load_result(conn, artifacts, receipt.run_id)
    types = [r["event_type"] for r in conn.execute(
        "SELECT event_type FROM events WHERE session_id = %s ORDER BY seq", (receipt.session_id,)).fetchall()]
    assert types == ["run.admitted", "run.started", "model.request", "model.response", "model.request",
                     "model.response", "run.stopped", "run.terminated"]
    assert res.event_prefix.length == 7                                    # sealed prefix excludes the terminal event
    st = status(conn, receipt.run_id)
    assert (st["final_event_count"], st["lease_owner"]) == (8, None)
    # A2.1 manifests distinguish observations from unavailable/not-applicable facts; nothing is fabricated
    m = json.loads(artifacts.get(res.manifest.canonical_sha256))
    assert m["effective_runtime"] == {"sandbox": "absent", "image_id": None, "base_image_digest": None,
                                      "reason": "no_sandbox_in_a2_1"}
    assert m["measures"]["turns"] == {"status": "observed", "value": 2, "reason": None}
    assert m["measures"]["workspace_collected_file_bytes"]["status"] == "not_applicable"
    assert m["measures"]["cpu_usage_ms"] == {"status": "unavailable", "value": None, "reason": "no_instrument"}
    assert m["code"]["status"] in ("observed", "unavailable") and m["submission"] == []
    # Acyclic: neither document contains its own digest nor the terminal event digest
    for sha in (st["result_artifact"], st["manifest_artifact"]):
        blob = artifacts.get(sha)
        assert sha.encode() not in blob and st["terminal_event_hash"].encode() not in blob
    snap = __import__("somnia.reference", fromlist=["x"]).accounting_snapshot(conn, receipt.run_id)
    assert snap.confirmed_micro > 0 and snap.ordinary_hold_micro == snap.outstanding_request_count == 0


def test_solver_rendering_carries_no_private_or_scheduler_identifiers(conn, artifacts):
    e = ref_env(conn, artifacts)
    req = new_request(e)
    text = render_prompt(req, 1)
    for secret in (req.run_id, str(e.envelope_id), str(e.project_id), req.capabilities_sha256,
                   req.runner_config.canonical_sha256, req.gateway_config_sha256):
        assert secret not in text
    assert req.public_task_sha256 in text and "indexer.py" in text   # public task identity is public


# ---------------------------------------------------------------- admission
def test_duplicate_admission_returns_prior_receipt_and_conflicting_reuse_is_rejected(conn, artifacts):
    e = ref_env(conn, artifacts)
    req = new_request(e)
    data, s = model_bytes(req), slot()
    args = dict(request_bytes=data, expected_request_sha256=sha256_hex(data), project_id=e.project_id,
                envelope_id=e.envelope_id)
    first = admit(conn, artifacts, e.runner, slot_commitment=s, **args)
    again = admit(conn, artifacts, e.runner, slot_commitment=s, **args)
    assert (first.created, again.created, again.run_id, again.session_id) == (True, False, first.run_id, first.session_id)
    with pytest.raises(AdmissionRejected, match="identity_conflict"):      # same run id, different slot
        admit(conn, artifacts, e.runner, slot_commitment=slot(), **args)
    other = model_bytes(build_request(e.docs, e.runner, run_id=req.run_id, limits=a21_limits(max_turns=3)))
    with pytest.raises(AdmissionRejected, match="identity_conflict"):      # same run id, different payload
        admit(conn, artifacts, e.runner, request_bytes=other, expected_request_sha256=sha256_hex(other),
              project_id=e.project_id, envelope_id=e.envelope_id, slot_commitment=s)
    assert conn.execute("SELECT count(*) AS n FROM reference_runs WHERE project_id = %s",
                        (e.project_id,)).fetchone()["n"] == 1


def test_competing_admissions_have_one_winner(connect_db, artifacts):
    e = ref_env(connect_db(), artifacts)
    req = new_request(e)
    data, s = model_bytes(req), slot()
    results, barrier = [], threading.Barrier(4)

    def go(same_run: bool):
        c = connect_db()
        d = data if same_run else model_bytes(new_request(e))
        barrier.wait()
        try:
            r = admit(c, artifacts, e.runner, request_bytes=d, expected_request_sha256=sha256_hex(d),
                      project_id=e.project_id, envelope_id=e.envelope_id, slot_commitment=s)
            results.append(("created" if r.created else "duplicate", r.run_id))
        except AdmissionRejected as exc:
            results.append((exc.reason, None))
    ts = [threading.Thread(target=go, args=(i < 2,)) for i in range(4)]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    created = [r for r in results if r[0] == "created"]
    assert len(created) == 1
    assert sorted(k for k, _ in results if k != "created") in (
        ["duplicate", "slot_already_admitted", "slot_already_admitted"],
        ["slot_already_admitted", "slot_already_admitted", "slot_already_admitted"])
    assert all(rid == created[0][1] for k, rid in results if k == "duplicate")


def _sandbox_runner(base: LoadedRunner) -> LoadedRunner:
    tools = ToolProfile(schema_version=1, profile_id="needs-sandbox", tools=(ToolSpec(
        tool_id="run_python", version=1, arguments_schema_sha256="0" * 64, execution="sandbox", timeout_ms=1000,
        capture_bytes=1000),))
    from somnia.wire import model_digest
    cfg = base.runner_config.model_copy(update={"tool_profile_sha256": model_digest(tools)})
    return LoadedRunner(cfg, tools, base.capabilities, base.gateway, base.model, base.script_snapshot)


@pytest.mark.parametrize("case, reason", [
    ("malformed_bytes", "invalid_request"), ("commitment", "commitment_mismatch"), ("seed", "invalid_request"),
    ("knowledge", "knowledge_rejected"), ("config", "config_mismatch"), ("sandbox_tools", "unsupported_limit"),
    ("cad_envelope", "project_envelope_mismatch"), ("retry", "retry_not_implemented"),
])
def test_admission_rejections_take_no_funds_and_create_no_run(conn, artifacts, case, reason):
    e = ref_env(conn, artifacts)
    runner, env, attempt = e.runner, e.envelope_id, 1
    req = new_request(e)
    if case == "seed":
        req = new_request(e, requested_seed=7)
    if case == "knowledge":
        ref = e.docs["input"]
        req = new_request(e, knowledge=KnowledgeContext(
            mode="frozen_export", skill_set_id=str(uuid.uuid4()), export=ref, export_digest="a" * 64, selection=(),
            renderer_sha256="b" * 64, rendered=ref, rendered_tokens=0))
    if case == "config":
        runner = LoadedRunner(runner.runner_config.model_copy(update={"max_unparseable_actions": 5}),
                              runner.tool_profile, runner.capabilities, runner.gateway, runner.model, runner.script_snapshot)
    if case == "sandbox_tools":
        runner = _sandbox_runner(runner)
        docs = publish_public_documents(conn, artifacts, runner)
        req = build_request(docs, runner, run_id=uuid.uuid4())
    if case == "cad_envelope":
        env = budget.create_envelope(conn, e.project_id, "real", unit="CAD_MICRO", limit_micro=1)
    if case == "retry":
        attempt = 2
    data = model_bytes(req)
    expected = sha256_hex(data)
    if case == "malformed_bytes":
        data = data[:-1] + b',"run_id":"x"}'
    if case == "commitment":
        expected = "0" * 64
    with pytest.raises(AdmissionRejected) as exc:
        admit(conn, artifacts, runner, request_bytes=data, expected_request_sha256=expected, project_id=e.project_id,
              envelope_id=env, slot_commitment=slot(), attempt_no=attempt)
    assert exc.value.reason == reason
    row = conn.execute("SELECT reason, request_sha256 FROM reference_admission_rejections WHERE project_id = %s",
                       (e.project_id,)).fetchone()
    assert row["reason"] == reason
    assert conn.execute("SELECT count(*) AS n FROM reference_runs WHERE project_id = %s", (e.project_id,)).fetchone()["n"] == 0
    assert budget.envelope_status(conn, e.envelope_id)["reserved_micro"] == 0


# ---------------------------------------------------------------- lease and heartbeat
def test_claim_is_once_only_runs_are_not_resumable(conn, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    claim(conn, receipt.run_id, "W", 30, capture_code_provenance(), bind(e, receipt.run_id))
    with pytest.raises(LeaseUnavailable, match="never resumed"):
        claim(conn, receipt.run_id, "W2", 30, capture_code_provenance(), bind(e, receipt.run_id))


def test_heartbeat_on_a_separate_connection_keeps_the_lease_through_a_long_step(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    # Each model step (5 s) outlasts the lease (4 s); only renewals from the keeper's own connection keep it.
    # The TTL is 4 s, not 1 s: on this Docker Desktop/WSL2 host the database clock was observed to jump forward
    # ~2 s relative to host time, which expires a 1 s lease early (fail-safe: the worker stops with lease_lost).
    prov = SlowProvider(e.runner.script, delay_s=5.0)
    out = ReferenceWorker(connect_db, artifacts, e.runner, prov, worker_id="W", ttl_s=4,
                          heartbeat_s=0.25).execute(receipt.run_id)
    assert out == {"status": "task_failed", "termination": "turn_limit"}
    assert verify_reference_run(conn, artifacts, receipt.run_id) == []


def test_takeover_without_unresolved_obligations_finalizes_lease_lost_and_never_continues(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    prov = e.runner.provider()

    def crash(name, info):
        if name == "worker.after_turn" and info["turn"] == 1:
            raise SimulatedCrash()                                          # process death after one full turn
    with pytest.raises(SimulatedCrash):
        ReferenceWorker(connect_db, artifacts, e.runner, prov, worker_id="A", ttl_s=3, heartbeat_s=1000,
                        hook=crash).execute(receipt.run_id)
    wait_ref_lease_expired(conn, receipt.run_id)
    before = counts(conn, receipt.run_id)
    assert recover(conn, artifacts, receipt.run_id, worker_id="B") == "finalized:lease_lost"
    after = counts(conn, receipt.run_id)
    assert (after["calls"], after["reservations"]) == (before["calls"], before["reservations"]) == (1, 1)
    assert len(prov.calls) == 1                                             # no new model action
    assert (load_result(conn, artifacts, receipt.run_id).termination) == "lease_lost"
    assert verify_reference_run(conn, artifacts, receipt.run_id) == []


def test_stale_worker_cannot_append_or_finalize_after_takeover(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    fence = claim(conn, receipt.run_id, "A", 1, capture_code_provenance(), bind(e, receipt.run_id))
    wait_ref_lease_expired(conn, receipt.run_id)
    recover(conn, artifacts, receipt.run_id, worker_id="B")
    from somnia.reference import Recorder, begin_finalization
    rec = Recorder(conn, receipt.run_id, receipt.session_id, fence, "A")
    with pytest.raises(LeaseLost):
        rec.append("model.request", {"turn": 9}, ordinal="9")
    with pytest.raises(LeaseLost):
        begin_finalization(conn, receipt.run_id, fence=fence, worker_id="A", status="task_failed",
                           termination="turn_limit")
    assert verify_reference_run(conn, artifacts, receipt.run_id) == []     # B's finalization stands untouched


def test_settlement_racing_takeover_is_not_converted_to_uncertain(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    prov = e.runner.provider()

    def crash(name, info):
        if name == "gateway.after_settle":
            raise SimulatedCrash()                                          # receipt committed, worker dies
    with pytest.raises(SimulatedCrash):
        ReferenceWorker(connect_db, artifacts, e.runner, prov, worker_id="A", ttl_s=3, heartbeat_s=1000,
                        hook=crash).execute(receipt.run_id)
    wait_ref_lease_expired(conn, receipt.run_id)
    assert recover(conn, artifacts, receipt.run_id, worker_id="B") == "finalized:lease_lost"
    states = [r["state"] for r in conn.execute("SELECT state FROM reservations WHERE run_id = %s",
                                               (receipt.run_id,)).fetchall()]
    assert states == ["settled"]                                            # the receipt won; no spurious transition


# ---------------------------------------------------------------- finalization faults and recovery
@pytest.mark.parametrize("point", ["finalize.after_manifest_written", "finalize.after_result_written",
                                   "finalize.before_terminal_commit"])
def test_finalization_interrupted_at_each_boundary_recovers_without_restarting_the_loop(conn, connect_db, artifacts,
                                                                                         point):
    e = ref_env(conn, artifacts)
    receipt, data = admit_new(e)
    prov = e.runner.provider()

    def crash(name, info):
        if name == point:
            raise SimulatedCrash()
    with pytest.raises(SimulatedCrash):
        ReferenceWorker(connect_db, artifacts, e.runner, prov, worker_id="A", ttl_s=3, heartbeat_s=1000,
                        hook=crash).execute(receipt.run_id)
    st = status(conn, receipt.run_id)
    assert (st["status"], st["result_artifact"], st["final_event_count"]) == ("finalizing", None, None)  # no half row
    before = counts(conn, receipt.run_id)
    wait_ref_lease_expired(conn, receipt.run_id)
    assert recover(conn, artifacts, receipt.run_id, worker_id="B") == "finalized"
    after = counts(conn, receipt.run_id)
    assert after["events"] == before["events"] + 1 and after["calls"] == before["calls"]  # only the terminal event
    assert len(prov.calls) == 2
    assert verify_reference_run(conn, artifacts, receipt.run_id, expected_request_sha256=sha256_hex(data)) == []
    again = complete_finalization(conn, artifacts, receipt.run_id, fence=0, worker_id="nobody")  # idempotent read
    assert again == load_result(conn, artifacts, receipt.run_id)


def test_recorder_failure_stops_execution_and_finalizes_recorder_error(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    prov = e.runner.provider()

    def fault(event_type):
        if event_type == "model.response":
            raise OSError("recorder unavailable (injected)")
    out = ReferenceWorker(connect_db, artifacts, e.runner, prov, worker_id="A", recorder_fault=fault).execute(receipt.run_id)
    assert out == {"status": "infrastructure_failed", "termination": "recorder_error"}
    assert len(prov.calls) == 1                                            # no further model action after the fault
    assert counts(conn, receipt.run_id)["calls"] == 1                      # the ledger still has the real receipt
    assert verify_reference_run(conn, artifacts, receipt.run_id) == []


def test_operator_close_requires_a_blocked_run(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, *_ = run_to_turn_limit(connect_db, artifacts, e)
    with pytest.raises(ReferenceLifecycleViolation, match="only a blocked"):
        close_blocked(conn, artifacts, receipt.run_id, actor="op", reason="x")


# ---------------------------------------------------------------- prefix, suffix and corruption
def test_terminal_session_is_sealed_against_any_suffix(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, *_ = run_to_turn_limit(connect_db, artifacts, e)
    with pytest.raises(ReferenceLifecycleViolation, match="sealed"), translating():
        record_event(conn, session_id=receipt.session_id, seq=9, event_type="run.terminated", payload={},
                     idempotency_key="again")
    with pytest.raises(ReferenceLifecycleViolation, match="terminal"), translating():
        conn.execute("UPDATE reference_runs SET close_reason = 'x' WHERE id = %s", (receipt.run_id,))


def test_verifier_detects_an_unauthorized_suffix_and_tampered_commitments(conn, connect_db, artifacts):
    """Bypass the database guards as a superuser would (session_replication_role = replica disables triggers)
    and check that independent verification still reports each tampering."""
    e = ref_env(conn, artifacts)
    receipt, *_ = run_to_turn_limit(connect_db, artifacts, e)
    assert verify_reference_run(conn, artifacts, receipt.run_id) == []
    with conn.transaction():
        conn.execute("SET LOCAL session_replication_role = replica")
        last = conn.execute("SELECT event_hash FROM events WHERE session_id = %s ORDER BY seq DESC LIMIT 1",
                            (receipt.session_id,)).fetchone()["event_hash"]
        conn.execute("INSERT INTO events (project_id, session_id, seq, event_type, payload, origin, idempotency_key,"
                     " payload_hash, prev_hash, event_hash) VALUES (%s, %s, 9, 'model.request', '{}', 'mock', 'tamper',"
                     " 'x', %s, %s)", (e.project_id, receipt.session_id, last, "f" * 64))
    problems = verify_reference_run(conn, artifacts, receipt.run_id)
    assert any("suffix" in p for p in problems)


def test_verifier_detects_missing_or_corrupted_result_bytes(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, *_ = run_to_turn_limit(connect_db, artifacts, e)
    sha = status(conn, receipt.run_id)["result_artifact"]
    path = Path(artifacts.root) / sha[:2] / sha
    path.write_bytes(path.read_bytes().replace(b"turn_limit", b"turn_limiX"))
    assert any("corrupted" in p for p in verify_reference_run(conn, artifacts, receipt.run_id))
    path.unlink()
    assert any("missing" in p for p in verify_reference_run(conn, artifacts, receipt.run_id))


def test_frozen_prefix_rejects_new_action_events_during_finalization(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)

    def crash(name, info):
        if name == "finalize.after_manifest_written":
            raise SimulatedCrash()
    with pytest.raises(SimulatedCrash):
        ReferenceWorker(connect_db, artifacts, e.runner, e.runner.provider(), worker_id="A",
                        hook=crash).execute(receipt.run_id)
    n = counts(conn, receipt.run_id)["events"]
    with pytest.raises(ReferenceLifecycleViolation, match="frozen"), translating():
        record_event(conn, session_id=receipt.session_id, seq=n + 1, event_type="model.request", payload={},
                     idempotency_key="late-action")


# ---------------------------------------------------------------- mock-only and the trusted demonstration
def test_reference_worker_refuses_non_mock_providers(conn, connect_db, artifacts):
    e = ref_env(conn, artifacts)

    class RealLooking(MockProvider):
        is_mock, unit = False, "CAD_MICRO"
    with pytest.raises(ValueError, match="mock"):
        ReferenceWorker(connect_db, artifacts, e.runner, RealLooking(e.runner.script), worker_id="W")


def test_trusted_demonstration_end_to_end(connect_db, artifacts):
    out = run_demo(connect_db, artifacts)
    t, b = out["turn_limit_run"], out["blocked_run"]
    assert t["verification_problems"] == [] and t["duplicate_admission_created"] is False
    assert t["outcome"] == {"status": "task_failed", "termination": "turn_limit"} and t["provider_sends"] == 2
    assert b["outcome"]["status"] == "blocked" and b["provider_sends"] == 1
    assert b["closed_status"] == "infrastructure_failed/operator_closed_while_blocked"
    assert b["snapshot_after_close"]["outstanding_request_count"] == 1                 # liability retained
    assert b["retry_admission"] == {"same_slot_new_run": "rejected:slot_already_admitted",
                                    "attempt_2": "rejected:retry_not_implemented"}
    assert b["verification_problems"] == [] and b["ledger_mismatches"] == []


def test_cli_reference_views_verify_and_never_migrate(db_url, connect_db, artifacts, monkeypatch, capsys):
    from somnia import cli
    monkeypatch.setenv("SOMNIA_DATABASE_URL", db_url)
    monkeypatch.setenv("SOMNIA_ARTIFACT_DIR", str(artifacts.root))
    e = ref_env(connect_db(), artifacts)
    receipt, data, *_ = run_to_turn_limit(connect_db, artifacts, e)
    capsys.readouterr()
    cli.main(["reference", "verify", str(receipt.run_id), "--request-sha256", sha256_hex(data)])
    assert json.loads(capsys.readouterr().out) == {"ok": True, "problems": []}
    cli.main(["reference", "accounting", str(receipt.run_id)])
    acc = json.loads(capsys.readouterr().out)
    assert acc["owner_id"] == str(receipt.run_id) and acc["unit"] == "MOCK_MICRO" and acc["snapshot"]["as_of"]
    cli.main(["reference", "status", str(receipt.run_id)])
    assert json.loads(capsys.readouterr().out)["status"] == "task_failed"
