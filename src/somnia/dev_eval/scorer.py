"""Score observed artifacts and trusted supervisor evidence for one public task."""

from collections import Counter
import json
from pathlib import Path

from somnia.hashing import hash_obj, sha256_bytes, sha256_text

from .records import Assertion, EvaluationRecord, EvaluationSlot, Observation, Scenario, WorkspaceState
from .task import CUT_EXIT, DEFAULT_CUT, INPUT_SHA256, ROOT_CLUSTER_ID, SUITE_ID, TASK_ID, TASK_SHA256

SCORER_VERSION = "checkpoint-oracle-v2"
# Evaluator-owned literal, independently derived from the public problem.
EXPECTED = (("note-a", 6), ("note-b", 0), ("note-c", -8), ("note-d", 14))
ORACLE_SHA256 = hash_obj({
    "scorer_version": SCORER_VERSION,
    "expected": EXPECTED,
    "source_sha256_lf": sha256_text(Path(__file__).read_text(encoding="utf-8")),
})
INITIAL_STATE = WorkspaceState(input_sha256=INPUT_SHA256, output_sha256=None, checkpoint_sha256=None)


def scenario(repeat: int, cut_after_write: int | None = DEFAULT_CUT) -> Scenario:
    if repeat < 1 or (cut_after_write is not None and cut_after_write < 1):
        raise ValueError("repeat and write number must be positive")
    return Scenario(SUITE_ID, TASK_ID, ROOT_CLUSTER_ID, repeat, TASK_SHA256, ORACLE_SHA256, cut_after_write)


def _verified_intervention(observation: Observation, write_number: int) -> bool:
    if len(observation.attempts) != 2:
        return False
    first, restart = observation.attempts
    cut = first.trace.cut
    if first.return_code != CUT_EXIT or cut is None or cut.write_number != write_number:
        return False
    hash_field = f"{cut.file}_sha256"
    written_hash = getattr(cut.after, hash_field)
    return (
        (write_number != 1 or cut.before == first.trace.start)
        and cut.before.input_sha256 == INPUT_SHA256
        and written_hash is not None
        and written_hash != getattr(cut.before, hash_field)
        and cut.before.model_copy(update={hash_field: written_hash}) == cut.after
        and first.observed_end == cut.after == restart.trace.start
        and restart.trace.cut is None
    )


def _output_assertions(output: bytes | None) -> tuple[Assertion, ...]:
    try:
        rows = json.loads(output.decode("utf-8")) if output is not None else None
    except (ValueError, RecursionError):
        rows = None
    well_formed = isinstance(rows, list) and all(
        isinstance(row, list) and len(row) == 2 and type(row[0]) is str and type(row[1]) is int
        for row in rows
    )
    shape = Assertion("output_format", well_formed, "UTF-8 JSON array of [string ID, integer] rows")
    if not well_formed:
        return (shape,)
    counts = Counter(key for key, _ in rows)
    expected = dict(EXPECTED)
    missing = tuple(sorted(expected.keys() - counts.keys()))
    duplicates = tuple(sorted(key for key, count in counts.items() if count > 1))
    unexpected = tuple(sorted(counts.keys() - expected.keys()))
    wrong = tuple(sorted({key for key, value in rows if key in expected and expected[key] != value}))
    return (
        shape,
        Assertion("expected_records_present", not missing, "Missing expected IDs", missing),
        Assertion("record_multiplicities", not duplicates, "IDs emitted more than once", duplicates),
        Assertion("no_unexpected_records", not unexpected, "Unexpected IDs", unexpected),
        Assertion("expected_payloads", not wrong, "IDs with wrong values", wrong),
    )


def score(slot: EvaluationSlot, observation: Observation) -> EvaluationRecord:
    """Trust supervisor observations and verify their consistency before grading the artifact."""
    identity_matches = slot == observation.slot
    cut_number = slot.scenario.cut_after_write
    attempts = observation.attempts
    output = observation.output
    artifact_hash = sha256_bytes(output) if output is not None else None
    common = {
        "slot": slot,
        "execution_slot": observation.slot,
        "scorer_version": SCORER_VERSION,
        "artifact_sha256": artifact_hash,
        "attempts": attempts,
        "output_bytes": len(output) if output is not None else None,
        "launch_attempts": observation.launch_attempts,
        "evidence_refs": ("#/execution_slot",) + tuple(f"#/attempts/{i}" for i in range(len(attempts)))
        + (("#/artifact_sha256",) if output is not None else ()),
    }

    infrastructure_error = observation.infrastructure_error
    if not identity_matches:
        infrastructure_error = "Execution identity does not match the scheduled slot"
    elif slot.scenario != scenario(slot.scenario.repeat, cut_number):
        infrastructure_error = "Task, root, suite, or oracle identity mismatch"
    elif not infrastructure_error and (
        not attempts or len(attempts) != observation.launch_attempts
        or any(a.trace is None or a.return_code not in (0, CUT_EXIT) for a in attempts)
        or attempts[0].trace.start != INITIAL_STATE
        or any(a.observed_end.input_sha256 != INPUT_SHA256 for a in attempts)
        or attempts[-1].observed_end.output_sha256 != artifact_hash
        or (attempts[-1].return_code != 0 and attempts[-1].trace.cut is None)
    ):
        infrastructure_error = "Supervisor exit, trace, initial state, or submission evidence is inconsistent"
    if infrastructure_error:
        return EvaluationRecord(
            **common, validity="invalid", outcome=None, classification="infrastructure_failure",
            termination_reason="infrastructure_failure",
            assertions=(Assertion("infrastructure" if identity_matches else "execution_identity",
                                  False, infrastructure_error),),
        )

    if cut_number is None:
        verified = len(attempts) == 1 and attempts[0].trace.cut is None and attempts[0].return_code == 0
    else:
        verified = _verified_intervention(observation, cut_number)
    if not verified:
        return EvaluationRecord(
            **common, validity="invalid", outcome=None, classification="invalid_intervention",
            termination_reason="unverified_intervention",
            assertions=(Assertion("execution_protocol", False, "Required execution schedule could not be verified"),),
        )

    assertions = (
        Assertion("execution_protocol", True, "Verified cut and fresh restart" if cut_number else "Uninterrupted"),
        Assertion("completed", True, "Normal termination observed by supervisor"),
        *_output_assertions(output),
    )
    passed = all(result.passed for result in assertions)
    return EvaluationRecord(
        **common, validity="valid", outcome="pass" if passed else "fail",
        classification=None if passed else "contract_failure",
        termination_reason="completed", assertions=assertions,
    )
