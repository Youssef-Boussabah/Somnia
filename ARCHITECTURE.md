# Somnia — architecture and interface boundaries
v0.2.1 | 30 November 2026 | Proposed changes; source contracts remain at pinned checkpoint

## Design
One local modular Python application, PostgreSQL + pgvector and content-addressed artifacts. Separate processes/credentials for evaluation and execution where needed; no new orchestration framework, second primary learning store or graph database. Use API and dashboard as clients of the same domain layer; keep CLI research path independently usable. Evaluation storage can be a separately permissioned database/schema under PostgreSQL, not a new memory engine.

```mermaid
flowchart TD
  A[Reference agent: fixed model and harness] --> E[Permitted event recorder]
  E --> M[(Learning store and artifacts)]
  M --> C[Learning controller]
  C --> O[Consolidate / replay / investigate / revalidate / defer]
  O --> S[Restricted experiment executor]
  S --> M
  O --> K[Candidate knowledge]
  K --> G[Independent promotion gate]
  G --> V[Versioned active knowledge]
  V --> A
  M --> U[Read-only views and authorized controls]
  V --> X[Verified frozen export]
  X --> F[Independent sealed evaluator]
```
No arrows from final evaluator back into the learning store. Development evaluation feedback is permitted; promotion feedback is bounded. Learner, target agent, optimizer, trusted supervisor and evaluator are distinct roles; model vendor is not an isolation mechanism.

## Components and access
| Module | Responsibility | Must not access |
|---|---|---|
| Reference runner | Fixed model, prompts, tool calls, execution limits, solution artifact | Hidden oracle, other conditions' memory |
| Recorder | Ordered events, observations, outcome/provenance, redaction | Secrets in traces or sealed content |
| Memory service | Typed facts/skills/evidence, versioned retrieval and lifecycle | Final tasks or private logs |
| Controller | Conditional bounded learning decisions and evidence acquisition | Final tasks, scoring code, unconstrained execution |
| Sandbox supervisor | Enforce quotas, fresh workspace, submit immutable artifact | Exposing credentials/host/control sockets to task code |
| Gate runner | Independently evaluate fixed candidate vs fixed baseline | Learner editing oracle or scored candidate mid-run |
| Budget gateway | Reservation/admission, request lifecycle, reconciliation | Unmetered bypass; cross-partition task payload exposure |
| Final evaluator | Verified frozen set, task-owned retrieval and solver run, scoring | Mutating learner memory or sharing task-level results |
| API/dashboard | Accurate persisted views, authorized commands, evidence navigation | Direct arbitrary shell, oracle/secret access, misleading metrics |

## Contracts and proposed extensions
Keep current schemas in `contracts/v1/` (bundle name, not per-model version). Existing `SkillSetExport` v2 and `GateRequest` v2, `GateVerdict` v1, `ScenarioSpec`/`ExecutionResult`, `RetrievalRequest`/`RetrievalResult`; `report_schema_version=2` remains provisional. Do not modify generated schemas by hand: version source models, regenerate `uv run somnia contracts export`, validate schemas and record change. See `contracts/README.md` at base.

| Interface | Minimum proposed request | Minimum proposed response |
|---|---|---|
| Agent run (new; agree jointly) | opaque run/task ID, public task objective/contract, public initial artifact, permitted tools, frozen model/harness/config IDs, verified knowledge set, quotas, seed if supported | status, immutable solution ref/hash, permitted trace refs, tool/inference counts, termination reason, elapsed and usage receipts |
| Scenario executor | versioned scenario, controlled initial state, intervention, image digest, quotas | execution outcome, observations, artifact hashes, validity/error, costs |
| Independent score (new) | evaluator-only task/oracle manifest, submitted artifact hash, condition/run/root/repeat IDs | assertions, binary outcome or invalid category, oracle version/hash, evidence and resource records |
| Gate | frozen candidate hash, exact baseline set, authorized suite identity, runner/config/version and limits | authenticated receipt, verdict, bounded reason, candidate/baseline/suite/config hashes; detailed scores private |
| Retrieval | task query, scope, permission, frozen set, context allowance | selected versions, eligibility/exclusion reasons, tokens and provenance |
| Budget/accounting | opaque operation identity, price snapshot, maximum billable usage, envelope | reservation ID, request-state/usage reconciliation, alert state; no sealed prompt text to learner |
| Report | run ID and role | persisted operations, outcomes, usage, evidence refs, unknowns, simulation flags |

