"""Trusted execution, direct oracle negative controls, and scheduled pairing."""

from dataclasses import replace
import json

import pytest

from somnia.dev_eval import checkpoint
from somnia.dev_eval.records import EvaluationSlot, PairPlan, pair_results
from somnia.dev_eval.scorer import INITIAL_STATE, scenario, score
from somnia.hashing import sha256_bytes


@pytest.fixture(scope="module")
def observations():
    cases = (
        ("reference", None), ("reference", 1), ("rebuild", 1), ("missing", 1),
        ("duplicate", 1), ("reference", 99), ("missing", None), ("duplicate", None),
    )
    return {(fixture, cut): checkpoint.execute_fixture(slot(cut, fixture=fixture)) for fixture, cut in cases}


def slot(cut=1, *, fixture="reference", repeat=1, condition=None, run=None):
    return EvaluationSlot(scenario(repeat, cut), condition or f"fixture-{fixture}",
                          run or f"{fixture}-{repeat}-{cut}", fixture)


@pytest.mark.parametrize(("fixture", "cut", "outcome", "file", "failure"), [
    ("reference", None, "pass", None, None),
    ("reference", 1, "pass", "output", None),
    ("rebuild", 1, "pass", "output", None),
    ("missing", 1, "fail", "checkpoint", "expected_records_present"),
    ("duplicate", 1, "fail", "output", "record_multiplicities"),
    ("missing", None, "pass", None, None),
    ("duplicate", None, "pass", None, None),
])
def test_trusted_fixtures(observations, fixture, cut, outcome, file, failure):
    observed = observations[fixture, cut]
    planned = slot(cut, fixture=fixture)
    result = score(planned, observed)
    assert result.slot == result.execution_slot == observed.slot == planned
    assert result.schema_version == 2
    assert (result.validity, result.outcome, result.termination_reason) == ("valid", outcome, "completed")
    assert result.classification == ("contract_failure" if failure else None)
    assert result.artifact_sha256 == sha256_bytes(observed.output)
    assert result.origin == "trusted_development_fixture"
    assert result.slot.learning_run_id is result.slot.skill_set_id is result.slot.skill_set_digest is None
    first = result.attempts[0]
    assert first.trace.start == INITIAL_STATE
    if file:
        restart = result.attempts[1]
        assert [a.return_code for a in result.attempts] == [75, 0]
        boundary = first.trace.cut
        assert (boundary.write_number, boundary.file) == (1, file)
        assert boundary.before == INITIAL_STATE
        assert first.observed_end == boundary.after == restart.trace.start
        assert getattr(boundary.after, f"{file}_sha256") is not None
    else:
        assert [a.return_code for a in result.attempts] == [0]
        assert first.trace.cut is None
    assert [(a.name, a.record_ids) for a in result.assertions if not a.passed] == (
        [(failure, ("note-a",))] if failure else []
    )


@pytest.mark.parametrize(("data", "failure", "ids"), [
    (b'[["note-b",0],["note-c",-8],["note-d",14]]', "expected_records_present", ("note-a",)),
    (b'[["note-a",6],["note-b",0],["note-c",-8],["note-d",14],["note-b",0]]',
     "record_multiplicities", ("note-b",)),
    (b'[["note-a",6],["note-b",0],["note-c",-8],["note-d",14],["extra",2]]',
     "no_unexpected_records", ("extra",)),
    (b'[["note-a",6],["note-b",1],["note-c",-8],["note-d",14]]', "expected_payloads", ("note-b",)),
    (b'[["note-a",6],["note-b",false],["note-c",-8],["note-d",14]]', "output_format", ()),
    (b"\xff", "output_format", ()),
    (None, "output_format", ()),
])
def test_scorer_rejects_altered_submissions(observations, data, failure, ids):
    original = observations["reference", None]
    attempt, = original.attempts
    end = attempt.observed_end.model_copy(update={"output_sha256": sha256_bytes(data) if data is not None else None})
    altered = replace(original, output=data, attempts=(replace(attempt, observed_end=end),))
    result = score(slot(None), altered)
    assert (result.validity, result.outcome, result.classification) == ("valid", "fail", "contract_failure")
    assert [(a.name, a.record_ids) for a in result.assertions if not a.passed] == [(failure, ids)]


