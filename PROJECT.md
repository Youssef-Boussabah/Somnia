# Somnia — master research specification
v0.2.1 | 30 November 2026, reconciled 1 December 2026 | Direction and proposed designs

## Research mission
Can AI agents become more capable autonomously through experience? Somnia studies how an agent can acquire useful knowledge, recognize limitations, investigate untested situations, practice, consolidate discoveries into reusable procedures, and retain them without harmful interference. Offline learning is a promising scheduling strategy, not an assumption that sleep is always superior to immediate or on-demand learning. Progress must be measured in downstream behavior, not model confidence, memory volume, elaborate architecture or visible activity.

The scientific question is broader than memory, fault detection or experiment selection. The first controlled study tests whether deliberately acquiring decision-relevant evidence can improve transferable learning. Its result will inform later mechanisms. Novelty is unproven: active experimentation, sleep-time compute, replay, gated skill evolution and curriculum selection all have prior art. See the candidate reference register in RESEARCH.md; its entries still require verification.

## What changes in the agent?
Agent = fixed model and version + harness/instructions + tools + external knowledge + working state. Initial research freezes weights, permissions, task tools and comparison configuration; learning modifies only authorized, versioned external knowledge. Working experiences are recorded immediately. Offline operations are conditional; active learning may acquire new information in a controlled environment. Independently validated facts/procedures may become active. No uncontrolled self-modification, weight update, new executable skill or write to a user's live agent configuration in v0.1. Later executable tools, world models, cross-model learning and weight adaptation are research directions, not implemented capabilities.

## Core learning loop
1. Wake: perform tasks with fixed tools and current knowledge; record authorized experiences.
2. Review: identify important observations, capabilities, successes, failures, uncertainty and contradictions.
3. Choose: consolidate existing evidence, replay, investigate, explore, revalidate or defer; prioritize future behavioral value rather than curiosity alone.
4. Acquire: execute valid, sandboxed interventions when useful; preserve observations and counterexamples.
5. Learn: retain scoped facts and propose procedures; generalize progressively, never erase useful specificity.
6. Verify: independently test candidate against exact current set, retention and boundary cases; pass/reject/inconclusive; no mandatory promotion.
7. Use: activate only permitted validated artifacts, selectively retrieve during new work, record use and contradictions.
8. Assess: independent test on unfamiliar tasks; sealed final never feeds learning. Repeat in development and longitudinal studies under defined protocol.

## Illustrative development case
A notebook indexer advances progress before output is durable. Interruption may cause silent data loss. A trusted development fixture compares interruption/restart of a reference implementation and a deliberately faulty one. Somnia may learn a local property or propose a procedure for detecting recovery boundaries. A different service may use an idempotency token only for logging, not deduplication; blind retry is unsafe. A safe reconciliation strategy might make the uncertainty irrelevant. This example tests distinguishing observed behavior, repair, fact transfer and diagnostic procedure transfer. It is illustrative public development material, never a sealed task or claimed result.

## Scope and acceptance
Initial laboratory: small local executable Python systems (restart/checkpoint, retry, atomic updates/concurrency where deterministic scheduling is possible). No live external services; make task contracts explicit, support multiple correct solutions and measure with independent oracles. Include irrelevant, already-solved, ambiguous and changed-scope situations, not only tasks favorable to investigation. Later interactive domains, real repositories, web/research agents and integration depend on evidence.

| Milestone | Required evidence |
|---|---|
| Foundation | Durable mock path, reproducible tests; mock remains mock |
| EXP-000 | Real model + valid executable observations + independent promotion decision + fresh-session retrieval/report, including valid rejection |
| EXP-001 pilot | Model calibration, valid paired records, learning variability, costs, fair M3/M2 controls |
| EXP-001 independent assessment | Frozen protocol, untouched tasks, complete uncertainty/limitations and interpretable primary contrast |
| EXP-002 | Strong comparator faithfully adapted/audited; system-level comparison |
| Longitudinal/replication | Independent cycles/models/domains with retention and interference results |

Numerical aspirations (+5–10 pp, 90% recall, 5% regressions, 100+ tasks) are not requirements, sample-size justifications or evidence. Negative/inconclusive results are legitimate. A working prototype does not establish a positive effect.

## Roles and priorities
Research lead (user): direction, authorization, interpretation, Git, release and authorship decisions. ChatGPT: architecture/research coordinator, evidence discipline, scoped assignments and continuity. Claude Code: backend/learning mechanism. Codex: independent evaluation, oracle design, statistical analysis and engineering/security review. Claude models: research console. Development assistants are not automatically the experimental model. Mentor can advise methods and publication; credit follows contribution, not tool use or title. No unnecessary new framework/database or agents. Local-first and public repo; all evaluation secrets remain isolated. Flexible research funding; user-authorized bounded phase/study spending, complete cost accounting, no automatic increases (D061). See PROJECT_CONTEXT.md, DECISIONS.md and BUDGET.md.

## Current deliverable
This is documentation v0.2.1 (the v0.2 research-design revision plus the D061 funding amendment), not an application release. It does not change code, authorize paid experiments, publish research, install integrations, or claim a real learning result. It was applied locally with the history-preserving script and reconciled on 1 December 2026; the user reviews and commits.
