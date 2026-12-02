"""Shared reference-execution contracts, A2.1 subset (schema family version 1).

Adopted from the consolidated contract resolution of 1 December 2026
(contracts/reference-execution-spec-v1.md). Only the shared boundary types A2.1 needs are defined here.
Deferred, and deliberately NOT defined or exported in A2.1:
  * AssessmentExecutionRequest / AssessmentEvidence / LaunchEvidence (A2.2, trusted assessment supervisor);
  * EvaluationPlanEntry / EvaluationAttempt / PrivateScoreRequest / PrivateScoreResult (evaluator-owned; Codex).

Wire rules: every field is required (nullable fields carry an explicit null), unknown fields are rejected,
integers are strict (booleans are not integers), floats do not exist, unordered arrays must arrive sorted and
duplicate-free, and UUID / timestamp / digest strings are checked lexically. Decode wire bytes only through
``somnia.wire.parse_model`` (which also rejects duplicate keys); hash only ``somnia.wire.model_bytes``.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .wire import MAX_SAFE_INT


class _Doc(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


# ---------------------------------------------------------------- scalars
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Uuid = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")]
ImageId = Annotated[str, StringConstraints(pattern=r"^sha256:[0-9a-f]{64}$")]
GitCommit = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9._-]{0,95}$")]
UInt = Annotated[int, Field(strict=True, ge=0, le=MAX_SAFE_INT)]
PosInt = Annotated[int, Field(strict=True, ge=1, le=MAX_SAFE_INT)]
# Integer constants are strict ints: a JSON boolean is never accepted where an integer is required (a pydantic
# integer-literal type would accept ``true`` as 1).
V1 = Annotated[int, Field(strict=True, ge=1, le=1)]
V2 = Annotated[int, Field(strict=True, ge=2, le=2)]
ZeroOrOne = Annotated[int, Field(strict=True, ge=0, le=1)]

_TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z$")


def _timestamp(value: str) -> str:
    if not _TS.match(value):
        raise ValueError("timestamp must be YYYY-MM-DDTHH:MM:SS.ffffffZ (UTC)")
    datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ")
    return value


Timestamp = Annotated[str, AfterValidator(_timestamp)]


def _text(limit: int):
    def check(value: str) -> str:
        if "\x00" in value:
            raise ValueError("text may not contain U+0000")
        if len(value.encode("utf-8", "strict")) > limit:
            raise ValueError(f"text exceeds {limit} UTF-8 bytes")
        return value
    return AfterValidator(check)


Text128 = Annotated[str, _text(128)]
Text512 = Annotated[str, _text(512)]
Text8K = Annotated[str, _text(8192)]

_COMPONENT = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def workspace_path_problem(value: str) -> str | None:
    """Return why ``value`` is not a safe workspace path on both Windows and Linux, or None."""
    if not value or value.startswith("/") or "\\" in value or ":" in value:
        return "absolute_or_separator"
    parts = value.split("/")
    if len(parts) > 4:
        return "too_deep"
    for part in parts:
        if part in (".", "..") or not _COMPONENT.match(part):
            return "invalid_component"
        if part.endswith("."):
            return "trailing_dot"
        if part.split(".", 1)[0].lower() in _RESERVED:
            return "reserved_device_name"
    return None


def _workspace_path(value: str) -> str:
    problem = workspace_path_problem(value)
    if problem:
        raise ValueError(f"invalid workspace path ({problem})")
    return value


WorkspacePath = Annotated[str, AfterValidator(_workspace_path)]


def _sorted_unique(items, key, what: str) -> None:
    keys = [key(i) for i in items]
    if keys != sorted(keys):
        raise ValueError(f"{what} must be sorted")
    if len(set(keys)) != len(keys):
        raise ValueError(f"{what} must not contain duplicates")


def _paths_disjoint(paths: list[str], what: str) -> None:
    """Case-insensitively unique, and no path is a directory prefix of another."""
    lowered = [p.lower() for p in paths]
    if len(set(lowered)) != len(lowered):
        raise ValueError(f"{what}: case-insensitive duplicate paths")
    for a in lowered:
        for b in lowered:
            if a != b and b.startswith(a + "/"):
                raise ValueError(f"{what}: file/directory prefix collision")


# ---------------------------------------------------------------- artifacts and documents
Store = Literal["learner_cas", "evaluator_dev_cas"]
MediaType = Literal["application/json", "text/plain; charset=utf-8", "text/x-python; charset=utf-8",
                    "application/octet-stream"]


class ArtifactRef(_Doc):
    """Content identity is (store, exact-byte SHA-256). No separate artifact id exists."""
    store: Store
    sha256: Sha256
    byte_length: UInt
    media_type: MediaType


class DocumentRef(_Doc):
    """A typed document stored as its exact canonical bytes: the byte digest IS the canonical document digest."""
    artifact: ArtifactRef
    canonical_sha256: Sha256

    @model_validator(mode="after")
    def _canonical_bytes(self) -> DocumentRef:
        if self.artifact.sha256 != self.canonical_sha256:
            raise ValueError("a document ref stores exact canonical bytes: artifact sha256 must equal canonical_sha256")
        if self.artifact.media_type != "application/json":
            raise ValueError("a document ref must be application/json")
        return self


class WorkspaceFile(_Doc):
    path: WorkspacePath
    artifact: ArtifactRef
    access: Literal["readonly", "writable"]


class CollectedFile(_Doc):
    path: WorkspacePath
    artifact: ArtifactRef


def _learner_only(refs: list[ArtifactRef], what: str) -> None:
    if any(r.store != "learner_cas" for r in refs):
        raise ValueError(f"{what}: learner-side records may only reference learner_cas artifacts")


# ---------------------------------------------------------------- public task v2 and intervention plan
class PublicTaskManifest(_Doc):
    """Normative public manifest of a development task (consolidated proposal section 9)."""
    schema_version: V2
    task_id: Slug
    root_cluster_id: Slug
    partition: Literal["development"]
    objective: Text8K
    input_sha256: Sha256
    behavioral_contract: Text8K
    submission_path: WorkspacePath
    entrypoint: tuple[Text512, ...] = Field(min_length=1, max_length=16)
    cwd: Literal["/workspace"]
    initial_workspace: Literal["empty"]
    output_path: WorkspacePath
    persistent_scratch: Literal["state/"]
    interruption_rule: Slug


class InterventionPlan(_Doc):
    """Shared shape of the assessment intervention plan (the assessment request itself is deferred to A2.2)."""
    schema_version: V1
    kind: Literal["none", "cut_first_completed_change"]
    mechanism_id: Literal["none", "trusted-fixture-barrier-v1"]
    restarts: ZeroOrOne

    @model_validator(mode="after")
    def _paired(self) -> InterventionPlan:
        cut = (self.kind, self.mechanism_id, self.restarts) == ("cut_first_completed_change",
                                                                 "trusted-fixture-barrier-v1", 1)
        none = (self.kind, self.mechanism_id, self.restarts) == ("none", "none", 0)
        if not (cut or none):
            raise ValueError("kind, mechanism_id and restarts must be paired exactly")
        return self


# ---------------------------------------------------------------- registered profiles
class ToolSpec(_Doc):
    tool_id: Slug
    version: PosInt
    arguments_schema_sha256: Sha256
    execution: Literal["harness", "sandbox"]
    timeout_ms: PosInt
    capture_bytes: PosInt


class ToolProfile(_Doc):
    schema_version: V1
    profile_id: Slug
    tools: tuple[ToolSpec, ...]

    @model_validator(mode="after")
    def _sorted(self) -> ToolProfile:
        _sorted_unique(self.tools, lambda t: t.tool_id, "tools")
        return self


class PromptTemplate(_Doc):
    template_id: Slug
    sha256: Sha256


class RunnerConfig(_Doc):
    schema_version: V1
    harness_id: Slug
    renderer_id: Slug
    parser_id: Slug
    prompt_templates: tuple[PromptTemplate, ...] = Field(min_length=1)
    tool_profile_sha256: Sha256
    context_policy: Literal["terminate_at_limit"]
    in_run_resend: Literal["forbidden"]
    max_unparseable_actions: UInt
    max_rejected_tool_requests: UInt

    @model_validator(mode="after")
    def _sorted(self) -> RunnerConfig:
        _sorted_unique(self.prompt_templates, lambda t: t.template_id, "prompt_templates")
        return self


LimitName = Literal["max_turns", "max_tool_requests", "max_input_tokens_per_call", "max_output_tokens_per_call",
                    "max_total_output_tokens", "max_knowledge_tokens", "sandbox_wall_ms_total", "run_watchdog_ms",
                    "container.memory_bytes", "container.cpu_millicores", "container.pids",
                    "container.workspace_bytes", "container.tmp_bytes", "container.file_size_bytes",
                    "container.open_files"]
ObservationName = Literal["workspace_collected_file_bytes", "workspace_peak_allocated_bytes", "cpu_usage_ms",
                          "pid_limit_hits"]


class SupervisorCapabilities(_Doc):
    """What the executing supervisor can enforce and observe. Unlisted limits are unsupported (admission refuses)."""
    schema_version: V1
    supervisor_id: Slug
    sandbox: Literal["absent", "docker"]
    image_id: ImageId | None
    enforced: tuple[LimitName, ...]
    not_exercised: tuple[LimitName, ...]   # only valid when no tool can execute in a sandbox
    unobservable: tuple[ObservationName, ...]

    @model_validator(mode="after")
    def _consistent(self) -> SupervisorCapabilities:
        for name, items in (("enforced", self.enforced), ("not_exercised", self.not_exercised),
                            ("unobservable", self.unobservable)):
            _sorted_unique(items, lambda x: x, name)
        if set(self.enforced) & set(self.not_exercised):
            raise ValueError("a limit cannot be both enforced and not exercised")
        if (self.sandbox == "absent") != (self.image_id is None):
            raise ValueError("image_id is present exactly when a sandbox exists")
        return self


# ---------------------------------------------------------------- request
class SubmissionFile(_Doc):
    path: WorkspacePath
    media_type: MediaType
    encoding: Literal["utf-8", "binary"]
    max_bytes: PosInt
    required: bool


class SubmissionSpec(_Doc):
    files: tuple[SubmissionFile, ...] = Field(min_length=1, max_length=8)
    total_max_bytes: PosInt

    @model_validator(mode="after")
    def _consistent(self) -> SubmissionSpec:
        _sorted_unique(self.files, lambda f: f.path, "submission files")
        _paths_disjoint([f.path for f in self.files], "submission files")
        if any(f.max_bytes > self.total_max_bytes for f in self.files):
            raise ValueError("a per-file limit cannot exceed total_max_bytes")
        return self


class ContainerLimits(_Doc):
    memory_bytes: PosInt
    cpu_millicores: PosInt
    pids: PosInt
    workspace_bytes: PosInt
    tmp_bytes: PosInt
    file_size_bytes: PosInt
    open_files: PosInt


class RunLimits(_Doc):
    max_turns: PosInt
    max_tool_requests: UInt          # 0 = no tools
    max_input_tokens_per_call: PosInt
    max_output_tokens_per_call: PosInt
    max_total_output_tokens: PosInt
    max_knowledge_tokens: UInt       # 0 = no knowledge budget
    sandbox_wall_ms_total: PosInt
    run_watchdog_ms: PosInt
    container: ContainerLimits

    @model_validator(mode="after")
    def _consistent(self) -> RunLimits:
        if self.max_output_tokens_per_call > self.max_total_output_tokens:
            raise ValueError("max_output_tokens_per_call cannot exceed max_total_output_tokens")
        return self


class ModelBinding(_Doc):
    """A2 model shape: mock only. Real aliases/snapshots are deferred to A3; no fake revision may appear here."""
    provider_id: Literal["mock"]
    model_id: Text128
    revision: Literal["mock"]
    script_sha256: Sha256


class SelectedMember(_Doc):
    skill_version_id: Uuid
    content_hash: Sha256


class KnowledgeContext(_Doc):
    mode: Literal["none", "frozen_export"]
    skill_set_id: Uuid | None
    export: ArtifactRef | None            # exact export bytes (byte hash)
    export_digest: Sha256 | None          # D035 canonical whole-document digest, separately pinned; NOT a byte hash
    selection: tuple[SelectedMember, ...]  # render order (meaningful); unique
    renderer_sha256: Sha256 | None
    rendered: ArtifactRef | None
    rendered_tokens: UInt

    @model_validator(mode="after")
    def _discriminated(self) -> KnowledgeContext:
        bound = (self.skill_set_id, self.export, self.export_digest, self.renderer_sha256, self.rendered)
        if self.mode == "none":
            if any(v is not None for v in bound) or self.selection or self.rendered_tokens != 0:
                raise ValueError("knowledge mode none requires null bindings, empty selection and zero tokens")
        else:
            if any(v is None for v in bound):
                raise ValueError("knowledge mode frozen_export requires every binding field")
            ids = [m.skill_version_id for m in self.selection]
            if len(set(ids)) != len(ids):
                raise ValueError("selected members must be unique")
        return self


class ReferenceRunRequest(_Doc):
    """Solve request, issued by the trusted scheduler and admitted once by the runner. Runner-trusted, not
    solver-visible: the solver sees only a deterministic rendering of the public task and permitted context.
    Project and envelope are trusted admission parameters, not request fields."""
    schema_version: V1
    run_id: Uuid
    partition: Literal["development"]
    observation_kind: Literal["mock_model_development"]
    task: DocumentRef
    public_task_id: Slug
    public_task_sha256: Sha256
    public_inputs: tuple[WorkspaceFile, ...]
    workspace: tuple[WorkspaceFile, ...]
    submission: SubmissionSpec
    tool_profile: DocumentRef
    runner_config: DocumentRef
    gateway_config_sha256: Sha256
    model: ModelBinding
    limits: RunLimits
    image_id: ImageId | None
    capabilities_sha256: Sha256
    knowledge: KnowledgeContext
    requested_seed: UInt | None

    @model_validator(mode="after")
    def _consistent(self) -> ReferenceRunRequest:
        if self.task.canonical_sha256 != self.public_task_sha256:
            raise ValueError("task document digest must equal public_task_sha256")
        _sorted_unique(self.public_inputs, lambda f: f.path, "public_inputs")
        _sorted_unique(self.workspace, lambda f: f.path, "workspace")
        _paths_disjoint([f.path for f in self.public_inputs + self.workspace], "public_inputs and workspace")
        if self.workspace:
            raise ValueError("the initial A2 solve workspace is empty")
        if any(f.access != "readonly" for f in self.public_inputs):
            raise ValueError("public inputs are read-only")
        refs = [self.task.artifact, self.tool_profile.artifact, self.runner_config.artifact,
                *(f.artifact for f in self.public_inputs)]
        refs += [r for r in (self.knowledge.export, self.knowledge.rendered) if r is not None]
        _learner_only(refs, "ReferenceRunRequest")
        return self


# ---------------------------------------------------------------- result, accounting, manifest
CompletedReason = Literal["submitted"]
TaskFailedReason = Literal["no_submission", "malformed_submission", "agent_protocol_error", "forbidden_tool_request",
                           "turn_limit", "tool_limit", "context_limit", "output_token_limit", "sandbox_time_limit"]
InfraFailedReason = Literal["provider_not_sent", "provider_error", "sandbox_error", "supervisor_error",
                            "recorder_error", "budget_unavailable", "run_watchdog", "lease_lost",
                            "operator_closed_while_blocked"]
TERMINATIONS: dict[str, tuple[str, ...]] = {
    "completed": CompletedReason.__args__,
    "task_failed": TaskFailedReason.__args__,
    "infrastructure_failed": InfraFailedReason.__args__,
}
TerminalStatus = Literal["completed", "task_failed", "infrastructure_failed"]
Termination = Literal[CompletedReason, TaskFailedReason, InfraFailedReason]
BlockReason = Literal["uncertain_billing", "request_outstanding", "operator_recorded_response", "billing_discrepancy"]
IntakeCode = Literal["missing_required", "symlink", "hardlink", "not_regular_file", "oversize", "total_oversize",
                     "invalid_utf8", "invalid_name", "undeclared_collision"]


class IntakeViolation(_Doc):
    path: Annotated[str, _text(256)]
    code: IntakeCode


class EventPrefix(_Doc):
    """The sealed pre-terminal event prefix 1..length of the run's learner-side session."""
    store: Literal["learner_db"]
    session_id: Uuid
    length: PosInt
    head_event_hash: Sha256


