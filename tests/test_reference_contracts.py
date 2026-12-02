"""A2.1 shared reference contracts: golden canonicalization vectors and strict wire rules. DB-free."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from reference_vectors import RUN_ID, docs, request, result
from somnia.dev_eval.task import INPUT_SHA256 as B1_INPUT_SHA256, TASK_SHA256 as B1_TASK_SHA256
from somnia.dev_eval.scorer import ORACLE_SHA256 as B1_ORACLE_SHA256
from somnia.export_verify import export_digest
from somnia.public_tasks import CHECKPOINT_V2, CHECKPOINT_V2_INPUT, CHECKPOINT_V2_SHA256
from somnia.reference_contracts import (AccountingSnapshot, ArtifactRef, DocumentRef, InterventionPlan,
                                        KnowledgeContext, Observation, ReferenceRunRequest, ReferenceRunResult,
                                        SubmissionFile, SubmissionSpec, workspace_path_problem)
from somnia.reference_profile import a21_runner
from somnia.wire import WireError, canonical_bytes, document_digest, model_bytes, model_digest, parse_model, sha256_hex

# ---------------------------------------------------------------- golden vectors (consolidated proposal section 9)
PUBLIC_TASK_V2 = "1c21524a5e6d22e3350c08b5ab382e9d5cbadf7e7d849a7225a70a220baff13a"
INPUT_BYTES = "e0313db996d1965713ff0301b656eee733943e0a9947e4db1a07eae2930948a7"
INTERRUPTED_PLAN = "0c6ef84443007df1ebc817a833b3f5c4d2c01957c82d92c62bef73bb2852c6fd"
STRICT_SCALAR = "4b6f73fcfb06ade50d96b98bb6f37bcdc9550ba472c522829440bbbe7e04e6ea"
# A2.1 full-message vectors (fixed synthetic values in tests/reference_vectors.py)
FULL_REQUEST = "03de612b9b2fb45176a00443da6b109f859d443e0045c3b363e321e9ab98b0f9"
FULL_RESULT = "edf4bae81273ba285e1382db7488ef1665f7e8afa40b6895ad51028a10d30e28"
# Accepted B1 commitments must not move
B1_TASK = "2c386791f217f192f9ce6e4730a0ad9c4a4dc152677faf06c64e333c19f45304"


def test_consolidated_golden_vectors_reproduce():
    assert sha256_hex(CHECKPOINT_V2_INPUT) == INPUT_BYTES == CHECKPOINT_V2.input_sha256
    assert model_digest(CHECKPOINT_V2) == PUBLIC_TASK_V2 == CHECKPOINT_V2_SHA256
    plan = InterventionPlan(schema_version=1, kind="cut_first_completed_change",
                            mechanism_id="trusted-fixture-barrier-v1", restarts=1)
    assert model_bytes(plan) == (b'{"kind":"cut_first_completed_change","mechanism_id":"trusted-fixture-barrier-v1",'
                                 b'"restarts":1,"schema_version":1}')
    assert model_digest(plan) == INTERRUPTED_PLAN
    scalar = {"counter": 3, "optional": None, "run_id": "12345678-1234-4234-8234-123456789abc", "text": "café"}
    assert canonical_bytes(scalar) == '{"counter":3,"optional":null,"run_id":"12345678-1234-4234-8234-123456789abc","text":"café"}'.encode()
    assert document_digest(scalar) == STRICT_SCALAR


def test_full_request_and_result_vectors_and_round_trip():
    req, res = request(), result()
    assert model_digest(req) == FULL_REQUEST and model_digest(res) == FULL_RESULT
    for model, cls in ((req, ReferenceRunRequest), (res, ReferenceRunResult)):
        data = model_bytes(model)
        assert parse_model(cls, data) == model
        pretty = json.dumps(json.loads(data), indent=3, sort_keys=False).encode()  # whitespace/member order
        reordered = json.dumps(dict(reversed(list(json.loads(data).items())))).encode()
        assert model_bytes(parse_model(cls, pretty)) == model_bytes(parse_model(cls, reordered)) == data


def test_b1_commitments_unchanged():
    assert B1_TASK_SHA256 == B1_TASK
    assert B1_INPUT_SHA256 == INPUT_BYTES  # same public input bytes; v1 and v2 are distinct task versions
    assert B1_ORACLE_SHA256 and B1_TASK_SHA256 != CHECKPOINT_V2_SHA256


def test_escaped_and_raw_unicode_decode_to_the_same_canonical_bytes():
    raw = '{"counter":3,"optional":null,"run_id":"12345678-1234-4234-8234-123456789abc","text":"café"}'.encode()
    esc = b'{"text":"caf\\u00e9","run_id":"12345678-1234-4234-8234-123456789abc","optional":null,"counter":3}'
    from somnia.wire import loads_strict
    assert canonical_bytes(loads_strict(raw)) == canonical_bytes(loads_strict(esc))


# ---------------------------------------------------------------- strict wire rejections
def _req_json() -> dict:
    return json.loads(model_bytes(request()))


@pytest.mark.parametrize("wire, code", [
    (b'{"a":1,"a":2}', "duplicate_key"),
    (b'{"a":1.0}', "non_integer_number"),
    (b'{"a":1e3}', "non_integer_number"),
    (b'{"a":NaN}', "non_finite_number"),
    (b'{"a":Infinity}', "non_finite_number"),
    (b'\xef\xbb\xbf{"a":1}', "byte_order_mark"),
    (b'{"a":"\xff"}', "invalid_utf8"),
    (b'{"a":"\\ud800"}', "unpaired_surrogate"),
    (b'{"a":"x\\u0000y"}', "nul_in_text"),
    (b'{"a":9007199254740992}', "integer_out_of_range"),
    (b'{"a":', "malformed_json"),
])
def test_noncanonical_or_ambiguous_wire_is_rejected(wire, code):
    with pytest.raises(WireError) as e:
        parse_model(ReferenceRunRequest, wire)
    assert e.value.code == code


def _mutated(path: list, value, *, delete=False) -> bytes:
    d = _req_json()
    node = d
    for k in path[:-1]:
        node = node[k]
    if delete:
        del node[path[-1]]
    else:
        node[path[-1]] = value
    return json.dumps(d).encode()


@pytest.mark.parametrize("path, value, delete", [
    (["requested_seed"], None, True),
    (["limits", "max_turns"], True, False),               # boolean is not an integer (strict int)                     # omitted nullable key
    (["knowledge", "skill_set_id"], None, True),
    (["unexpected"], 1, False),                           # unknown field
    (["schema_version"], True, False),                    # boolean is not an integer
    (["limits", "max_turns"], "2", False),                # string is not an integer
    (["limits", "max_turns"], 0, False),                  # positive limit
    (["limits", "max_tool_requests"], -1, False),
    (["limits", "max_output_tokens_per_call"], 5000, False),  # exceeds cumulative cap
    (["run_id"], "0000000A-0000-4000-8000-000000000001", False),  # UUID lexical form (lowercase only)
    (["run_id"], "{" + RUN_ID + "}", False),
    (["image_id"], "sha256:XYZ", False),
    (["partition"], "validation", False),                 # development only
    (["observation_kind"], "real_experimental_observation", False),
    (["model", "provider_id"], "anthropic", False),       # mock only
    (["model", "revision"], "2026-01-01", False),         # no fake revision
    (["public_task_sha256"], "0" * 64, False),            # must equal the task document digest
    (["task", "canonical_sha256"], "1" * 64, False),      # DocumentRef byte/canonical mismatch
    (["task", "artifact", "store"], "evaluator_dev_cas", False),  # learner record cannot reference evaluator store
])
def test_request_model_violations_are_rejected(path, value, delete):
    with pytest.raises(WireError) as e:
        parse_model(ReferenceRunRequest, _mutated(path, value, delete=delete))
    assert e.value.code == "invalid_document"


def test_unsorted_or_duplicate_unordered_arrays_are_rejected():
    req = request()
    f = req.submission.files[0]
    with pytest.raises(ValidationError):
        SubmissionSpec(files=(f, f), total_max_bytes=f.max_bytes)
    b = SubmissionFile(path="b.py", media_type=f.media_type, encoding="utf-8", max_bytes=1, required=False)
    a = SubmissionFile(path="a.py", media_type=f.media_type, encoding="utf-8", max_bytes=1, required=False)
    with pytest.raises(ValidationError):
        SubmissionSpec(files=(b, a), total_max_bytes=10)
    SubmissionSpec(files=(a, b), total_max_bytes=10)
    with pytest.raises(ValidationError):
        AccountingSnapshot(as_of="2026-12-01T00:00:00.000000Z", reservation_ids=(RUN_ID, RUN_ID), confirmed_micro=0,
                           ordinary_hold_micro=0, residual_hold_micro=0, outstanding_request_count=0,
                           open_permit_count=0, operator_only_count=0, open_discrepancy_count=0)


def test_meaningful_order_is_preserved_and_hash_sensitive():
    entry = CHECKPOINT_V2.model_dump(mode="json")
    entry["entrypoint"] = list(reversed(entry["entrypoint"]))
    assert document_digest(entry) != CHECKPOINT_V2_SHA256


@pytest.mark.parametrize("path, problem", [
    ("../x", "invalid_component"), ("/abs", "absolute_or_separator"), ("a\\b", "absolute_or_separator"),
    ("c:x", "absolute_or_separator"), ("NUL.txt", "reserved_device_name"), ("com1", "reserved_device_name"),
    ("trail.", "trailing_dot"), ("a/b/c/d/e", "too_deep"), (".hidden", "invalid_component"), ("", "absolute_or_separator"),
])
def test_workspace_path_rules(path, problem):
    assert workspace_path_problem(path) == problem


def test_case_insensitive_and_prefix_collisions_are_rejected():
    f = request().submission.files[0]
    with pytest.raises(ValidationError):
        SubmissionSpec(files=(f.model_copy(update={"path": "A.py"}), f.model_copy(update={"path": "a.py"})),
                       total_max_bytes=f.max_bytes * 2)
    with pytest.raises(ValidationError):
        SubmissionSpec(files=(f.model_copy(update={"path": "state"}), f.model_copy(update={"path": "state/x"})),
                       total_max_bytes=f.max_bytes * 2)


def test_timestamp_lexical_form():
    ok = dict(reservation_ids=(), confirmed_micro=0, ordinary_hold_micro=0, residual_hold_micro=0,
              outstanding_request_count=0, open_permit_count=0, operator_only_count=0, open_discrepancy_count=0)
    AccountingSnapshot(as_of="2026-12-01T10:11:12.123456Z", **ok)
    for bad in ("2026-12-01T10:11:12Z", "2026-12-01 10:11:12.123456Z", "2026-12-01T10:11:12.123456+00:00",
                "2026-13-01T10:11:12.123456Z"):
        with pytest.raises(ValidationError):
            AccountingSnapshot(as_of=bad, **ok)


# ---------------------------------------------------------------- cross-field rules
def test_result_status_termination_and_submission_rules():
    base = result()
    with pytest.raises(ValidationError):
        base.model_validate({**base.model_dump(), "status": "completed", "termination": "turn_limit"})
    with pytest.raises(ValidationError):  # completed claim without collected files (contradiction)
        base.model_validate({**base.model_dump(), "status": "completed", "termination": "submitted"})
    with pytest.raises(ValidationError):  # no_submission needs observed missing required bytes
        base.model_validate({**base.model_dump(), "termination": "no_submission"})
    ReferenceRunResult.model_validate({**base.model_dump(), "termination": "no_submission",
                                       "intake_violations": ({"path": "indexer.py", "code": "missing_required"},)})
    with pytest.raises(ValidationError):  # malformed needs an attributed non-missing violation
        base.model_validate({**base.model_dump(), "termination": "malformed_submission",
                             "intake_violations": ({"path": "indexer.py", "code": "missing_required"},)})
    with pytest.raises(ValidationError):  # accounting owner must be the run
        base.model_validate({**base.model_dump(), "accounting": {**base.accounting.model_dump(),
                                                                  "owner_id": "00000000-0000-4000-8000-0000000000ff"}})


def test_intervention_plan_fields_are_paired():
    InterventionPlan(schema_version=1, kind="none", mechanism_id="none", restarts=0)
    for kind, mech, restarts in (("none", "trusted-fixture-barrier-v1", 0), ("cut_first_completed_change", "none", 1),
                                 ("cut_first_completed_change", "trusted-fixture-barrier-v1", 0)):
        with pytest.raises(ValidationError):
            InterventionPlan(schema_version=1, kind=kind, mechanism_id=mech, restarts=restarts)


def test_knowledge_context_distinguishes_absence_from_bindings():
    none = request().knowledge
    assert none.mode == "none" and none.rendered_tokens == 0
    with pytest.raises(ValidationError):
        KnowledgeContext(**{**none.model_dump(), "rendered_tokens": 5})
    with pytest.raises(ValidationError):
        KnowledgeContext(**{**none.model_dump(), "mode": "frozen_export"})  # bindings missing


def test_observation_never_fabricates_a_value():
    Observation(status="observed", value=0, reason=None)  # a true measured zero is allowed
    for bad in ({"status": "unavailable", "value": 0, "reason": "x"}, {"status": "observed", "value": None,
                                                                        "reason": None},
                {"status": "unavailable", "value": None, "reason": None}):
        with pytest.raises(ValidationError):
            Observation(**bad)


def test_d035_export_digest_is_not_an_artifact_byte_hash():
    """The canonical whole-document export digest and the byte hash of an export file differ in general; the
    contract keeps them in distinct fields and the wire codec never substitutes one for the other."""
    export = {"schema_version": 2, "canonicalization": "somnia-cjson-v1", "members": [], "b": 1, "a": "x"}
    file_bytes = json.dumps(export, indent=2).encode()     # how an export file may be formatted on disk
    assert export_digest(export) == document_digest(export)  # same canonical rule ...
    assert sha256_hex(file_bytes) != export_digest(export)   # ... but a byte hash is a different commitment
    fields = KnowledgeContext.model_fields
    assert "export_digest" in fields and "export" in fields   # separate names: D035 digest vs ArtifactRef bytes


def test_registered_profiles_are_deterministic():
    a, b = a21_runner(), a21_runner()
    assert (a.runner_config_sha256, a.tool_profile_sha256, a.capabilities_sha256, a.gateway_config_sha256) == (
        b.runner_config_sha256, b.tool_profile_sha256, b.capabilities_sha256, b.gateway_config_sha256)
    assert a.capabilities.image_id is None and a.capabilities.sandbox == "absent"  # no fabricated image identity
    assert docs()["task"].canonical_sha256 == CHECKPOINT_V2_SHA256
    with pytest.raises(ValidationError):
        DocumentRef(artifact=ArtifactRef(store="learner_cas", sha256="a" * 64, byte_length=1,
                                         media_type="text/plain; charset=utf-8"), canonical_sha256="a" * 64)
