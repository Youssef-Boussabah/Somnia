# Reference runner and independent scoring proposal

> **Superseded where it differs (1 December 2026):** the adopted specification is [reference-execution-spec-v1.md](reference-execution-spec-v1.md) (DECISIONS D063). This B1 draft is kept unchanged below as the historical record; B1's fixtures, task v1 and development records remain valid.

Draft from Assignment B1 for joint review with Claude Code and the research
coordinator. The draft types below describe proposed messages. The development
implementation lives under `somnia.dev_eval` and is limited to the trusted
fixture path. Production adoption requires review and versioning.

## Public request and supervisor result

Types below use `ID = str` (opaque, nonempty), `SHA256 = str` (exactly 64
lowercase hex digits), and `UInt = int` (nonnegative, excluding booleans). Every
top-level message requires an explicit schema version and rejects unknown fields.
An artifact reference always identifies immutable exact bytes.

```python
class ArtifactRef:
    artifact_id: ID
    sha256: SHA256
    byte_length: UInt
    media_type: str

class PublicInitialArtifact:
    artifact: ArtifactRef
    workspace_name: str  # relative, preapproved task path

class FrozenExecution:
    provider_id: ID
    model_revision: ID
    configuration_sha256: SHA256
    harness_sha256: SHA256
    sandbox_image_sha256: SHA256

class Limits:
    wall_ms: UInt
    cpu_ms: UInt
    memory_bytes: UInt
    max_pids: UInt
    workspace_bytes: UInt
    output_bytes: UInt
    max_tool_calls: UInt
    max_inference_calls: UInt
    context_tokens: UInt
    max_generated_tokens: UInt
    max_knowledge_tokens: UInt

class AuthorizedKnowledge:
    skill_set_id: ID
    verified_export_sha256: SHA256
    selected_context: ArtifactRef

class PublicRunRequest:
    schema_version: Literal[1]
    run_id: ID
    task_id: ID
    objective: str
    behavioral_contract: str
    initial_artifacts: tuple[PublicInitialArtifact, ...]
    allowed_tool_ids: tuple[ID, ...]
    allowed_operations: tuple[ID, ...]
    limits: Limits
    frozen: FrozenExecution
    knowledge: AuthorizedKnowledge | None
    seed: UInt | None

class UsageReceipt:
    receipt_id: ID
    provider_request_id: ID | None
    input_tokens: UInt | None
    output_tokens: UInt | None
    cached_input_tokens: UInt | None
    reasoning_tokens: UInt | None
    unit: Literal["CAD_MICRO", "MOCK_MICRO"]
    confirmed_cost_micro: UInt | None
    outstanding_hold_micro: UInt

class ReferenceRunResult:
    schema_version: Literal[1]
    run_id: ID
    task_id: ID
    request_sha256: SHA256
    status: Literal["completed", "task_failed", "infrastructure_failed"]
    termination_reason: Literal[
        "normal_exit", "agent_error", "agent_timeout", "quota_exceeded",
        "forbidden_operation", "malformed_submission", "supervisor_error"
    ]
    submission: ArtifactRef | None
    permitted_trace_refs: tuple[ArtifactRef, ...]
    tool_calls: UInt
    inference_calls: UInt
    elapsed_ms: UInt
    usage_receipts: tuple[UsageReceipt, ...]
    run_manifest: ArtifactRef
    frozen: FrozenExecution
    effective_seed: UInt | None
```

The request preimages and expected hashes come from a trusted scheduler. Copy
and verify initial artifacts before execution. At admission, bind the supervisor
execution to the scheduled runner and evaluation identities and the exact request
digest. The evaluator retains that mapping with the condition, task, repeat,
protocol and frozen configuration. The supervisor result carries the admitted
`run_id` and `request_sha256`. The private scorer checks the evidence against
that binding and its scheduled `evaluation_run_id` before grading. Schedule each new execution
under a distinct identity. A single execution cannot satisfy two planned arms.
The runner supervisor enforces
limits and collects and hashes the actual submitted bytes. Reject escapes,
symlinks and oversize artifacts at intake. A completed result requires a
supervisor-observed normal exit and a submission. A task failure requires a
task-attributable reason and may preserve a partial submission. If the agent
does not submit or produce the required artifact, report `task_failed` with
`malformed_submission` and retain a valid task failure where the protocol
requires it. If the supervisor instead claims completion without a submission,
treat that contradiction as infrastructure invalidity. An infrastructure failure
requires a supervisor reason. Missing scheduled results are represented by the
plan reconciliation step, without a synthetic runner result.

B1 checks logical equality between the full scheduled slot and the slot carried
by the trusted observation, including the planned fixture. This prevents
accidental relabeling within the fixture evaluator. Authenticated exchange
across a trust boundary still requires an agreed supervisor-to-evaluator
provenance channel for the admitted identity, manifests and evidence.

The runner and its prompt should receive only task-permitted data. Manifest,
receipt and trace references in the supervisor result are scoped to the consumer's
permissions. The solver gets public objective, behavior, initial artifacts,
allowed operations and selected context. It receives no oracle, private
expected output, protected metadata or private scoring instructions. The supervisor
checks the selected context against a verified SkillSetExport v2 whose digest
was pinned through a separately trusted channel. For sealed work the evaluator
owns retrieval and associated logs under D039. A missing seed expresses lack of
a pinned seed, or unsupported seeding as recorded in provenance.