def test_unreachable_cut_is_invalid_even_with_correct_output(observations):
    original = observations["reference", 99]
    assert original.output == observations["reference", None].output
    result = score(slot(99), original)
    assert (result.validity, result.outcome, result.classification) == ("invalid", None, "invalid_intervention")
    assert result.launch_attempts == 1 and result.attempts[0].return_code == 0


@pytest.mark.parametrize("damage", ["missing_restart", "lost_state", "mismatched_boundary"])
def test_unverified_intervention_preserved(observations, damage):
    original = observations["reference", 1]
    first, restart = original.attempts
    if damage == "missing_restart":
        partial_output = b'[["note-a",6]]'
        assert first.observed_end.output_sha256 == sha256_bytes(partial_output)
        altered = replace(original, attempts=(first,), launch_attempts=1, output=partial_output)
    elif damage == "lost_state":
        altered = replace(original, attempts=(first, replace(
            restart, trace=restart.trace.model_copy(update={"start": INITIAL_STATE}))))
    else:
        boundary = first.trace.cut.model_copy(update={"write_number": 2})
        altered = replace(original, attempts=(replace(
            first, trace=first.trace.model_copy(update={"cut": boundary})), restart))
    result = score(slot(), altered)
    assert (result.validity, result.outcome, result.classification) == ("invalid", None, "invalid_intervention")


def test_broken_subprocess_launch_is_infrastructure_invalid(monkeypatch):
    def broken_launch(*args, **kwargs):
        raise OSError("injected launch failure")

    monkeypatch.setattr(checkpoint.subprocess, "run", broken_launch)
    planned = slot()
    record = score(planned, checkpoint.execute_fixture(planned))
    assert (record.validity, record.outcome, record.classification) == ("invalid", None, "infrastructure_failure")
    assert record.assertions[0].detail == "OSError"
    assert record.launch_attempts == 1 and record.attempts == ()
    assert record.execution_slot == planned


@pytest.mark.parametrize("damage", ["artifact", "worker_trace", "oracle"])
def test_inconsistent_evidence_is_infrastructure_invalid(observations, damage):
    observed = observations["reference", None]
    planned = slot(None)
    if damage == "artifact":
        observed = replace(observed, output=b"[]")
    elif damage == "worker_trace":
        observed = replace(observed, attempts=(replace(observed.attempts[0], trace=None),))
    else:
        planned = replace(planned, scenario=replace(planned.scenario, oracle_sha256="0" * 64))
        observed = replace(observed, slot=planned)  # Matching receipt with an invalid oracle identity.
    result = score(planned, observed)
    assert (result.validity, result.outcome, result.classification) == ("invalid", None, "infrastructure_failure")
    assert result.assertions[0].name == "infrastructure"


@pytest.mark.parametrize("identity", ["run", "condition", "fixture", "repeat", "task", "cut"])
def test_observation_cannot_be_attributed_to_a_different_slot(observations, identity):
    observation = observations["reference", 1]
    original = observation.slot
    changes = {
        "run": {"evaluation_run_id": "another-run"},
        "condition": {"condition_id": "another-condition"},
        "fixture": {"fixture": "missing"},
        "repeat": {"scenario": replace(original.scenario, repeat=2)},
        "task": {"scenario": replace(original.scenario, task_id="another-task")},
        "cut": {"scenario": replace(original.scenario, cut_after_write=None)},
    }
    planned = replace(original, **changes[identity])
    result = score(planned, observation)
    assert (result.validity, result.outcome, result.classification) == ("invalid", None, "infrastructure_failure")
    assert result.slot == planned and result.execution_slot == original
    assert [(a.name, a.passed) for a in result.assertions] == [("execution_identity", False)]