class AccountingSnapshot(_Doc):
    """NON-AUTHORITATIVE view of the ledger at ``as_of``. Never proof of later completeness."""
    as_of: Timestamp
    reservation_ids: tuple[Uuid, ...]
    confirmed_micro: Annotated[int, Field(strict=True, ge=-MAX_SAFE_INT, le=MAX_SAFE_INT)]
    ordinary_hold_micro: UInt
    residual_hold_micro: UInt
    outstanding_request_count: UInt
    open_permit_count: UInt
    operator_only_count: UInt
    open_discrepancy_count: UInt

    @model_validator(mode="after")
    def _sorted(self) -> AccountingSnapshot:
        _sorted_unique(self.reservation_ids, lambda x: x, "reservation_ids")
        return self


class AccountingRef(_Doc):
    """A reference to authoritative ledger rows owned by ``owner_id``; reports query the ledger."""
    schema_version: V1
    ledger: Literal["learner_db"]
    owner_id: Uuid
    envelope_id: Uuid
    unit: Literal["MOCK_MICRO"]
    snapshot: AccountingSnapshot | None


class ReferenceRunResult(_Doc):
    schema_version: V1
    run_id: Uuid
    request_sha256: Sha256
    observation_kind: Literal["mock_model_development"]
    status: TerminalStatus
    termination: Termination
    submitted: tuple[CollectedFile, ...]
    intake_violations: tuple[IntakeViolation, ...]
    event_prefix: EventPrefix
    accounting: AccountingRef
    manifest: DocumentRef

    @model_validator(mode="after")
    def _consistent(self) -> ReferenceRunResult:
        if self.termination not in TERMINATIONS[self.status]:
            raise ValueError(f"termination {self.termination!r} does not belong to status {self.status!r}")
        _sorted_unique(self.submitted, lambda f: f.path, "submitted")
        _sorted_unique(self.intake_violations, lambda v: (v.path, v.code), "intake_violations")
        codes = {v.code for v in self.intake_violations}
        if self.status == "completed" and (not self.submitted or self.intake_violations):
            raise ValueError("completed/submitted requires collected files and no intake violation")
        if self.termination == "no_submission" and (self.submitted or codes != {"missing_required"}):
            raise ValueError("no_submission requires observed missing required files only")
        if self.termination == "malformed_submission" and not (codes - {"missing_required"}):
            raise ValueError("malformed_submission requires an attributed intake violation")
        if self.accounting.owner_id != self.run_id:
            raise ValueError("accounting owner must be the run")
        _learner_only([self.manifest.artifact, *(f.artifact for f in self.submitted)], "ReferenceRunResult")
        return self


