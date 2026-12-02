"""Migration 0004 (execution owners, reference runs, owner-bound ledger): fresh install, upgrade of a disposable
0003 database with legitimate unresolved/settled legacy data, atomic refusal of inconsistent history, and the
ownership/attempt joins enforced by the database. Disposable PostgreSQL databases only."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from conftest import _with_db, make_run
from reference_support import admit_new, ref_env
from somnia import budget
from somnia.artifacts import ArtifactStore
from somnia.config import Settings
from somnia.db import connect
from somnia.engine import create_run
from somnia.errors import (IdempotencyConflict, ImmutableRecordError, InvalidReservationTransition,
                           OwnershipViolation, translating)
from somnia.gateway import OperatorRecord, record_response
from somnia.interfaces import ProviderResponse
from somnia.migrate import migrate, status
from somnia.projects import create_project
from test_d048_legacy_and_races import legacy_rows, held_and_confirmed


@pytest.fixture
def db_at():
    """Factory for a separate disposable database migrated to a given target version."""
    base = Settings.from_env().database_url
    made: list[tuple[str, list]] = []

    def make(target: int):
        name = f"somnia_m4_{uuid.uuid4().hex[:10]}"
        with psycopg.connect(base, autocommit=True) as admin:
            admin.execute(f'CREATE DATABASE "{name}"')
        url = _with_db(base, name)
        conns: list = []
        made.append((name, conns))

        def _open():
            c = connect(url)
            conns.append(c)
            return c
        assert migrate(_open(), target=target) == list(range(1, target + 1))
        return _open
    yield make
    for name, conns in made:
        for c in conns:
            c.close()
        with psycopg.connect(base, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def ledger_state(conn) -> dict:
    """Everything the upgrade must preserve, keyed by identity."""
    q = lambda sql: [dict(r) for r in conn.execute(sql).fetchall()]  # noqa: E731
    return {
        "reservations": q("SELECT id, envelope_id, idempotency_key, run_id, stage_attempt_id, purpose, provider, model,"
                          " amount_micro, pricing_snapshot, state, actual_micro, request_id FROM reservations ORDER BY id"),
        "requests": q("SELECT reservation_id, run_id, stage_attempt_id, request_key, prompt_artifact FROM provider_requests"
                      " ORDER BY reservation_id"),
        "calls": q("SELECT id, reservation_id, run_id, stage_attempt_id, request_key, prompt_artifact, response_artifact,"
                   " input_tokens, output_tokens, request_id FROM provider_calls ORDER BY id"),
        "sends": q("SELECT reservation_id, fence, worker_id, ended_at, outcome FROM provider_request_sends ORDER BY 1"),
        "residuals": q("SELECT reservation_id, envelope_id, amount_micro, released_at FROM request_residual_holds ORDER BY 1"),
        "discrepancies": q("SELECT id, reservation_id, delta_micro, status FROM billing_discrepancies ORDER BY id"),
        "operator": q("SELECT provider_call_id, reservation_id, prompt_recorded FROM operator_recorded_responses ORDER BY 1"),
        "envelopes": q("SELECT id, reserved_micro, confirmed_micro, limit_micro FROM budget_envelopes ORDER BY id"),
        "runs": q("SELECT id, project_id, snapshot_id, envelope_id, status, current_stage FROM sleep_runs ORDER BY id"),
        "transitions": q("SELECT count(*) AS n FROM reservation_transitions"),
    }


def alert_kinds(conn, pid) -> list:
    return sorted((a["kind"], a.get("reservation_id")) for a in budget.alerts(conn, pid))


# ---------------------------------------------------------------- upgrade 0003 -> 0004 with legitimate legacy data
def test_upgrade_from_0003_preserves_identities_bytes_residuals_discrepancies_and_alerts(db_at, tmp_path):
    open_db = db_at(2)
    conn, art = open_db(), ArtifactStore(tmp_path / "artifacts")
    # project A: a reconciled-at-zero legacy request, never retried -> outstanding with a NONZERO residual hold
    a = legacy_rows(conn, art, retried=False, operator_micro=0)
    # project B: reconciled at zero, retried; its late response is then recorded by an operator -> open discrepancy
    b = legacy_rows(conn, art, retried=True, operator_micro=0)
    assert migrate(conn, target=3) == [3]
    late = ProviderResponse('{"legacy": "late response (synthetic)"}\r\nline 2 é', 400, 250, "legacy-req-1")
    record_response(conn, art, b["orphan"], late, operator=OperatorRecord("op", "provider export of this request"))
    # a standalone manual (owner-less) hold, still reserved
    manual = budget.reserve(conn, envelope_id=a["run"]["envelope_id"], amount_micro=7, idempotency_key=uuid.uuid4().hex,
                            purpose="manual", provider="mock", model="m", pricing_snapshot={})
    before = ledger_state(conn)
    alerts_before = {p: alert_kinds(conn, p) for p in (a["pid"], b["pid"])}
    held_before = held_and_confirmed(conn, a["run"]["envelope_id"])
    assert any(r["released_at"] is None and r["amount_micro"] > 0 for r in before["residuals"])  # legitimate residual
    assert any(d["status"] == "open" for d in before["discrepancies"])                            # legitimate discrepancy
    assert {k for v in alerts_before.values() for k, _ in v} >= {"outstanding_request", "open_discrepancy"}
    response_bytes = {c["response_artifact"]: art.get(c["response_artifact"]) for c in before["calls"]}

    assert migrate(conn) == [4]
    assert [(s["version"], s["state"]) for s in status(conn)][-1] == (4, "ok")
    assert ledger_state(conn) == before                                   # identities, states, counters unchanged
    assert {p: alert_kinds(conn, p) for p in (a["pid"], b["pid"])} == alerts_before  # genuine alerts NOT erased
    assert held_and_confirmed(conn, a["run"]["envelope_id"]) == held_before
    for sha, data in response_bytes.items():
        assert art.get(sha) == data                                       # exact response bytes (incl. CRLF, UTF-8)
    for pid in (a["pid"], b["pid"]):
        assert budget.ledger_mismatches(conn, pid) == []
    owners = conn.execute("SELECT id, kind, project_id, envelope_id FROM execution_owners ORDER BY id").fetchall()
    assert [(o["id"], o["kind"], o["project_id"], o["envelope_id"]) for o in owners] == [
        (r["id"], "sleep", r["project_id"], r["envelope_id"]) for r in before["runs"]]
    # the historical owner-less manual hold keeps working with its normal transitions
    budget.release_unsent(conn, manual.id, note="manual hold released")
    assert conn.execute("SELECT state FROM reservations WHERE id = %s", (manual.id,)).fetchone()["state"] == "released"


def test_upgrade_aborts_atomically_on_inconsistent_owner_relationships(db_at, tmp_path):
    open_db = db_at(3)
    conn = open_db()
    pid = create_project(conn, f"m4-{uuid.uuid4().hex[:8]}")
    run = make_run(conn, pid)
    other = budget.create_envelope(conn, pid, "other-envelope", unit="MOCK_MICRO", limit_micro=10_000)
    bad = budget.reserve(conn, envelope_id=other, amount_micro=5, idempotency_key=uuid.uuid4().hex, purpose="x",
                         provider="mock", model="m", pricing_snapshot={}, run_id=run["run_id"])
    before = ledger_state(conn)
    with pytest.raises(psycopg.Error, match=str(bad.id)) as e:
        migrate(conn)
    assert e.value.sqlstate == "SO001"
    assert [(s["version"], s["state"]) for s in status(conn)][-1] == (4, "pending")
    assert conn.execute("SELECT to_regclass('somnia.execution_owners') AS t").fetchone()["t"] is None  # nothing installed
    assert ledger_state(conn) == before                                                              # nothing repaired


# ---------------------------------------------------------------- ownership on a fresh 0004 database
def test_sleep_runs_register_owners_once_and_keep_idempotent_creation(conn, project):
    run = make_run(conn, project["id"], key="m4-idem")
    again = create_run(conn, project_id=project["id"], snapshot_id=run["snapshot_id"], envelope_id=run["envelope_id"],
                       config=__import__("conftest").load_config(), idempotency_key="m4-idem")
    assert again == run["run_id"]
    owner = conn.execute("SELECT kind, project_id, envelope_id FROM execution_owners WHERE id = %s",
                         (run["run_id"],)).fetchall()
    assert [(o["kind"], o["project_id"], o["envelope_id"]) for o in owner] == [("sleep", project["id"], run["envelope_id"])]


def test_orphan_and_mixed_kind_owners_are_refused_at_commit(conn, project, artifacts):
    env = budget.create_envelope(conn, project["id"], "e", unit="MOCK_MICRO", limit_micro=1)
    with pytest.raises(OwnershipViolation, match="subtype"), translating():
        with conn.transaction():
            conn.execute("INSERT INTO execution_owners (id, kind, project_id, envelope_id) VALUES (%s, 'reference', %s, %s)",
                         (uuid.uuid4(), project["id"], env))
    run = make_run(conn, project["id"])
    art = artifacts.put(conn, b"{}", media_type="application/json", origin="derived")
    with pytest.raises(psycopg.errors.ForeignKeyViolation):  # a reference subtype cannot reuse a sleep owner's id
        with conn.transaction():
            sid = conn.execute("INSERT INTO sessions (project_id, partition, origin, purpose, agent_config_hash)"
                               " VALUES (%s, 'development', 'mock', 'experience', 'x') RETURNING id",
                               (project["id"],)).fetchone()["id"]
            conn.execute("INSERT INTO reference_runs (id, project_id, envelope_id, session_id, request_sha256,"
                         " request_artifact, slot_commitment, attempt_no, partition, observation_kind, status)"
                         " VALUES (%s, %s, %s, %s, %s, %s, %s, 1, 'development', 'mock_model_development', 'admitted')",
                         (run["run_id"], project["id"], run["envelope_id"], sid, "0" * 64, art, "1" * 64))


def test_reservation_owner_envelope_and_attempt_joins_are_enforced(conn, project):
    run = make_run(conn, project["id"])
    other_run = make_run(conn, project["id"], envelope="mock-other")
    att_other = conn.execute("INSERT INTO stage_attempts (run_id, stage, fence, worker_id, status, input_hash)"
                             " VALUES (%s, 'consolidate', 1, 'w', 'running', 'x') RETURNING id",
                             (other_run["run_id"],)).fetchone()["id"]

    def reserve(**kw):
        args = dict(envelope_id=run["envelope_id"], amount_micro=5, idempotency_key=uuid.uuid4().hex, purpose="x",
                    provider="mock", model="m", pricing_snapshot={}, run_id=run["run_id"])
        args.update(kw)
        return budget.reserve(conn, **args)
    with pytest.raises(OwnershipViolation, match="envelope"):
        reserve(envelope_id=other_run["envelope_id"])                    # not the owner's envelope
    with pytest.raises(OwnershipViolation, match="stage attempt"):
        reserve(stage_attempt_id=att_other)                               # another run's stage attempt
    with pytest.raises((OwnershipViolation, psycopg.Error)):
        reserve(reference_call_attempt_id=uuid.uuid4())                   # reference attempt on a sleep owner
    with pytest.raises((OwnershipViolation, psycopg.Error)):
        reserve(run_id=uuid.uuid4())                                      # no such owner
    ok = reserve()                                                        # owned manual hold on its own envelope
    with pytest.raises(InvalidReservationTransition), translating():      # provenance is immutable on update
        conn.execute("UPDATE reservations SET purpose = 'other' WHERE id = %s", (ok.id,))
    with pytest.raises(IdempotencyConflict):                              # replay must echo FULL provenance
        budget.reserve(conn, envelope_id=run["envelope_id"], amount_micro=5, idempotency_key=conn.execute(
            "SELECT idempotency_key FROM reservations WHERE id = %s", (ok.id,)).fetchone()["idempotency_key"],
            purpose="different purpose", provider="mock", model="m", pricing_snapshot={}, run_id=run["run_id"])


def test_null_owner_reservations_never_acquire_requests_or_calls(conn, project, artifacts):
    env = budget.create_envelope(conn, project["id"], "manual", unit="MOCK_MICRO", limit_micro=100)
    manual = budget.reserve(conn, envelope_id=env, amount_micro=5, idempotency_key=uuid.uuid4().hex, purpose="manual",
                            provider="mock", model="m", pricing_snapshot={})
    p = artifacts.put(conn, b"prompt", media_type="text/plain", origin="mock")
    with pytest.raises(psycopg.Error):  # run_id is NOT NULL on provider_requests, and the guard refuses it anyway
        conn.execute("INSERT INTO provider_requests (reservation_id, run_id, stage_attempt_id, request_key, provider,"
                     " model, is_mock, prompt_artifact) VALUES (%s, NULL, NULL, %s, 'mock', 'm', true, %s)",
                     (manual.id, "a" * 64, p))
    budget.settle(conn, manual.id, actual_micro=3, request_id="manual")  # its normal budget transitions still work
    assert budget.ledger_mismatches(conn, project["id"]) == []


def test_owner_and_attempt_rows_are_immutable(conn, artifacts):
    e = ref_env(conn, artifacts)
    receipt, _ = admit_new(e)
    with pytest.raises(ImmutableRecordError), translating():
        conn.execute("UPDATE execution_owners SET envelope_id = envelope_id WHERE id = %s", (receipt.run_id,))
    with pytest.raises(psycopg.Error):
        conn.execute("DELETE FROM reference_runs WHERE id = %s", (receipt.run_id,))
    with pytest.raises(psycopg.Error):  # admitted identity and request commitment cannot change
        conn.execute("UPDATE reference_runs SET request_sha256 = %s WHERE id = %s", ("f" * 64, receipt.run_id))