Full GateVerdict v1 includes paired task-level scores today. Do not send them to learner for promotion/closed suites by default. Design and version a sanitized receipt contract referencing private signed/independently pinned record; migration and compatibility reviewed before real gate. A hash without trusted origin is not authentication. Pin digest/manifest in evaluator-controlled immutable location after verifying artifact; verify whole canonical export (`somnia-cjson-v1`) and scientific-use blockers. Mock+independent forbidden. Candidate gate bound to exact baseline (D032); after activation other passing candidates become stale and require revalidation. Do not alter promotion semantics to accommodate a flexible controller.

Reference execution (A2.1, `contracts/reference-execution-spec-v1.md`): solve runs are `reference_runs` owners alongside sleep runs (migration 0004). Every gateway reservation, request and call has an execution owner. Reference calls are per-turn call attempts. Only the actual send-permit winner sends. Finalization is acyclic, and the owner row holds the committed terminal head.

## Logical storage and lifecycle
Preserve actual migrations; proposed fields/tables require design and forward migrations. Projects/sessions/events/artifacts, memory_items/versions (logical), embeddings, sleep runs/stage attempts, hypotheses/scenarios/experiment runs, skills/versions, gate decisions, sets/members, provider calls/reservations, audit events. Add learning opportunity, operation attempt, capability observations and selection/stop decision records only as justified by the smallest cycle. Typed identifiers/filter fields, JSONB for variable payloads, hash-addressed large artifacts. Enforce foreign keys/project boundaries/immutable versions; record stage attempts and idempotency.

Conditional operations are not free-form orchestration: durable snapshot, bounded policy choices, validate action, execute and checkpoint observation, update agenda, gate candidates, finalize. Preserve fencing tokens, transactionally persist stage outputs before advancing, at-least-once semantics with idempotent effects. D044–D049 remain authoritative for external calls. Billing reconciliation alone does not authorize resend. Unknown charges remain held; operator-only receipt pauses; lease loss does not erase late response. Fix lease heartbeat, safe bounded retry and manifest gaps before paid scale.

## Evaluation separation and accounting
Sealed-task retrieval uses evaluator-side frozen export and private logs (D039), never current learner retrieval. Provider gateway also persists prompts/responses; evaluator calls must not enter learner-side request records. Propose separate evaluator-owned gateway instance/private storage with preallocated non-overlapping CAD envelopes controlled by trusted operator, or centrally enforced opaque accounting with private payload logs. The first option reuses current recovery design without leaking task content; prove the total allocated liabilities cannot exceed the current aggregate authorized allocation, disallow reallocation until reconciliation, include uncertain charges. No unmetered path or weakened exact-response/recovery semantics. Interface details require joint review and tests (RQ-E07).

Use distinct OS/process users, DB credentials, restricted mounts, secret stores, evaluator-owned directories, logs and run manifests. Worktrees are not security. Developer/evaluator review bundles exclude hidden material. Scope gate feedback, query counts and aggregate data. Verify least privilege with attempted access, not policy text alone. Final tasks/oracles live outside learner checkout and containers; final assessment runs on immutable artifacts, no feedback or writeback. No hidden-oracle access while solver executes; score submitted artifact in a trusted separate process with isolation appropriate to untrusted code and tests, without giving solver source access or oracle output. No task-controlled grading overrides.

## Sandbox and reproducibility
Before generated code: non-root, no privileged flags, no host workspace/home or Docker socket, no provider keys, read-only base, bounded writable task directory, no external network, CPU/RAM/PID/time/output limits, pinned dependencies/image, reset state and collect artifacts safely (path/symlink checks). Test denied filesystem/network access, quotas, timeout/kill and no hidden oracle access. Docker is not proof of isolation; only controlled local tasks now, stronger isolation before hostile workloads. Trusted deterministic fixtures only until verified sandbox.

Manifest: code commit/dirty-tree/lock hash, image, task/oracle hashes, model/version/provider/settings, prompt/templates, tools, retrieval, knowledge hashes, seeds/order, root/run/repeat, timestamps, allowed and actual costs, validity/deviations. Provider nondeterminism limits exact repeatability. Backup DB and artifacts together and test restore. Use the existing Python/uv/Postgres versions until compatibility-driven change. Future API endpoints: `/v1/sleep-runs`, run events, skill versions, authorized activation/rollback, read-only evaluation aggregates; authenticated scope, idempotent mutations, polling before SSE. No API/dashboard contract change is made by this document.