class Observation(_Doc):
    """An observed value, or an explicit statement that it was not observed (never a fabricated zero)."""
    status: Literal["observed", "unavailable", "not_applicable"]
    value: UInt | None
    reason: Slug | None

    @model_validator(mode="after")
    def _paired(self) -> Observation:
        if (self.status == "observed") != (self.value is not None) or (self.status == "observed") == (
                self.reason is not None):
            raise ValueError("observed carries a value and no reason; otherwise a reason and no value")
        return self


class CodeProvenance(_Doc):
    status: Literal["observed", "unavailable"]
    reason: Slug | None
    commit: GitCommit | None
    dirty: bool | None
    dirty_tree_sha256: Sha256 | None
    uv_lock_sha256: Sha256 | None
    python_version: Text128
    platform: Text128

    @model_validator(mode="after")
    def _consistent(self) -> CodeProvenance:
        if self.status == "observed":
            if self.reason is not None or self.commit is None or self.dirty is None:
                raise ValueError("observed code provenance needs commit and dirty flag, no reason")
            if self.dirty != (self.dirty_tree_sha256 is not None):
                raise ValueError("dirty_tree_sha256 is present exactly when the tree is dirty")
        elif self.reason is None or any(v is not None for v in (self.commit, self.dirty, self.dirty_tree_sha256)):
            raise ValueError("unavailable code provenance has a reason and no git facts")
        return self


