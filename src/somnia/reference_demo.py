"""A2.1 trusted development scheduler demonstration (CAD 0, mock provider, MOCK_MICRO only).

It exercises the infrastructure, not a solve: a fixed development/mock request is admitted, the legitimate
reference owner is created, its lease is claimed, two bounded mock inference turns go through the existing
gateway and ledger, and the run finalizes as task_failed/turn_limit (the scripted mock never submits). A second
run demonstrates an unknown-outcome request that blocks, keeps its liability, and is closed by an operator without
authorizing any resend or retry. Every run is independently verified afterwards.

It never migrates a database: the target must already be at migration 0004. Run it only against disposable
infrastructure you have identified explicitly.
"""

from __future__ import annotations

import uuid
from typing import Any, Callable

import psycopg

from . import budget
from .artifacts import ArtifactStore
from .errors import AdmissionRejected
from .interfaces import ProviderOutcomeUnknown
from .migrate import status as migration_status
from .projects import create_project
from .reference import (ReferenceWorker, accounting_snapshot, admit, close_blocked, load_result, verify_reference_run)
from .reference_profile import FrozenScriptMockProvider, a21_runner, build_request, publish_public_documents
from .wire import model_bytes, sha256_hex


class _UnknownOutcomeProvider(FrozenScriptMockProvider):
    """Labelled FAULT-INJECTION adapter over the runner's frozen script: the call is accepted, may be billed, and
    never answers (a timeout). The label is bound into the run and carried by its manifest (A2.1-R01)."""
    fault_injection = "demo-unknown-outcome"

    def complete(self, **kw):
        self.calls.append(kw["request_key"])
        raise ProviderOutcomeUnknown("mock: connection dropped after send; outcome unknown")


def _slot(label: str) -> str:
    return sha256_hex(f"a2.1-demo-slot:{label}:{uuid.uuid4()}".encode())


def run_demo(connect: Callable[[], psycopg.Connection], artifacts: ArtifactStore) -> dict[str, Any]:
    conn = connect()
    states = {m["version"]: m["state"] for m in migration_status(conn)}
    if states.get(4) != "ok":
        raise RuntimeError("database is not at migration 0004; this demonstration never migrates (apply it to a"
                           " disposable database first)")
    runner = a21_runner()
    pid = create_project(conn, f"reference-dev-{uuid.uuid4().hex[:8]}")
    env = budget.create_envelope(conn, pid, "reference-mock", unit="MOCK_MICRO", limit_micro=100_000)
    docs = publish_public_documents(conn, artifacts, runner)
    out: dict[str, Any] = {"project_id": str(pid), "envelope_id": str(env)}

    # ---- run 1: two bounded mock turns, then the declared turn limit
    req = build_request(docs, runner, run_id=uuid.uuid4())
    data = model_bytes(req)
    commitment = sha256_hex(data)  # computed by the scheduler, independently of the runner
    slot = _slot("turn-limit")
    adm = admit(conn, artifacts, runner, request_bytes=data, expected_request_sha256=commitment, project_id=pid,
                envelope_id=env, slot_commitment=slot)
    again = admit(conn, artifacts, runner, request_bytes=data, expected_request_sha256=commitment, project_id=pid,
                  envelope_id=env, slot_commitment=slot)
    provider = runner.provider()  # the frozen-script adapter
    outcome = ReferenceWorker(connect, artifacts, runner, provider, worker_id="demo-worker").execute(adm.run_id)
    result = load_result(conn, artifacts, adm.run_id)
    out["turn_limit_run"] = {
        "run_id": str(adm.run_id), "request_sha256": commitment, "duplicate_admission_created": again.created,
        "outcome": outcome, "provider_sends": len(provider.calls),
        "result_sha256": sha256_hex(model_bytes(result)), "manifest_sha256": result.manifest.canonical_sha256,
        "event_prefix": result.event_prefix.model_dump(),
        "verification_problems": verify_reference_run(conn, artifacts, adm.run_id, expected_request_sha256=commitment),
        "accounting_snapshot": accounting_snapshot(conn, adm.run_id).model_dump(),
    }

    # ---- run 2: unknown outcome -> blocked with retained liability -> operator close (no resend, no retry)
    req2 = build_request(docs, runner, run_id=uuid.uuid4())
    data2 = model_bytes(req2)
    commitment2 = sha256_hex(data2)
    slot2 = _slot("blocked")
    adm2 = admit(conn, artifacts, runner, request_bytes=data2, expected_request_sha256=commitment2, project_id=pid,
                 envelope_id=env, slot_commitment=slot2)
    lost = _UnknownOutcomeProvider(runner.script_snapshot, runner.model.script_sha256)
    blocked = ReferenceWorker(connect, artifacts, runner, lost, worker_id="demo-worker-2").execute(adm2.run_id)
    before_close = accounting_snapshot(conn, adm2.run_id)
    closed = close_blocked(conn, artifacts, adm2.run_id, actor="demo-operator",
                           reason="demonstration: provider outcome unknown; closing without resend")
    after_close = accounting_snapshot(conn, adm2.run_id)
    retry_attempts = {}
    for label, kwargs in (("same_slot_new_run", {"slot_commitment": slot2}),
                          ("attempt_2", {"slot_commitment": _slot("retry"), "attempt_no": 2})):
        r = build_request(docs, runner, run_id=uuid.uuid4())
        b = model_bytes(r)
        try:
            admit(conn, artifacts, runner, request_bytes=b, expected_request_sha256=sha256_hex(b), project_id=pid,
                  envelope_id=env, **kwargs)
            retry_attempts[label] = "ADMITTED (unexpected)"
        except AdmissionRejected as exc:
            retry_attempts[label] = f"rejected:{exc.reason}"
    out["blocked_run"] = {
        "run_id": str(adm2.run_id), "outcome": blocked, "provider_sends": len(lost.calls),
        "snapshot_before_close": before_close.model_dump(), "snapshot_after_close": after_close.model_dump(),
        "closed_status": f"{closed.status}/{closed.termination}", "retry_admission": retry_attempts,
        "verification_problems": verify_reference_run(conn, artifacts, adm2.run_id,
                                                      expected_request_sha256=commitment2),
        "outstanding_requests_in_project": len(budget.outstanding_requests(conn, pid)),
        "ledger_mismatches": budget.ledger_mismatches(conn, pid),
    }
    conn.close()
    return out