## Private evaluator request and result

```python
class PrivateScoreRequest:
    schema_version: Literal[1]
    suite_id: ID
    suite_manifest: ArtifactRef
    evaluation_run_id: ID
    runner_run_id: ID
    task_id: ID
    root_cluster_id: ID
    repeat: UInt
    condition_id: ID
    learning_run_id: ID | None
    skill_set_id: ID | None
    skill_set_export_sha256: SHA256 | None
    task_manifest: ArtifactRef
    oracle_manifest: ArtifactRef
    scorer_version: ID
    scorer_code_sha256: SHA256
    runner_result: ReferenceRunResult
    supervisor_evidence: tuple[ArtifactRef, ...]

class PrivateAssertion:
    assertion_id: ID
    passed: bool
    detail: str
    evidence: tuple[ArtifactRef, ...]

class PrivateScoreResult:
    schema_version: Literal[1]
    evaluation_run_id: ID
    score_request_sha256: SHA256
    observation_kind: Literal["trusted_development_fixture", "real_experimental_observation"]
    validity: Literal["valid", "invalid"]
    outcome: Literal["pass", "fail"] | None
    classification: Literal[
        "contract_failure", "task_failure", "infrastructure_failure", "invalid_intervention"
    ] | None
    termination_reason: ID
    assertions: tuple[PrivateAssertion, ...]
    evidence: tuple[ArtifactRef, ...]
    resource_receipts: tuple[UsageReceipt, ...]
```

Resolve manifests and independently pinned expectations inside the evaluator.
Cross-check task/run identity, exact submitted-byte digest, frozen configuration,
repeat (positive), and matched skill-set ID and digest where applicable. Evidence
of the required intervention comes from the trusted supervisor. A correct
artifact plus unverified intervention yields invalidity. Agent-caused timeout,
quota, forbidden actions and malformed submissions remain valid failures where
the predeclared protocol attributes them to the agent, including failure to
submit a required artifact. An execution identity mismatch, trusted intake
mismatch or supervisor failure yields invalidity. Predeclare how these rules interact
when fault attribution is ambiguous. Invalid records retain evidence and costs
and have a null outcome. The result links back to the retained immutable score
request for all identity, version and digest fields. A successful runner status
on its own carries no grading authority.

Use a separate access-controlled private record and permission-specific public
feedback. Approved development examples can expose their full details. A later
promotion receipt must be separately designed and authenticated, with a bounded
decision and reason and a reference to evaluator-owned evidence. Sealed assessment
offers no per-item feedback, task identity or logs to the learner. Receipt and
usage data must follow D044–D049 and the future private accounting design.

## Example messages and validation outcomes

These are representative field selections from the draft. Full B1 **public
development** examples can be inspected with `python -B -m somnia.dev_eval --json`.

| Message | Representative values | Validation and interpretation |
|---|---|---|
| Public request | `schema_version=1`, `run_id="r-018"`, `task_id="t-014"`, `knowledge=null`, `seed=null`, public indexer contract and hashed input | Valid with the declared frozen execution, allowed operations, and limits |
| Public request with extra field | Same request plus `oracle_manifest` | Reject at the solver boundary |
| Runner result | `run_id="r-018"`, `task_id="t-014"`, `status="completed"`, `termination_reason="normal_exit"`, matching verified submission reference | Valid for scoring, binary outcome still unknown |
| Agent did not submit the required artifact | `status="task_failed"`, `termination_reason="malformed_submission"`, `submission=null` | Valid task failure under the predeclared attribution rule |
| Runner result contradicts its artifact evidence | `status="completed"`, `termination_reason="normal_exit"`, `submission=null` | Infrastructure invalidity due to contradictory supervisor evidence |
| Observed execution is bound to another arm | Correct artifact returned under another admitted run or condition | Invalid for the requested arm, without grading its artifact |
| Private result for completed missing row | `validity="valid"`, `outcome="fail"`, `classification="contract_failure"` | Required output assertion failed |
| Private result for unverified cut | `validity="invalid"`, `outcome=null`, `classification="invalid_intervention"` | Retain invalid arm and evidence |
| Private result with invalidity and pass | `validity="invalid"`, `outcome="pass"` | Reject inconsistent result |

## Compatibility and joint review

The existing bundle retains SkillSetExport v2, GateRequest v2 and GateVerdict v1.
Use D035's independently trusted canonical export digest for the skill set.
Do not substitute an artifact-byte SHA-256 for the canonical export digest.
Any later promotion remains bound to the exact validated baseline under D032;
D037 bars mock results from being marked independent. The paired development
result carries explicit missing and invalid states outside the existing
`PairedScore` and gate verdict models.

Before A2 implementation, agree the exact message types and artifact resolver,
how to attest immutable request/manifest digests and frozen model identity, which
limits are supported and how the supervisor records resource observations,
intervention and retry attribution, and trace audience and redaction rules.
After review, A2 implements the fixed runner, narrow adapter with trusted fixture
and mock-provider tests first, ordered event capture, artifact intake, isolated
sandbox supervision and denied-access/limit tests, and reproducible run manifests.
Evaluator isolation, private receipts and gate integration remain separately
scoped. Real generated-code or paid execution requires the project gates and
explicit authorization.