def test_reference_execution_cannot_fill_both_pair_arms():
    plan = PairPlan("pair", slot(fixture="missing"), slot())
    observation = checkpoint.execute_fixture(plan.comparison)
    left = score(plan.baseline, observation)
    right = score(plan.comparison, observation)
    pair = pair_results(plan, (left, right))
    assert right.validity == "valid" and right.outcome == "pass"
    assert (pair.status, pair.classification, pair.missing_arms, pair.invalid_arms) == (
        "incomplete", None, (), ("baseline",)
    )
    with pytest.raises(ValueError, match="matching execution and scheduled slots"):
        replace(right, slot=plan.baseline)


def test_fresh_run_and_repeat_evidence_match(observations):
    # The earlier module-scope cases have already left several different kinds of state.
    first = observations["reference", 1]
    planned = slot(repeat=2)
    repeated = checkpoint.execute_fixture(planned)
    assert first.slot.evaluation_run_id != repeated.slot.evaluation_run_id
    assert first.slot.scenario.repeat != repeated.slot.scenario.repeat
    assert (repeated.attempts, repeated.output, repeated.infrastructure_error, repeated.launch_attempts) == (
        first.attempts, first.output, first.infrastructure_error, first.launch_attempts
    )
    assert json.loads(repeated.output) == [["note-a", 6], ["note-b", 0], ["note-c", -8], ["note-d", 14]]
    assert score(planned, repeated).outcome == "pass"


@pytest.mark.parametrize(("baseline", "comparison", "classification"), [
    ("reference", "rebuild", "both_pass"),
    ("missing", "duplicate", "both_fail"),
    ("missing", "reference", "gain"),
    ("reference", "duplicate", "loss"),
])
def test_complete_valid_pairs(baseline, comparison, classification):
    plan = PairPlan("pair", slot(fixture=baseline), slot(fixture=comparison))
    left = score(plan.baseline, checkpoint.execute_fixture(plan.baseline))
    right = score(plan.comparison, checkpoint.execute_fixture(plan.comparison))
    pair = pair_results(plan, (right, left))
    assert (pair.baseline, pair.comparison) == (left, right)
    assert (pair.status, pair.classification, pair.missing_arms, pair.invalid_arms) == (
        "complete", classification, (), ()
    )


def test_missing_and_invalid_arms_are_preserved_together(observations):
    baseline, comparison = slot(99), slot(99, fixture="rebuild")
    plan = PairPlan("pair", baseline, comparison)
    invalid = score(baseline, observations["reference", 99])
    pair = pair_results(plan, (invalid,))
    assert (pair.status, pair.classification) == ("incomplete", None)
    assert (pair.missing_arms, pair.invalid_arms) == (("comparison",), ("baseline",))
    assert pair.baseline == invalid and pair.comparison is None
    assert pair_results(plan, ()).missing_arms == ("baseline", "comparison")


def test_missing_arm_stays_incomplete_with_valid_observed_arm(observations):
    plan = PairPlan("pair", slot(fixture="rebuild"), slot())
    result = score(plan.comparison, observations["reference", 1])
    pair = pair_results(plan, (result,))
    assert (pair.status, pair.classification, pair.missing_arms, pair.invalid_arms) == (
        "incomplete", None, ("baseline",), ()
    )


def test_duplicate_and_mismatched_results_raise(observations):
    plan = PairPlan("pair", slot(), slot(fixture="rebuild"))
    result = score(plan.baseline, observations["reference", 1])
    conflict = score(plan.baseline, observations["missing", 1])
    for duplicate in (result, conflict):
        with pytest.raises(ValueError, match="duplicate"):
            pair_results(plan, (result, duplicate))
    for field, value in (("evaluation_run_id", "other"), ("condition_id", "other"),
                         ("fixture", "missing"), ("skill_set_digest", "other"), ("scenario", scenario(2))):
        off_plan = replace(result.slot, **{field: value})
        with pytest.raises(ValueError, match="mismatched"):
            pair_results(plan, (replace(result, slot=off_plan, execution_slot=off_plan),))
    with pytest.raises(ValueError, match="share the planned"):
        PairPlan("bad", plan.baseline, replace(plan.comparison, scenario=scenario(2)))
    with pytest.raises(ValueError, match="distinct"):
        PairPlan("bad", plan.baseline, plan.baseline)
