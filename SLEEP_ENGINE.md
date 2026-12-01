# Somnia — offline learning controller
v0.2.1 | 30 November 2026, reconciled 1 December 2026 | Proposed policy; existing seven-stage implementation mock-only

## Objective and timescales
Select learning actions that are expected to improve future behavior, including doing nothing. Immediate recording and urgent scoped corrections; offline deeper inquiry/practice/consolidation; on-demand investigate when needed. Do not assume offline superiority. EXP-000/001 start after a prespecified sequence of working sessions using explicit trigger and frozen snapshot. Later event/idle/scheduled/predictive trigger and preemption are separate studies. New experiences queued for later snapshot. Sleep cannot silently interrupt a task or spend beyond authorization.

## Inputs, outputs and policy
Inputs: allowed immutable episode snapshot, current active set, target/optimizer config, available task and intervention menu, approved public contracts/oracle rules, permission/quotas and reserved learning allowance. Outputs: opportunity/decision records, evidence, experiments/validity, candidates/gate receipts, version changes, costs, stop/termination reason, report. Empty candidate list is legitimate.

Collect opportunities from repeated failures, fragile successes, inefficiency, contradictions, knowledge gaps and underassessed capabilities. Use descriptive capability observations by task family, scope, sample counts, outcomes, versions and uncertainty/unknown; not a calibrated competence profile from sparse results. A successful episode can conceal a failure boundary. Weakest area is not necessarily most learnable/useful. Reserve exploratory work only when feasible; review skill interactions and retention.

```mermaid
flowchart TD
 A[Freeze snapshot and policy] --> B[Build/refresh opportunity agenda]
 B --> C{Eligible useful operation?}
 C -->|No| Z[Finalize report / defer]
 C -->|Yes| D[Select action and record rationale]
 D --> E[Consolidate / replay / investigate / explore / revalidate]
 E --> F[Verify observations and checkpoint]
 F --> G{Candidate justified?}
 G -->|No| B
 G -->|Yes| H[Freeze candidate and independent gate]
 H --> I[Stage / activate if allowed; reject / inconclusive otherwise]
 I --> B
```
Every iteration bounded by authorization, work limits, stopping rule and validation allowance; a durable checkpoint is not an unlimited loop. Preserve existing leases, immutable artifacts, request lifecycle and activation invariants. Implement the smallest real path before general policy orchestration; adapt stages with explicit no-op/skip records and versioned transitions, not fake executions.

## Opportunity and experiment records
Opportunity ID, type, scope/environment, evidence refs, competing explanations or uncertainty, decision affected, plausible actions and observations, recurrence/impact rationale, evidence sufficiency, expected transfer, estimated resources, priority/eligibility, alternatives, status and revisit condition. Scenario includes public task/contract, fixture/state, hypothesis, intervention, predicted observation/falsifier, invariant, reference/known fault, oracle/version, image and quotas, seed. Candidate validity must not depend only on model confidence; reference passes, fault mutation detected, reachable intervention, stable repetitions, reasonable contract accepting valid alternatives, dependency/isolation verified. Generated tests and generated solutions may share wrong assumptions; independent reviewed oracle required. Invalid scenario and cost retained, not counted as discovery.

## Initial reproducible selection proposal
The theoretical objective is expected future decision utility after observing evidence minus learning cost in compatible utility units. We do not know those distributions or units yet. The initial heuristic is ordinal, auditable and deliberately simple, not a learned or calibrated value-of-information estimator. Freeze rubric and tie/unknown handling before pilot comparisons; adjust only on development.

| Factor | 0 / 1 / 2 rubric (proposed) |
|---|---|
| Relevance R | no identified future use / plausible family relevance / repeated or independently justified high-consequence relevance |
| Decision impact I | no action/outcome change / plausible improvement / materially different decision or important outcome |
| Evidence E | cannot distinguish or act / informative but partial / discriminating observation or sufficient support |
| Transfer T | instance only / related scope plausible / structural transfer rationale |
| Cost C | low / medium / high, converted to 1 / 2 / 3 via frozen development resource thresholds; never substitute this for actual budget reservation |

Filter eligibility first: permitted, valid, feasible, accounting bound, no known decisive evidence already sufficient for a redundant experiment. For an investigative candidate with R,I,E positive, provisional score `R * I * E * (1 + T) / C`; unknown factors remain flagged (use conservative middle ordinal only when documented plausible, route unknown evidence availability to bounded exploration if feasible). Zero relevant benefit → defer, no forced experiment. Use stable seeded tie order; freeze thresholds and rationale schema. Apply rubric to investigations; simple deterministic rules route already sufficient evidence to consolidation, conflicts to revalidation and familiar tasks to replay, rather than forcing identical score units across unlike activities. Static selector M2 uses predeclared mechanism/risk checklist order and cost eligibility, does not adapt to acquired observations except common eligibility/termination. M3 updates scores after observed evidence. Same feasible experiment menu, limits, feedback, consolidation and gate; log selections, estimates, realized outcomes, decision reasons, invalid/discarded actions. Uniform selection exploratory; one-in-four random exploration is historical proposed default, not established optimal; keep disabled in primary comparison unless frozen for both policy design and analysis. Compare selector to strong fixed policy, failure frequency and uniform controls when affordable.

The ordinal product imposes assumptions, can misrank rare high-impact needs, and is only a proposed initial policy. Test alternative ranking/stopping and credit assignment later. No claim of originality; candidate references HExA, FGSE, GenericAgent, MAGELLAN and decision-aware experiment design inform it (unverified; RESEARCH.md).

## Operations and stopping
Consolidate if existing evidence sufficient; replay to compare prior approaches; investigate discriminating uncertainty; explore underassessed capabilities; revalidate conflicts/change; defer when low value/unresolvable. Preserve observations independent of candidate. Distinguish valid failure, success, invalid scenario, infrastructure error, timeout, safety failure. Store candidate knowledge with scope, exclusions, evidence/counterexamples; no universal rule from a single event. No need to produce skills each cycle. Preflight the whole bounded operation including validation. Original defaults (up to 4 hypotheses, 2 proposed scenarios each, 4 executed scenarios, 2 attempts/scenario, 2 candidates, review after 2 cycles) remain provisional engineering bounds, not research targets; actual limits set in manifest based on measured cost and feasibility.

Stop/defer on sufficient evidence, repeated noninformative tests, no feasible discriminating action, no worthwhile remaining decision change, invalid contract, stale snapshot/baseline, active work resource conflict, exhausted time/resources or budget uncertainty. Hard safety/permission/billing stop deterministic. Record why and whether resume/revisit appropriate. No automatic resends of outstanding requests. No unbounded recursive model calls. If one candidate activates, others validated against old set must revalidate. Validation feedback bounded per EXPERIMENTS. Passing a small gate doesn't establish no population regressions. A finalized run is not evidence of successful learning.

## Long-term adaptation
Log downstream validation/development outcomes, retrieval/use, costs and learning-run IDs for later controlled policy learning. Attribution across several investigations/skills is hard; compare fixed vs adapted policies, evidence withdrawal, randomized skill exposure on reserved development tasks. No final evaluation feedback, policy rewriting, weights or permission changes in initial study. See RESEARCH_QUESTIONS.md.
