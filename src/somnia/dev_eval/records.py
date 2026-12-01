"""Versioned development observations and prespecified two-arm comparisons."""

from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict


class Evidence(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class WorkspaceState(Evidence):
    input_sha256: str | None
    output_sha256: str | None
    checkpoint_sha256: str | None


class Boundary(Evidence):
    write_number: int
    file: Literal["output", "checkpoint"]
    before: WorkspaceState
    after: WorkspaceState


class WorkerTrace(Evidence):
    start: WorkspaceState
    cut: Boundary | None


@dataclass(frozen=True)
class Attempt:
    return_code: int
    trace: WorkerTrace | None
    observed_end: WorkspaceState


@dataclass(frozen=True)
class Scenario:
    suite_id: str
    task_id: str
    root_cluster_id: str
    repeat: int
    task_sha256: str
    oracle_sha256: str
    cut_after_write: int | None


Fixture = Literal["reference", "rebuild", "missing", "duplicate"]


@dataclass(frozen=True)
class EvaluationSlot:
    scenario: Scenario
    condition_id: str
    evaluation_run_id: str
    fixture: Fixture
    learning_run_id: str | None = None
    skill_set_id: str | None = None
    skill_set_digest: str | None = None


@dataclass(frozen=True)
class Observation:
    slot: EvaluationSlot
    attempts: tuple[Attempt, ...] = ()
    output: bytes | None = None
    infrastructure_error: str | None = None
    launch_attempts: int = 0


@dataclass(frozen=True)
class Assertion:
    name: str
    passed: bool
    detail: str
    record_ids: tuple[str, ...] = ()


Outcome = Literal["pass", "fail"]
Classification = Literal["contract_failure", "invalid_intervention", "infrastructure_failure"]
Termination = Literal["completed", "unverified_intervention", "infrastructure_failure"]


@dataclass(frozen=True)
class EvaluationRecord:
    slot: EvaluationSlot
    execution_slot: EvaluationSlot
    scorer_version: str
    validity: Literal["valid", "invalid"]
    outcome: Outcome | None
    classification: Classification | None
    termination_reason: Termination
    assertions: tuple[Assertion, ...]
    artifact_sha256: str | None
    attempts: tuple[Attempt, ...]
    output_bytes: int | None
    launch_attempts: int
    # Evidence is embedded in this record. These pointers identify the retained fields.
    evidence_refs: tuple[str, ...]
    schema_version: Literal[2] = field(default=2, init=False)
    origin: Literal["trusted_development_fixture"] = field(
        default="trusted_development_fixture", init=False
    )
    inference_calls: Literal[0] = field(default=0, init=False)
    cost_cad_micro: Literal[0] = field(default=0, init=False)

    def __post_init__(self) -> None:
        if self.validity == "valid":
            if self.execution_slot != self.slot:
                raise ValueError("valid fixture evaluation requires matching execution and scheduled slots")
            if self.outcome not in ("pass", "fail") or self.termination_reason != "completed":
                raise ValueError("valid fixture evaluation requires a completed binary outcome")
            expected_class = "contract_failure" if self.outcome == "fail" else None
            if self.classification != expected_class:
                raise ValueError("classification disagrees with outcome")
        elif (self.outcome is not None or self.classification not in
              ("invalid_intervention", "infrastructure_failure")):
            raise ValueError("invalid evaluation requires an invalidity class and null outcome")


@dataclass(frozen=True)
class PairPlan:
    pair_id: str
    baseline: EvaluationSlot
    comparison: EvaluationSlot
    schema_version: Literal[2] = field(default=2, init=False)

    def __post_init__(self) -> None:
        if self.baseline.scenario != self.comparison.scenario:
            raise ValueError("pair must share the planned task, root, repeat, and protocol")
        if (self.baseline.condition_id == self.comparison.condition_id or
                self.baseline.evaluation_run_id == self.comparison.evaluation_run_id):
            raise ValueError("pair arms require distinct condition and evaluation run IDs")


@dataclass(frozen=True)
class PairedResult:
    plan: PairPlan
    baseline: EvaluationRecord | None
    comparison: EvaluationRecord | None
    status: Literal["complete", "incomplete"]
    classification: Literal["both_pass", "both_fail", "gain", "loss"] | None
    missing_arms: tuple[str, ...]
    invalid_arms: tuple[str, ...]
    schema_version: Literal[2] = field(default=2, init=False)


def pair_results(plan: PairPlan, records: tuple[EvaluationRecord, ...]) -> PairedResult:
    """Reconcile a prespecified pair with its delivery batch, rejecting ambiguous deliveries."""
    expected = {slot.evaluation_run_id: slot for slot in (plan.baseline, plan.comparison)}
    received: dict[str, EvaluationRecord] = {}
    for record in records:
        run_id = record.slot.evaluation_run_id
        if expected.get(run_id) != record.slot:
            raise ValueError(f"unexpected or mismatched evaluation identity: {run_id}")
        if run_id in received:
            raise ValueError(f"duplicate evaluation result: {run_id}")
        received[run_id] = record

    baseline = received.get(plan.baseline.evaluation_run_id)
    comparison = received.get(plan.comparison.evaluation_run_id)
    arms = (("baseline", baseline), ("comparison", comparison))
    missing = tuple(name for name, record in arms if record is None)
    invalid = tuple(name for name, record in arms if record is not None and record.validity == "invalid")
    if baseline is None or comparison is None or invalid:
        return PairedResult(plan, baseline, comparison, "incomplete", None, missing, invalid)

    classifications = {
        ("pass", "pass"): "both_pass",
        ("fail", "fail"): "both_fail",
        ("fail", "pass"): "gain",
        ("pass", "fail"): "loss",
    }
    return PairedResult(
        plan, baseline, comparison, "complete", classifications[baseline.outcome, comparison.outcome], (), ()
    )
