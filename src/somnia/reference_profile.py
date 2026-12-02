"""The A2.1 runner profile: the loaded configuration a reference runner verifies requests against, and the trusted
development scheduler helpers that publish public documents and build requests.

A2.1 has NO sandbox and NO tools: the profile declares container limits as "not exercised" (no tool can run code),
and admission refuses any request whose tool profile could execute in a sandbox. The model is the explicitly
labelled mock provider. Nothing here is a reference agent; the A2.2 agent loop replaces the lifecycle driver.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg

from .artifacts import ArtifactStore
from .contracts import GatewayConfig
from .errors import IntegrityFailure
from .hashing import canonical_json, hash_obj, sha256_bytes, sha256_text
from .mock import MockProvider, load_mock_script
from .public_tasks import CHECKPOINT_V2, CHECKPOINT_V2_INPUT, CHECKPOINT_V2_SHA256
from .reference_contracts import (ArtifactRef, ContainerLimits, DocumentRef, KnowledgeContext, ModelBinding,
                                  PromptTemplate, ReferenceRunRequest, RunLimits, RunnerConfig, SubmissionFile,
                                  SubmissionSpec, SupervisorCapabilities, ToolProfile, WorkspaceFile)
from .wire import document_digest, model_bytes, model_digest

TEMPLATE_ID = "reference-turn.v1"
MOCK_SCRIPT = "reference_turns_v1"
TEMPLATE_TEXT = (
    "[somnia reference-turn.v1 | SYNTHETIC A2.1 lifecycle demonstration; not a solve attempt]\n"
    "Task {task_id} (public commitment {task_sha256})\n"
    "Objective: {objective}\n"
    "Behavioral contract: {contract}\n"
    "Submission: {submission}\n"
    "Tools: {tools}\n"
    "Persistent knowledge: {knowledge}\n"
    "Turn {turn} of {max_turns}.\n"
    'Reply with one JSON object: {{"action": "continue"}}.'
)
HARNESS_LIMITS = ("max_input_tokens_per_call", "max_knowledge_tokens", "max_output_tokens_per_call",
                  "max_tool_requests", "max_total_output_tokens", "max_turns", "run_watchdog_ms")
SANDBOX_LIMITS = ("container.cpu_millicores", "container.file_size_bytes", "container.memory_bytes",
                  "container.open_files", "container.pids", "container.tmp_bytes", "container.workspace_bytes",
                  "sandbox_wall_ms_total")


@dataclass(frozen=True)
class LoadedRunner:
    """What the runner actually runs. Admission compares every request commitment against these objects, and the
    reference worker re-verifies them against the admitted request before it claims a run (A2.1-R01).

    The mock script is held only as an immutable canonical byte snapshot taken at construction (a loaded script
    dict is accepted and snapshotted immediately). ``script`` returns a fresh parsed copy each time, so mutating a
    copy can never change what a provider built from the snapshot returns. The snapshot must match the model
    binding's script digest, and the model binding must name the gateway's provider and model."""
    runner_config: RunnerConfig
    tool_profile: ToolProfile
    capabilities: SupervisorCapabilities
    gateway: GatewayConfig
    model: ModelBinding
    script_snapshot: bytes

    def __post_init__(self) -> None:
        snap = self.script_snapshot
        if isinstance(snap, dict):
            snap = canonical_json(snap).encode("utf-8")
            object.__setattr__(self, "script_snapshot", snap)
        if not isinstance(snap, bytes):
            raise TypeError("the runner's mock script snapshot must be bytes (or a loaded script to snapshot)")
        if canonical_json(json.loads(snap)).encode("utf-8") != snap:
            raise IntegrityFailure("the runner's mock script snapshot is not canonical JSON")
        if sha256_bytes(snap) != self.model.script_sha256:
            raise IntegrityFailure("the runner's mock script snapshot does not match its model binding's script digest")
        if (self.model.provider_id, self.model.model_id) != (self.gateway.provider, self.gateway.model):
            raise IntegrityFailure("the runner's model binding does not name its gateway's provider and model")

    @property
    def script(self) -> dict[str, Any]:
        """A fresh, independent parsed copy of the immutable script snapshot."""
        return json.loads(self.script_snapshot)

    @property
    def script_sha256(self) -> str:
        return sha256_bytes(self.script_snapshot)

    def provider(self) -> FrozenScriptMockProvider:
        """The production A2.1 adapter for this runner: answers only from the immutable script snapshot."""
        return FrozenScriptMockProvider(self.script_snapshot, self.model.script_sha256)

    @property
    def runner_config_sha256(self) -> str:
        return model_digest(self.runner_config)

    @property
    def tool_profile_sha256(self) -> str:
        return model_digest(self.tool_profile)

    @property
    def capabilities_sha256(self) -> str:
        return model_digest(self.capabilities)

    @property
    def gateway_config_sha256(self) -> str:
        # canonical legacy GatewayConfig with every field present, including effective defaults
        return document_digest(self.gateway.model_dump(mode="json"))


class FrozenScriptMockProvider(MockProvider):
    """The explicitly labelled A2.1 mock adapter, built from an immutable, independently rehashed script snapshot.

    Responses are computed from a fresh parse of the snapshot bytes on every call, and ``script_sha256`` is
    recomputed from those bytes, so the executing script can be compared with the bound digest at any time. Tests
    may subclass it as a labelled FAULT-INJECTION adapter by setting ``fault_injection`` to a short label: the worker
    binds that label into the run's execution binding and the manifest carries the ``fault_injection`` label, so an
    injected fault never yields frozen-execution evidence that looks like an unperturbed run."""

    fault_injection: str | None = None

    def __init__(self, script_snapshot: bytes, expected_sha256: str):
        if not isinstance(script_snapshot, bytes) or sha256_bytes(script_snapshot) != expected_sha256:
            raise IntegrityFailure("mock script snapshot does not match its committed digest")
        self._snapshot = script_snapshot
        self.fail_mode = None
        self.calls: list[str] = []

    @property
    def script(self) -> dict[str, Any]:  # MockProvider.complete reads this on every call
        return json.loads(self._snapshot)

    @property
    def script_sha256(self) -> str:
        return sha256_bytes(self._snapshot)

    @property
    def script_snapshot(self) -> bytes:
        return self._snapshot


def a21_runner() -> LoadedRunner:
    script = load_mock_script(MOCK_SCRIPT)
    tools = ToolProfile(schema_version=1, profile_id="a2.1-no-tools", tools=())
    runner_config = RunnerConfig(
        schema_version=1, harness_id="a2.1-lifecycle-driver", renderer_id="somnia-reference-render-v1",
        parser_id="somnia-json-action-v1",
        prompt_templates=(PromptTemplate(template_id=TEMPLATE_ID, sha256=sha256_text(TEMPLATE_TEXT)),),
        tool_profile_sha256=model_digest(tools), context_policy="terminate_at_limit", in_run_resend="forbidden",
        max_unparseable_actions=0, max_rejected_tool_requests=0)
    capabilities = SupervisorCapabilities(
        schema_version=1, supervisor_id="a2.1-lifecycle-no-sandbox", sandbox="absent", image_id=None,
        enforced=HARNESS_LIMITS, not_exercised=SANDBOX_LIMITS,
        unobservable=("cpu_usage_ms", "pid_limit_hits", "workspace_collected_file_bytes",
                      "workspace_peak_allocated_bytes"))
    gateway = GatewayConfig(provider="mock", model="mock-reference-fixture", unit="MOCK_MICRO", max_input_tokens=2000,
                            max_output_tokens=200, input_micro_per_token=1, output_micro_per_token=4)
    model = ModelBinding(provider_id="mock", model_id=gateway.model, revision="mock", script_sha256=hash_obj(script))
    return LoadedRunner(runner_config, tools, capabilities, gateway, model, script)


def a21_limits(**overrides: Any) -> RunLimits:
    container = ContainerLimits(memory_bytes=268_435_456, cpu_millicores=1000, pids=64, workspace_bytes=1_048_576,
                                tmp_bytes=1_048_576, file_size_bytes=262_144, open_files=64)
    values: dict[str, Any] = dict(max_turns=2, max_tool_requests=0, max_input_tokens_per_call=2000,
                                  max_output_tokens_per_call=200, max_total_output_tokens=1000, max_knowledge_tokens=0,
                                  sandbox_wall_ms_total=1, run_watchdog_ms=120_000, container=container)
    values.update(overrides)
    return RunLimits(**values)


# ---------------------------------------------------------------- trusted development scheduler helpers
def _ref(sha: str, data: bytes, media_type: str) -> ArtifactRef:
    return ArtifactRef(store="learner_cas", sha256=sha, byte_length=len(data), media_type=media_type)


def _doc(conn: psycopg.Connection, artifacts: ArtifactStore, data: bytes) -> DocumentRef:
    sha = artifacts.put(conn, data, media_type="application/json", origin="derived", sensitivity="public")
    return DocumentRef(artifact=_ref(sha, data, "application/json"), canonical_sha256=sha)


def publish_public_documents(conn: psycopg.Connection, artifacts: ArtifactStore, runner: LoadedRunner) -> dict:
    """Store the public task, its input and the runner's registered profiles as exact canonical CAS bytes."""
    task_bytes = model_bytes(CHECKPOINT_V2)
    input_sha = artifacts.put(conn, CHECKPOINT_V2_INPUT, media_type="application/json", origin="synthetic",
                              sensitivity="public")
    return {"task": _doc(conn, artifacts, task_bytes),
            "input": _ref(input_sha, CHECKPOINT_V2_INPUT, "application/json"),
            "tool_profile": _doc(conn, artifacts, model_bytes(runner.tool_profile)),
            "runner_config": _doc(conn, artifacts, model_bytes(runner.runner_config))}


