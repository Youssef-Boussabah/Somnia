# Somnia — scoped work assignments
v0.2.1 | 30 November 2026, reconciled 1 December 2026 | Proposed next scopes; no assignments launched by this revision

Read PROJECT_CONTEXT.md, STATUS.md, DECISIONS.md, AGENTS.md and specialist files. User alone stages/commits/pushes. Preserve D021/D039/D041/D043/D044–49. Do authorized reversible scoped work; no paid calls, new integration, real-agent skill adoption or release without authorization. Do not spawn extra agents just because roles exist.

**Identifier note.** Work assignments are named "Assignment A2", "Assignment A3", "Assignment B1"–"Assignment B3", "Assignment C" and "Assignment D". They are not the EXP-002 experimental conditions B0–B4 in EXPERIMENTS.md (written "condition B1" where ambiguity is possible), the research-question IDs such as B01 or D01 in RESEARCH_QUESTIONS.md, or the decision IDs D001–D061 in DECISIONS.md. In earlier records (for example D059), "B1" means Assignment B1.

## Completed Assignment A / D checkpoint
Foundation and repairs at `27f372c`; review/push completed according to 20 Nov handoff. Do not redo the same review as a mandatory gate. Existing missing heartbeat/retry/manifests and sandbox/evaluator boundaries remain; scoped changes reviewed by Codex. See STATUS.md for actual evidence. Review ZIPs/reports stay outside repo at `C:\Users\Youss\Documents\Projects\Somnia Review`.

## Assignment B1 — Codex: development-only scorer (CAD 0; completed and accepted at `2343712`, D062)
Objective: smallest independent evaluator slice using public trusted fixtures; propose reference-agent input/output and score contracts jointly before Claude implementation. Read contracts/README.md, EXPERIMENTS.md, ARCHITECTURE.md, RESEARCH_QUESTIONS.md E01/E02, BUDGET.md. Inspect current code/contracts and `somnia_dev_scorer.py` if actually available; report missing file, do not assume. Own development evaluation fixtures/schema/scorer/tests and public interface proposal. No generated/untrusted code, paid calls, sealed final assets or comparator reproduction. Do not change core/backend code without coordination.

Deliver: one public checkpoint/restart task with deterministic interruption, behavioral contract and reference/fault fixtures; trusted scorer detects missing/duplicate output and preserves validity. Demonstrate reference pass, known fault fail, incomplete/invalid pair; task ID, independent root ID, repeat, condition, run/set ID if applicable, outcome/validity/evidence. No dropped pair. Distinguish public task objective/tools/artifact and evaluator-only oracle/inputs; propose typed runner request/result and scorer result fields, no hidden examples. Label fixture outputs synthetic engineering, no learning result. Provide exact commands, actual outputs, changed files, tests, limitations, compatibility issues and next gate. Review by coordinator/user; Codex owns scorer, Claude Code jointly reviews public contract. Assignment B1 may use trusted deterministic local code without generated-code sandbox; explicitly state that isolation of arbitrary code is not verified.

## Assignment A2 — Claude Code: reference runner and execution integration
**Split (D063).**
- **A2.1:** contracts, execution owners (migration 0004), gateway/ledger integration, recorder, lifecycle, leases, finalization. Implemented 1 Dec 2026; Codex review withheld acceptance (A21-R01…R10). Correction A2.1-R01 delivered 2 Dec 2026, unstaged; Codex verified nine findings and kept A21-R02 open (dispatch after the deadline). Dispatch correction A2.1-R02 (D077) delivered 2 Dec 2026, unstaged; awaits Codex's focused verification. Not accepted.
- **A2.2:** mock reference-agent loop, sandbox supervisor with host probes, program intake and assessment. Not authorized.
- **A2.3:** independent scoring, pairs, retry review, end-to-end tests. Not authorized.

Specification: `contracts/reference-execution-spec-v1.md`.

Original scope: Implement narrow model adapter interface, fixed task runner, event recorder, artifact submission, sandbox supervisor (prebuilt restricted container and tests), run manifests; trusted fixture/mock provider first. Preserve budget/request/lease semantics; heartbeat and bounded retry policy as required before real calls. No provider secret in tasks, no hidden oracle mount, no final tasks or evaluator credentials. Deliver contract/version changes, checks of forbidden access/resource limits, fresh runs, durable trace and report. Codex integration review before generated code or paid runs.

## Assignment B2 — Codex: evaluation boundaries and validation
Own independently authored development/validation suite, mutation/oracle tests, private scoring process, partition lineage and permission design, verified export receipt, sanitized gate feedback and private retrieval. Jointly solve evaluator model request privacy + conservative global accounting (E07); don't leak prompt/response or final task text via ledger/logs. Prove learner denied access, frozen set verification, mock refusal, stale candidate, invalid/missing paired records. Use private evaluator store; only public contracts/dev examples shared. Do not generate final material until isolation proven; user authorization as appropriate. Audit/pin comparator(s), license, documented run before reproduction claim; no paid calls until preflight.

## Assignment A3 — Claude Code: real learning feasibility
After verified execution/independent gate and authorized model access, connect real reference agent to one bounded wake–sleep–wake cycle. Conditional operation records (consolidate, investigate, no-op, evidence, candidate); objective observations, independent gate receipt, exact-baseline activation or rejection, fresh retrieval/report. Verify resumability/rollback, no duplicate charge/promotion, safety. Do not expand algorithm/dashboard prematurely; all results genuine, no scripted gate. Cost per BUDGET. Codex independently reviews and assesses EXP-000 feasibility.

## Assignment B3 — Codex: mechanism pilot and protocol freeze
After real feasibility, calibrate research questions B01/B02/B08, propose fixed strong M2 and adaptive M3 comparable menu/limits, M0/M1 as allowed. Estimate cost/variance across independent learning runs and roots; prespecify analysis, missing rules, freeze plan and report negative findings. No final exposure until agreed protocol, isolation and protected budget. EXP-002 comparator study separate; no claim of faithful reproduction before actual audit/run.

## Assignment C — Claude frontend: research console
Start after stable report/API contracts, initial 2D read-only views and clearly labeled fixtures; integrate real events then brain. See DASHBOARD.md. No hidden tasks/secret access, no fake metrics, no unauthorized mutations, no Higgsfield. Browser verification and accessibility, data equality and scope tests. Do not block learning experiment.

## Assignment D — Codex integration/security review
Review actual changed source/contracts/tests, not summary alone. Check accounting/recovery, sandbox, permissions, oracle validity, frozen manifests, leakage, activation and reporting. Findings severity, reproduction evidence, fix scope coordinated; do not weaken research checks to pass. State what was independently rerun versus reported.

## Handoff and records
For every Claude assignment require BOTH written report and review ZIP side by side outside repository in `Somnia Review` directory, including reviewable working tree (unstaged/new changes), not `git archive HEAD` only. Exclude `.git`, `.env`, secrets, caches, DBs, runtime artifacts, sealed material, nested ZIPs. Verify archive includes edited source and tests. Report base commit, task/ownership, changed files and contracts, exact commands/output, results vs mocks, costs/holds, failures/limitations, review next gate. Update STATUS for actual progress, DECISIONS for changed decisions, RESEARCH_JOURNAL for findings/costs and RESEARCH_QUESTIONS for evidence. User alone stages/commits/pushes; suggest commit message without AI co-author attribution.