class RuntimeEffective(_Doc):
    sandbox: Literal["absent", "docker"]
    image_id: ImageId | None
    base_image_digest: Annotated[str, _text(160)] | None
    reason: Slug | None


class Measures(_Doc):
    turns: Observation
    tool_requests: Observation
    workspace_collected_file_bytes: Observation
    workspace_peak_allocated_bytes: Observation
    cpu_usage_ms: Observation
    pid_limit_hits: Observation


class RunTiming(_Doc):
    admitted_at: Timestamp
    started_at: Timestamp | None
    ended_at: Timestamp


class SeedOutcome(_Doc):
    requested: UInt | None
    effective: UInt | None
    status: Literal["not_requested", "applied", "unsupported", "mock_deterministic"]


class TaskBinding(_Doc):
    task_id: Slug
    public_task_sha256: Sha256


class KnowledgeBinding(_Doc):
    mode: Literal["none", "frozen_export"]
    skill_set_id: Uuid | None
    export_digest: Sha256 | None


# "fault_injection" (A2.1-R01, D072): additive; marks a run executed through a labelled test fault-injection adapter.
ManifestLabel = Literal["a2.1-lifecycle-demonstration", "development_only", "fault_injection", "mock_model",
                        "no_sandbox"]


class RunManifest(_Doc):
    """Reproducibility manifest. Actual observations are distinguished from deferred/unavailable ones."""
    schema_version: V1
    run_id: Uuid
    request_sha256: Sha256
    observation_kind: Literal["mock_model_development"]
    labels: tuple[ManifestLabel, ...]
    code: CodeProvenance
    task: TaskBinding
    tool_profile: DocumentRef
    runner_config: DocumentRef
    gateway_config_sha256: Sha256
    capabilities_sha256: Sha256
    model: ModelBinding
    knowledge: KnowledgeBinding
    declared_limits: RunLimits
    effective_runtime: RuntimeEffective
    measures: Measures
    timing: RunTiming
    seed: SeedOutcome
    status: TerminalStatus
    termination: Termination
    submission: tuple[CollectedFile, ...]
    event_prefix: EventPrefix
    accounting: AccountingRef

    @model_validator(mode="after")
    def _consistent(self) -> RunManifest:
        _sorted_unique(self.labels, lambda x: x, "labels")
        _sorted_unique(self.submission, lambda f: f.path, "submission")
        if self.termination not in TERMINATIONS[self.status]:
            raise ValueError("termination does not belong to status")
        if self.accounting.owner_id != self.run_id:
            raise ValueError("accounting owner must be the run")
        return self


REFERENCE_EXPORTED_MODELS: dict[str, type[BaseModel]] = {
    "public_task_manifest": PublicTaskManifest,
    "intervention_plan": InterventionPlan,
    "tool_profile": ToolProfile,
    "runner_config": RunnerConfig,
    "supervisor_capabilities": SupervisorCapabilities,
    "reference_run_request": ReferenceRunRequest,
    "accounting_ref": AccountingRef,
    "reference_run_result": ReferenceRunResult,
    "run_manifest": RunManifest,
}