def build_request(docs: dict, runner: LoadedRunner, *, run_id: UUID, limits: RunLimits | None = None,
                  **overrides: Any) -> ReferenceRunRequest:
    """A development/mock solve request for the pinned public checkpoint task v2."""
    values: dict[str, Any] = dict(
        schema_version=1, run_id=str(run_id), partition="development", observation_kind="mock_model_development",
        task=docs["task"], public_task_id=CHECKPOINT_V2.task_id, public_task_sha256=CHECKPOINT_V2_SHA256,
        public_inputs=(WorkspaceFile(path="input.json", artifact=docs["input"], access="readonly"),),
        workspace=(),
        submission=SubmissionSpec(files=(SubmissionFile(path=CHECKPOINT_V2.submission_path,
                                                        media_type="text/x-python; charset=utf-8", encoding="utf-8",
                                                        max_bytes=65_536, required=True),),
                                  total_max_bytes=65_536),
        tool_profile=docs["tool_profile"], runner_config=docs["runner_config"],
        gateway_config_sha256=runner.gateway_config_sha256, model=runner.model, limits=limits or a21_limits(),
        image_id=runner.capabilities.image_id, capabilities_sha256=runner.capabilities_sha256,
        knowledge=KnowledgeContext(mode="none", skill_set_id=None, export=None, export_digest=None, selection=(),
                                   renderer_sha256=None, rendered=None, rendered_tokens=0),
        requested_seed=None)
    values.update(overrides)
    return ReferenceRunRequest(**values)
