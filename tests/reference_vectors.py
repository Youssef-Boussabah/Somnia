"""Fixed, DB-free reference-contract documents used as golden vectors (A2.1). Values are synthetic fixtures."""

from __future__ import annotations

from somnia.public_tasks import CHECKPOINT_V2, CHECKPOINT_V2_INPUT
from somnia.reference_contracts import (AccountingRef, ArtifactRef, DocumentRef, EventPrefix, ReferenceRunResult)
from somnia.reference_profile import a21_runner, build_request
from somnia.wire import model_bytes, sha256_hex

RUN_ID = "00000000-0000-4000-8000-000000000001"
SESSION_ID = "00000000-0000-4000-8000-000000000002"
ENVELOPE_ID = "00000000-0000-4000-8000-000000000003"


def doc(data: bytes) -> DocumentRef:
    sha = sha256_hex(data)
    return DocumentRef(artifact=ArtifactRef(store="learner_cas", sha256=sha, byte_length=len(data),
                                            media_type="application/json"), canonical_sha256=sha)


def docs(runner=None) -> dict:
    runner = runner or a21_runner()
    return {"task": doc(model_bytes(CHECKPOINT_V2)),
            "input": ArtifactRef(store="learner_cas", sha256=sha256_hex(CHECKPOINT_V2_INPUT),
                                 byte_length=len(CHECKPOINT_V2_INPUT), media_type="application/json"),
            "tool_profile": doc(model_bytes(runner.tool_profile)),
            "runner_config": doc(model_bytes(runner.runner_config))}


def request():
    return build_request(docs(), a21_runner(), run_id=RUN_ID)


def result():
    return ReferenceRunResult(
        schema_version=1, run_id=RUN_ID, request_sha256=sha256_hex(model_bytes(request())),
        observation_kind="mock_model_development", status="task_failed", termination="turn_limit", submitted=(),
        intake_violations=(), event_prefix=EventPrefix(store="learner_db", session_id=SESSION_ID, length=6,
                                                       head_event_hash="ab" * 32),
        accounting=AccountingRef(schema_version=1, ledger="learner_db", owner_id=RUN_ID, envelope_id=ENVELOPE_ID,
                                 unit="MOCK_MICRO", snapshot=None),
        manifest=doc(b'{"placeholder":"manifest bytes for the vector"}'))
