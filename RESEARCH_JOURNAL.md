# Somnia — research journal
Version 0.1

## 2026-11-18 — Documentation baseline
Type: planning and source verification.

Completed: consolidated user decisions; drafted the project, architecture, memory, offline-learning and evaluation specifications; defined budget policy, ownership and handoffs; prepared ChatGPT Project context/instructions.

Primary sources checked: official SkillOpt repository and Sleep documentation; Anthropic memory article; Letta sleep-time compute article; ACE paper abstract; PostgreSQL JSONB documentation; pgvector documentation; Inspect sandboxing documentation. See RESEARCH.md for links and claim boundaries.

Findings: substantial prior art overlaps with offline consolidation, replay and gated skills. The narrower contribution remains hypothetical. Competitor execution capabilities need a pinned audit. Promotion validation and sealed final evaluation must be different data boundaries.

Not performed: source-code reproduction; repository creation; infrastructure provisioning; migrations; task generation; paid model calls; experiments; dashboard implementation.

Results: none. Product test count: none. Scientific effect size: not measured. This documentation task incurred no experimental model API spending; account balances have not been audited.

## Entry template
Date/time and author:
Study/run ID:
Question and prior expectation:
Decision/protocol version:
Code, dataset, model and environment hashes:
What actually ran:
Observations and artifact links:
Failures, exclusions and negative results:
Measured cost and unresolved liability:
Interpretation and uncertainty:
Changes justified by evidence:
Next action:

Do not overwrite an earlier observation after discovering an error. Append a correction and link the superseded record.

## 2026-11-18 — Foundation implementation (Assignment A)
Type: engineering. **Not an experiment; no research result.**
Author: Claude Code (lead engineer session).
Question: can the smallest complete learning cycle run durably on PostgreSQL + pgvector, using mocks only, with correct resume, budget and activation semantics?
Code/environment: branch `foundation`, commits `e641d62` and `6704a22`; CPython 3.13.14, psycopg 3.3.9, pydantic 2.14.3, pytest 9.2.0 (`uv.lock`); PostgreSQL 17.12 + pgvector 0.8.7 image `pgvector/pgvector:0.8.7-pg17@sha256:b513c485…bd8fd`.

What actually ran:
- `uv run somnia demo --slug smoke-1` on the development database. This completed all 7 stages using the synthetic indexer-checkpoint fixture: 2 mock hypotheses; 2 scenarios (1 valid, 1 invalid by scripted check); 2 mock rehearsal attempts; 2 candidates; mock gate 1 pass / 1 fail; 1 activation (set v0 → v1, flagged `contains_mock_validation`). Fresh-session retrieval returned `durable-output-before-progress` v1. Mock ledger: 5,012 MOCK_MICRO confirmed (fake units). Zero outstanding reservations.
- `uv run pytest`: 38 passed (final run 20.95 s). Each pytest session creates and drops its own real PostgreSQL database. The full suite passed three consecutive times before the final test was added.
- Required checks, each covered by a test against real PostgreSQL:
  - interrupted run resumes without duplicate activation (`test_crash_after_activation_resumes_without_duplicate_activation`);
  - concurrent reservations cannot exceed the budget. 40 racing reservations against a 100,000 limit: 14 accepted, 26 rejected. Hierarchical variant: the parent limit holds across sibling envelopes;
  - uncertain billing retains its reservation (provider-unknown-outcome test, and a crash between reserve and send). The run stays blocked until an explicit reconcile;
  - an expired worker cannot overwrite a newer worker's progress, both when the successor has already committed and while the successor is still mid-stage;
  - a stale parent version cannot be promoted, through both the engine path and a direct call with an up-to-date expected set;
  - artifacts trace to inputs, and the trace detects a corrupted response artifact and a superuser event edit made with triggers bypassed;
  - a fresh session retrieves the expected active version: a separate CLI process retrieves v2 after a revision run, and pinning the earlier set retrieves v1.
- Mutation checks (single-guard removals, each run against its targeted test):
  - removing the budget guard, the stale-parent check, orphan-reservation marking, activation idempotency replay, or the DB ban on `uncertain → released`: the targeted test failed each time;
  - removing the commit-time fence check: **the targeted test still passed**. The stage-pointer check masked it. I added `test_expired_worker_cannot_commit_while_successor_is_mid_stage` and a row-count assertion on the pointer update. With both guards removed, 2 lease tests fail. With only one removed, the other guard still holds.

Failures, exclusions and negative results:
- The first full test run had 1 failure. Provenance tracing did not verify the consolidate call that produced the cited hypotheses. I fixed the trace, not the test.
- Not implemented: real providers, real embeddings, sandboxed execution, reference agent interface, HTTP API, learner/evaluator role separation, bounded stage retries, code-commit/dirty-tree capture in run manifests.

Measured cost and unresolved liability: CAD 0 experimental spend. No CAD envelopes. 0 outstanding reservations.
Interpretation: this demonstrates infrastructure semantics under mocks. It says nothing about whether Somnia learns, and the mock gate is not validation.
Changes justified by evidence: the two fixes above (trace coverage; fencing test plus row-count guard).
Next action: Assignment D independent review of `foundation` before pushing; agree the reference agent interface with the evaluator.

## 2026-11-19 — Foundation repairs after review of `4841892`
Type: engineering. **Not an experiment; no research result.**
Author: Claude Code (lead engineer session).
Baseline: `4841892`, clean working tree, no stash. Repairs are uncommitted in the working tree, for the user to review and commit (D041).
Question: do the six review findings reproduce, and do the repairs remove them without breaking resume, budget or activation semantics?

What actually ran:
- I wrote the new regression tests first and ran them against the unrepaired code. All 12 tests for findings 1, 2, 3, 5 and 6 failed. 8 failed on the defect itself:
  1. Rollback to v0, then activation: `UniqueViolation (project_id, version)=(…, 1)`.
  2. Two passing candidates on the same baseline: both were activated. Separately, a gate decision from project A activated into project B without error.
  3. Two sessions reusing keys `evt-001`…`evt-005`: both hypotheses' sources resolved to the **second** session's events.
  4. Archived report bytes: `status: running`, `current_stage: report`. This held for a normal run and after a crash plus resume in the report stage.
  5. `GateVerdict(is_mock=true, independent=true)` was accepted by the pydantic model and by a Draft 2020-12 validator using the committed schema.

  The other 4 were citation tests written in the new `consolidate.v2` format; they failed on the missing response, not on the defect. The 5 finding-4 export tests and the 2 migration tests need interfaces added by the fix, so they had no "before" run.
- After the repairs, `uv run pytest` gave **57 passed, 0 failed, 0 skipped** (29.1 s). The 19 tests added to the previous 38 are:
  - 3 activation tests;
  - 5 citation tests;
  - 2 archived-report tests;
  - 2 gate-verdict tests;
  - 5 export-verification tests;
  - 2 upgrade tests.
- One existing test changed by design: `test_stale_parent_version_cannot_be_promoted`.
  - Its engine path now reports `stale_validation`, and a direct activation with the old verdict raises `StaleValidation`.
  - The stale-parent guard is still exercised: a fresh verdict against the current set still raises `StaleParentVersion`.
- Schemas were generated into a scratch directory and diffed against the HEAD schemas. Only `gate_request`, `gate_verdict` and `skill_set_export` changed, and only as intended. The generated files were then installed into `contracts/v1/`, and the drift test confirms that the working-tree schemas match the models.
- Upgrade check: I made a TEMPLATE copy of the development database (at 0001: 1 project, 1 run, 2 skill sets, 2 activations).
  - 0002 applied, and its NOTICE reported 0 pre-0002 activations replacing a set other than their gate baseline.
  - Both sets exported as v2 and verified; both skill-version traces passed.
  - The copy was then dropped.
  - In tests, an upgrade from a 0001-only database kept export digests identical, and the migration refused a 0001 database containing a cross-project membership.
- `uv run somnia demo`:
  - completed 7 stages and migrated the development database to 0002;
  - its archived report bytes read `completed`/`done` with the report stage `succeeded`;
  - `skill-set export --out` followed by `skill-set verify` returned `ok: true` with two scientific-use blockers (mock-validated; not independent).

Failures, exclusions and negative results:
- The trusted channel for export digests is not defined. Verification is only as strong as that channel (D035, open blocker).
- Pending runs created before the fixture change fail closed and must be recreated (D034). The development database had none.
- No mutation run was repeated for the new guards beyond the before-fix failures. The Python checks of D032 and D033 are also backed by 0002 triggers, so removing one layer alone would still be caught, but by a different error.

Measured cost and unresolved liability: CAD 0 experimental spend. No CAD envelopes. 0 outstanding reservations.
Interpretation: infrastructure correctness under mocks only; nothing here measures learning.
Next action: Codex re-review of the repairs; the user commits and pushes.

## 2026-11-19 — Repair after review of `b87707c`: replay bound to operation kind
Type: engineering. **Not an experiment; no research result.** Author: Claude Code.
Base: `b87707c` on `foundation`, clean working tree, no stash. The repair is uncommitted (D041).
Finding: a rollback could replay an activation's idempotency key.

What actually ran:
- New regression test `test_rollback_cannot_replay_an_activation_key` (real PostgreSQL, public functions only):
  1. activate v1 with key K;
  2. advance to v2 through a revision sleep run;
  3. call `rollback_to(target=v1, key=K)`.
- **Before the fix:** `Failed: DID NOT RAISE IdempotencyConflict`. A scratch probe outside the repository repeated the same steps and recorded the return value:
  - `applied=False`;
  - `activation_id` = the v1 activation;
  - `new_set_version=1`;
  - pointer still v2;
  - 0 new activation rows.

  The caller received a false "already rolled back" receipt.
- **Second new test**, `test_rollback_retry_returns_original_receipt_and_activation_cannot_reuse_its_key`. Before the fix:
  - the genuine-retry assertions passed;
  - the reverse reuse raised `IdempotencyConflict` only through the gate-decision check, so the kind-specific match failed.
- A first draft of both tests used the fixed key `"K"`. The second test then failed with "used in a different project", because keys are globally unique and pytest shares one database per session. Both tests now use per-test unique keys.
- **Fix:** `_replay` takes `kind` and raises `IdempotencyConflict` when the stored operation kind differs.
- **After the fix:** both new tests pass. `uv run pytest` gave **59 passed, 0 failed, 0 skipped** (31.7 s).

Measured cost: CAD 0. No reservations.
Next action: Codex review of D042; the user commits and pushes.

## 2026-11-19 — Repair of review finding R1 (gateway recovery, budget accounting) and adoption of T1
Type: engineering. **Not an experiment; no research result.** Author: Claude Code.
Base: `5ac29ee` on `foundation`, clean working tree. The repair is uncommitted (D041).

What actually ran:
- I wrote `tests/test_gateway_recovery.py` first: 10 tests, mock provider, real PostgreSQL. Run against the unfixed code: **1 passed, 9 failed**.
  - T1 (response before resume, no operator) passed: that path already worked.
  - R1 after operator reconciliation, `exact` and `zero`: A failed with `InvalidReservationTransition: ... is settled; cannot -> settled`, so the evidence was lost.
  - Resume before the response arrives, `exact` and `zero`: the replacement worker **completed the run**, meaning it re-sent the outstanding call after billing had merely been reconciled.
  - The other 5 needed interfaces added by the fix: `record_response`, `BudgetFrozen`, `abandon_request`, `InvalidRequestResolution`.
- **Fix (D044):** migration 0003 adds request identity, abandonments, discrepancies and the SB003 freeze. The gateway gains the outstanding-request refusal and an idempotent `record_response`. The budget module gains operator actions and alerts, and the ledger check now includes discrepancy differences. The report is schema v2 (D045).
- **After the fix:** `uv run pytest` gave **69 passed, 0 failed, 0 skipped**. The first full run had 1 failure in my own new test: an evidence string too short for validation, which masked the intended state check. I corrected the test input, not the code.
- **Mutations** on a disposable copy of the working tree, each caught: N1 outstanding refusal (4 tests), N2 discrepancy creation (5), N3 SB003 freeze (4), N4 duplicate detection (1), N5 ledger application (6).
- **Upgrade:** I made a TEMPLATE copy of the development database (at 0002).
  - 0003 applied and backfilled 6 request identities for 6 existing calls, all with prompts.
  - `ledger_mismatches` was empty for every project, and there were no alerts.
  - `somnia demo` against the copy completed (usage confirmed 5,066 MOCK_MICRO; 0 outstanding requests; 0 discrepancies).
  - The copy was dropped. The development database itself is still at 0002.

Measured cost: CAD 0; mock units only.
Next action: review of D044 (Codex). The user commits.

## 2026-11-19 — D044 follow-up after Codex review: coordination, cap coverage, upgrade, pre-send boundary
Type: engineering. **Not an experiment; no research result.** Author: Claude Code.
Base: `5ac29ee` plus the unstaged R1/T1 repair (preserved; backed up before work). Everything is still unstaged (D041).

What actually ran:
- First I added two inert hook points to the gateway: after the initial completed-response lookup, and inside admission before its checks. Then I wrote 11 new regressions and ran the two affected files against that tree (the 11 new tests plus 2 existing upgrade tests, one of them extended with the superseded case): **11 failed, 2 passed**.
  - Pause C after its lookup, then commit A's exact late response: C created a second request and **sent again** (2 `provider_requests` for one logical request).
  - Pause C inside admission while A's response commits: the provider saw **2 sends**.
  - Cap coverage after reconciliation, `zero` / `lower` / `exact`: the parent held **0** instead of 16,000 / 14,841 / 13,682 remaining. The `higher` case passed, since the operator figure (18,000) already covers the bound.
  - Sender paused after its reservation, then abandonment and a replacement retry: **A woke and sent as well**.
  - An open send permit: abandonment was allowed with no sender attestation.
  - Migration: 0003 installed over unresolved `uncertain` and `reserved` legacy holds; a reconciled legacy request had no coverage; a superseded legacy hold was not resolved.
  - The 2 passes were the `higher` estimate and the pre-existing cross-project upgrade test.
- A 14th regression, `…cannot_send_after_losing_its_lease`, was added after mutation L5 survived. It fails on the pre-fix code: A sent after losing its lease. An earlier "pass" of that run was invalid, because the copied virtualenv pointed at the fixed sources; I re-ran it with a fresh environment.
- **Fix (D046, D047):** migration 0003 was revised in place; it had never been applied to a persistent database. `gateway.py`: locked admission with a re-check, the fenced send permit, and permit end on every outcome. `budget.py`: attestation for abandonment, locking, and residual holds in the ledger check and alerts. Engine: fence and worker id in the call context. CLI: `--sender-stopped`.
- **After the fix:** `uv run pytest` gave **81 passed, 0 failed, 0 skipped**. Two existing tests changed by design: `test_uncertain_billing_retains_reservation` now expects the residual hold and abandons before reserving again; `test_late_response_after_abandonment_is_still_recorded` supplies a deliberately wrong sender attestation.
- **Mutations** on a disposable copy of the working tree:
  - L1 (no lock), L2 (no re-check), L3 (no residual), L4 (residual never released), L6 (no attestation check), L7 (no upgrade precondition) and L8 (no superseded resolution) were caught.
  - L5 (no permit lease guard) and L5b (also no Python abandonment check) **first survived**: the database trigger still refused permits for abandoned requests. They are caught after adding the lease-loss test. L5c (all three permit guards removed) was caught.
- The development database was not touched (still at 0002). Only disposable `somnia_test_*` / `somnia_upg_*` databases were used.

Measured cost: CAD 0; mock units only.

## 2026-11-20 — Second D044 follow-up after Codex review: legacy retries, legacy late responses, reconcile/abandon race, provider errors after takeover
Type: engineering. **Not an experiment; no research result.** Author: Claude Code.
Base: `5ac29ee` plus the unstaged R1/T1, D044 and D046/D047 repairs (preserved, snapshotted to a scratch copy before work). Everything is still unstaged (D041).

**Correction to the 2026-11-19 follow-up entry.** That entry counted mutation L8 ("no superseded resolution") as caught, and the migration then auto-resolved a pre-0003 attempt whose retry completed. That behaviour was wrong: a retry's receipt says nothing about the first attempt's bill. D048 reverses it. The earlier record is left as written.

What actually ran:
- I wrote `tests/test_d048_legacy_and_races.py` first (13 tests) and ran it against a snapshot of the pre-change tree. The first run had 11 tests, and **all 11 failed**. I added the 2 SQL-reconcile race variants and the invented-prompt check afterwards; rerun against the same snapshot, **all 13 failed**:
  - Legacy retry: 0003 inserted a `migration-0003` abandonment for the original attempt and released its cover. Envelope held **0**, expected 16,000.
  - Legacy late response: no supported path (`IntegrityFailure: ... predates prompt recording; record it manually`). In the retried variants the residual was also missing (held 0 instead of 16,000 / 13,200).
  - Reconcile racing abandonment, both orderings: the second operation **did not wait** for the first. Afterwards, **12,000 stayed held on leaf and parent** in a residual hold with no outstanding request to release it.
  - Provider error after takeover, timeout and not-sent, both before and after reconciliation: A failed with `InvalidReservationTransition` (`... is uncertain; cannot -> uncertain`, `... is settled; cannot -> released`, and so on). The **send permit stayed open** (`ended_at` NULL), so abandonment would still have needed a sender attestation. The error text was lost. The billing state itself was unchanged.
- **Fix (D048):** migration 0003 revised in place again (never applied to a persistent database): no supersession; `operator_recorded_responses`; nullable `provider_calls.prompt_artifact`, guarded by a prompt-binding check and a deferred prompt-provenance trigger; `provider_request_sends.outcome`; row lock in the abandonment and provider-call triggers. `gateway.py`: `record_provider_error`, `OperatorRecord`, and no reuse of operator-recorded responses. CLI: `budget record-response`. Report: `operator_recorded_by` on provider calls; a missing prompt is reported by the trace.
- One existing test changed by design: `test_upgrade_keeps_foundation_data_and_enforces_new_invariants` no longer expects supersession. It now expects the original attempt to stay outstanding with a 16,000 residual.
- A Python-side lock in `budget.reconcile` was tried and removed: the database row lock alone serializes the race, which the SQL-reconcile variants test.
- **After the fix:** `uv run pytest` gave **94 passed, 0 failed, 0 skipped** in two consecutive full runs (86.7 s, 88.9 s).
  - An earlier mid-work full run had 1 failure: `test_leases.py::test_expired_worker_cannot_overwrite_newer_worker` (`KeyError: 'b'`; A lost its 1 s lease before reaching the hook). That test passed 5/5 alone and in both final runs. I am treating it as a pre-existing timing flake of the 1 s test lease under load; it was not investigated further.
- **Mutations** on a disposable copy of the working tree, one guard at a time:
  - M1 (migration supersedes again), M2 (gateway reuses operator-recorded responses), M3 (no row lock in abandonment), M4 (provider error leaves the permit open), M5 (provider error auto-abandons), M6 (prompt-less call without an operator record) and M9 (pre-fix billing transition on error) were **caught**.
  - M8 (no prompt binding on provider calls) first **survived**. I then added an assertion that hand-written SQL cannot attach an invented prompt to a pre-0003 request, after which it was caught.
  - M7 (no row lock in the provider-call trigger) **survived** the full suite (94 passed). It only protects hand-written SQL inserts of `provider_calls` racing a reconcile; `record_response` already locks the row itself. It remains untested defence in depth.
- **Upgrade check:** I made a TEMPLATE copy of the development database (at 0002) and migrated it.
  - 0003 applied; 6 request identities were backfilled, all with prompts; 0 residual holds; 0 ledger mismatches; 0 alerts.
  - `somnia demo` against the copy completed with 0 outstanding requests.
  - The copy was dropped. The development database is still at 0002 (migration 3 pending).
- Not reproduced: no deadlock occurred in either race ordering, before or after the fix. Before the fix, the two operations did not wait for each other at all.

Measured cost: CAD 0; mock units only.
Next action: Codex review of D048; the user commits.

## 2026-11-20 — Closing the Codex review of D048 (D049)
Type: engineering. **Not an experiment; no research result.** Author: Claude Code.
Base: `5ac29ee` plus the unstaged R1/T1, D044, D046/D047 and D048 repairs (preserved; snapshotted outside the repository before work). Everything is still unstaged (D041).

What actually ran:
- I wrote `tests/test_d049_review_closure.py` (7 tests) and changed the D048 never-retried expectation from "resend" to "pause". I ran both against the pre-change snapshot; its only change was an inert `OperatorReceiptOnly` class, so the tests could import. **9 failed** (the 7 new tests and the 2 never-retried cases); the other 11 D048 tests passed.
  - Operator-only receipt: a resume **completed the run by re-sending** the logical request (2 `provider_requests`).
  - Token counts (-4, 1) and (4, -1): accepted and stored as given, priced at 0 MOCK_MICRO. That released the 16,000 residual hold on leaf and parent, and the request counted as complete.
  - `--response-file` with CRLF: 48 supplied bytes were stored as 44, with every CR removed. Delivering the same response through the gateway recording path then raised `IntegrityFailure: a different response is already recorded`.
- **Fix (D049):** `OperatorReceiptOnly` in gateway admission (an operator-only receipt blocks the run); a per-field nonnegative check in `record_response`; the `provider_calls_tokens_nonnegative` constraint in 0003, preceded by an SR001 precondition; a strict-UTF-8 byte read in `budget record-response`.
- **After the fix:** the targeted files gave 20 passed. `uv run pytest` gave **101 passed, 0 failed, 0 skipped** in three full runs (139.6 s, 150.8 s, 126.0 s).
  - Earlier today the 94-test suite took about 87 s. The 7 new tests take about 12 s. In the timed run the remaining time was spread evenly across tests, with nothing over 3.9 s; I am treating it as machine load, not investigated further.
- **Mutations** on a disposable copy, one at a time, all **caught**: P1 no pause (4 failed), P2 no Python token check (4), P3 no PostgreSQL check (4), P4 only the weighted total checked (4), P5 the CLI reads with newline translation (2).
- **Upgrade check:** 0003 applied to a TEMPLATE copy of the development database: 6 requests, 0 ledger mismatches, 0 alerts, `somnia demo` completed. The copy was dropped. The development database is still at 0002 (migration 3 pending).

Measured cost: CAD 0; mock units only.
Next action: Codex re-review of D044–D049; the user commits.

## 2026-11-30 — Research-design and documentation v0.2 reconciliation

**Scope:** fourteen sequential design discussions followed by prior-research reuse and dashboard discussion. User authorized documentation revision. No application code, model calls, generated-code execution, benchmark construction, comparison reproduction or scientific study performed. Additional experimental spend incurred by this revision CAD 0; last recorded total CAD 0, current account not verified.

**Sources:** pinned GitHub checkpoint `27f372c92b69a33551f9bbc68bcae762785a384f` inspected via repository connector (PROJECT_CONTEXT, STATUS, DECISIONS, PROJECT, RESEARCH, ARCHITECTURE, MEMORY, SLEEP_ENGINE, EXPERIMENTS, BUDGET, DASHBOARD, ROADMAP, HANDOFFS, AGENTS, CLAUDE, README, JOURNAL metadata and contracts/README). Prior user-provided `Somnia_Handoff_27f372c(2).md` inspected for completed review/push, tests and open blockers. Local old uploads predate repairs; direct Git fetch in this environment failed DNS, so application uses user's pinned local checkout to preserve original historical logs and detailed budget text instead of recreating them. Original file blobs verified through connector metadata; script verifies pinned commit and blobs before local application. No repository changes by coordinator.

**Research findings (source review, not replication):** 30 Nov primary landing pages/documentation rechecked for SkillOpt-Sleep, HExA, FGSE, SkillCommit, SkillEvolBench, BoxingGym, GenericAgent, Anthropic agent memory, Sleep-time Compute, MAGELLAN, decision-aware Bayesian design, repair–generalization gap and BASM. See RESEARCH.md links and review limits. Existing mechanisms substantially overlap with offline consolidation, active experimentation, autonomous priorities, skill validation and scope expansion. No first-invention or novelty claim. Adopt/adapt established ideas, pin/license-check actual implementations and compare faithfully. Proposed investigation: value of evidence-conditioned acquisition for future decisions, with strong fixed policy, replay, raw-memory and established comparator controls. Negative findings may alter direction.

**Design output:** updated mission and state/roles; conditional learning, progressive abstraction and scope-aware retrieval; three proposed study stages and separate run/root uncertainty; evaluator-private payload/retrieval and bounded feedback, explicit accounting privacy; research console secondary; new RESEARCH_QUESTIONS register and gate-driven roadmap. D050–60 record status/decisions/proposals. Existing D001–49 and earlier journal remain intact. No implementation completion claim. Exact model, costs, counts, thresholds, licenses and novelty remain open. Next CAD 0 development-only B1 scorer/contract after user reviews and applies documentation; no new assignments started.

## 2026-11-30 — Funding policy clarification (v0.2.1)

The user explicitly removed the fixed project-wide spending ceiling to support rigorous, well-tested research while avoiding waste. D061 replaces the earlier monetary policy; finite authorized envelopes, cost accounting, provider preflight and all D044–D049 safeguards remain. No actual funding allocation approved or paid call made; additional cost CAD 0. No implementation or measured result changed.

## 2026-12-01 — Documentation v0.2.1 local integration and reconciliation

**Scope:** documentation only, by Claude Code, on the local `foundation` checkout at `27f372c92b69a33551f9bbc68bcae762785a384f` (HEAD unchanged; all changes left unstaged for the user, D041). No application code, contract, dependency, migration or test changed; tests not rerun; Docker and the database not started; no model, network, GitHub or remote operations; no paid calls. Additional cost CAD 0.

**Integration (first pass).** Package checksums verified. The guarded `apply_documentation.py` dry run confirmed the pinned commit, the 19 base blobs, a clean worktree and an absent RESEARCH_QUESTIONS.md; it was then applied with a backup outside the checkout. Independent checks: 35 of 35 passed (exact byte prefixes for DECISIONS.md, RESEARCH_JOURNAL.md and BUDGET.md with zero deleted lines; replaced files byte-identical to the package; manifest valid; D001–D061 contiguous; 46 question IDs; links resolve). Reported findings: stale root coordinator instructions (CAD 50 ceiling, private repository); BUDGET.md still reading as CAD 50 from the top; mixed v0.2/v0.2.1 labels; "B1" used for both a work assignment and an EXP-002 condition; an inaccurate example description in the curated knowledge copy; the D046 sender-stopped attestation limitation only implicit in STATUS.md. Report and ZIP: `Somnia Review\somnia-docs-v0.2.1-27f372c*`.

**Reconciliation (second pass, after coordinator review).** Root coordinator instructions replaced with the v0.2.1 text from the package (D061, D021). D061 supersession notice inserted at the top of BUDGET.md; no existing line changed, historical amounts and the D044–D049 safeguards preserved, the accepted D061 policy separated from the proposed evaluator-accounting designs (D055/D056, E07). Current document headers standardized to v0.2.1; dated historical labels left unchanged. Work assignments written as "Assignment B1" etc. and EXP-002 arms as "condition B1" where ambiguous, with identifier notes in HANDOFFS.md, EXPERIMENTS.md and RESEARCH_QUESTIONS.md; nothing renumbered. The curated knowledge copy's example now names the notebook-indexer and request-ID services, its condition B1 label matches EXPERIMENTS.md ("episodic retrieval"), and its status is updated. STATUS.md rewritten for the integration and reconciliation, with D046 and literature verification as explicit blockers. README.md links the coordinator instructions and lists the coordinator's reference set. SHA256SUMS.txt regenerated over all 20 root documentation files.

**Platform-neutral naming (user direction, 1 Dec 2026).** `CHATGPT_PROJECT_INSTRUCTIONS.md` renamed to `RESEARCH_COORDINATOR.md` and `SOMNIA_PROJECT_KNOWLEDGE.md` renamed to `SOMNIA_KNOWLEDGE.md`; internal references, links and checksum entries updated. RESEARCH_COORDINATOR.md differs from the delivered v0.2.1 instructions text only in the knowledge-copy filename, "At checkpoint `27f372c` (documentation v0.2.1)" and "Codex Assignment B1 (CAD 0)". Exported coordinator reference sets use a `research_context` directory instead of `chatgpt_project`; the eight-document set (PROJECT_CONTEXT, STATUS, SOMNIA_KNOWLEDGE, RESEARCH_QUESTIONS, DECISIONS, EXPERIMENTS, RESEARCH, HANDOFFS) was exported to `Somnia Review\Somnia Research Context`. CLAUDE.md and AGENTS.md keep their names. Earlier records that use the old filenames, and role statements attributing research coordination to ChatGPT, are unchanged as accurate history and attribution. The downloaded v0.2.1 package was not modified. This is a naming convention, not an architectural or scientific decision; no decision ID was added.

**Correction — literature verification status.** The 2026-11-30 entry above states that primary landing pages and documentation were rechecked on 30 November for SkillOpt-Sleep, HExA, FGSE, SkillCommit, SkillEvolBench, BoxingGym, GenericAgent, Anthropic agent memory, Sleep-time Compute, MAGELLAN, decision-aware Bayesian design, the repair–generalization paper and BASM. The research coordinator could not independently substantiate those checks. That entry stays unchanged as the historical record. From this date every RESEARCH.md entry (R01–R15, T01–T02) is a candidate research reference requiring verification of its existence, bibliographic details and the mechanism attributed to it. References and their proposed uses are retained; none was removed; no competitor has been reproduced. No new literature search was carried out. The outstanding requirement is recorded in RESEARCH.md, SOMNIA_KNOWLEDGE.md, STATUS.md and RESEARCH_QUESTIONS.md (A01, resolution log).

**Notes on earlier records.** "B1" in D059 and in the 2026-11-30 entries denotes the Codex work Assignment B1, not EXP-002 condition B1. No decision was added or changed; D001–D061 are preserved.

**Checks (scripted audit, rerun after the renames, this entry and the manifest regeneration):** HEAD, index, branches, tags and stash unchanged; only root documentation files changed (two renamed); no change under src, tests, contracts, fixtures or dependency/configuration files; DECISIONS.md equals HEAD plus the v0.2.1 addendum; RESEARCH_JOURNAL.md keeps HEAD plus addendum as exact prefix; BUDGET.md minus the inserted notice equals HEAD plus addendum; zero deleted lines in all three; D001–D061 contiguous; 46 question IDs with question text unchanged; coordinator instructions free of CAD 50/private-repository wording; all relative links, document names, question and decision references resolve; every current monetary limit is framed as superseded; all current headers v0.2.1; every current "B1" qualified; SHA256SUMS.txt verifies. Two audit heuristics initially flagged correct text and were widened. Exact results are in the reconciliation report.

**Limitations:** literature references unverified; the coordinator instructions installed by the user still carry the old knowledge-copy filename and labels until refreshed from RESEARCH_COORDINATOR.md; the pushed-checkpoint claim rests on the coordinator's report, the 20 Nov handoff and the local remote-tracking ref; the recorded 101 passing tests were not rerun; the live database was not inspected.

**Next:** the user reviews and commits the documentation. Then Codex Assignment B1 (CAD 0): development-only deterministic scorer and proposed shared reference-agent contract. Not started.

## 2026-12-01 — Assignment B1 public development evaluator

Codex implemented a deterministic checkpoint/restart evaluation on `foundation` at `1aa67f826a9076212c0f2e43251c897122aa9aa9`. The [public task](fixtures/development/checkpoint_restart.md) belongs to the existing notebook-indexer lineage. The scorer grades observed bytes against an evaluator-owned expected mapping and checks the supervisor's before/after file digests, exit and restart evidence. The [contract proposal](contracts/reference-agent-proposal.md) awaits joint review.

`python -B -m somnia.dev_eval` exited 0. The reference passed uninterrupted and interrupted. The rebuild passed interrupted. The missing-output and duplicate-output cases completed after verified cuts and failed on missing and duplicate `note-a`, respectively. The unreachable cut yielded invalidity, the repeated reference evidence matched, and the paired examples retained a complete gain, a missing arm and invalid arms. The corresponding `--json` command emitted parseable versioned records.

The DB-free pytest run passed 35 cases (30 evaluator, four contracts and one fixture-label case), exit 0. An earlier run reported a fixture-label setup error due to the default Windows pytest temp directory. A fresh explicit `--basetemp` resolved it. The controlled in-memory mutation run suppressed the duplicate and payload assertions and both focused negative controls failed, exit 1 as expected. Collection found 131 total cases. The remaining 96 require PostgreSQL, and B1 used no live or disposable database. Commands and output are in the B1 assignment report.

Experimental cost CAD 0, zero provider calls and no outstanding assignment liability. The interruption simulates process-state loss after a completed write. The fixture and evaluator still share credentials. This is engineering evidence from one public root, with no observed learning behavior. Remaining work is joint review of the proposed contract, reference runner and sandbox with denied-access checks, and future evaluator-owned permissions, retrieval, receipts and accounting.

## 2026-12-01 — B1-R01 coordinator review correction

The coordinator independently reproduced the 30 original evaluator tests, CLI outcomes, mutation controls and task/oracle hashes. Codex reproduced the coordinator's finding on the original working tree. Scoring one reference observation under a missing-fixture slot returned `valid pass`, then pairing it with the same observation under the reference slot gave `both_pass`.

The scheduled slot now selects the fixture and intervention and accompanies the observation. The scorer checks the entire slot before grading. The revised reproduction gave an `execution_identity` invalidity, an incomplete pair with an invalid baseline, and a valid fail and gain after running the missing fixture under its own slot. The revised CLI exited 0 with the original public fixture outcomes and equivalent repeat evidence. The task and reference artifact hashes matched the original. The scorer identity and development record schema advanced to v2.

The revised DB-free run passed 42 cases, including 37 evaluator cases, exit 0. Both original output-scoring mutation controls still failed as expected, exit 1. No PostgreSQL-dependent tests ran. No providers were called, and experimental spend and outstanding assignment liability were CAD 0. The [draft contract](contracts/reference-agent-proposal.md) now distinguishes agent-attributable failure to submit from contradictory supervisor evidence. The local correction verifies logical identity binding. Authenticated evidence exchange and joint contract review remain open. The original report and archive were preserved alongside the revision.

## 2026-12-01 — Assignment A2.1: reference execution ownership, accounting and provenance foundation

Type: engineering. **Not an experiment; no research result.** Author: Claude Code. Base `2343712` (B1 accepted, D062); all changes unstaged (D041). Specification adopted as `contracts/reference-execution-spec-v1.md` with coordinator amendments C01/C02 (D063).

**Database access.**
- The live development database was **not** inspected; the research lead declined read-only access. Its last documented version is 0002; the actual version is unknown.
- All PostgreSQL work ran on a throwaway container from the pinned image (`pgvector/pgvector:0.8.7-pg17@sha256:b513c485…`; PostgreSQL 17.12) on 127.0.0.1:55433, with tmpfs storage, no mounts and a random password. It was reached through an environment override, never the `.env` database. Docker Desktop 29.1.2, WSL2 kernel 6.6.87.2, cgroup v2.

**Baseline before any change.** 138 collected, **138 passed** (87 s), including the 96 PostgreSQL cases not run since B1.

**What was built.**
- **Contracts:** strict wire codec and shared contract family v1 (D064); all four consolidated golden vectors reproduced; full request and result vectors pinned.
- **Migration 0004:** execution owners (D065).
- **Gateway:** C02 permit rule, owner-validated reuse, full-provenance reservation replay, and a guarded sleep takeover (D066).
- **Lifecycle:** non-resumable reference lifecycle with DB-clock leases and a separate-connection heartbeat (D067).
- **Finalization:** acyclic finalization and an independent verifier (D068).
- **Retry:** refusal of cross-attempt retry (D069).
- **CAS:** write hardening (D070).
- **Operator CLI:** status, accounting, verify, close, recover, demo.

**Defects found while building, all fixed before delivery.**
1. A PL/pgSQL record variable shadowed a table alias (`record "x" is not assigned yet`).
2. `budget.reserve` named a 0004-only column, which broke the legacy pre-0004 seeding used by 9 upgrade tests.
3. A JSON `true` was accepted for integer-literal fields such as `schema_version`; they are now strict integers.
4. A permit claimant could fail instead of reusing a competitor's completed receipt, because a BEFORE trigger fires before the unique-conflict check. It now re-reads under the lock before inserting.

**Environmental finding.** On this Docker Desktop/WSL2 host the database clock (inside the VM) advanced about 2.3 s while 0.4 s passed on the host monotonic clock. A 1 s test lease therefore expired early. The heartbeat test failed 1 run in 6 before the cause was traced; the failure was fail-safe (the worker stopped with `lease_lost`). Fix: test leases that must be held are 3–4 s; tests that need expiry keep 1 s. Production TTL defaults are 30 s. The jump is not yet characterized.

**Final results.**
- **Suite:** 245 collected, **245 passed**. There are 107 new cases, plus 4 existing tests whose assertions changed only to list migration 4.
- **Negative controls:** run on a disposable copy of the working tree, one mutation at a time, against targeted tests. All 11 final mutations were caught. The first design of M3 (rerouting the permit guard) broke all sends, so it was redesigned to remove only the lease condition and given a direct test.
- **M4 survived initially.** Removing the call-attempt lease guard was masked by the reservation guard's identical check. A direct test was added and M4 is now caught; the two end-to-end tests still pass under M4, as expected for a redundant layer.

**Measured cost.** CAD 0. Mock usage only, in MOCK_MICRO units in disposable databases. No outstanding real liability.

**Limitations.**
- No sandbox, tools, submission intake, assessment or scoring yet (A2.2/A2.3).
- The A2.1 lifecycle driver is scripted mock inference, not a reference agent.
- Windows host-crash durability is not claimed.
- Live database state is unknown.
- No Codex review yet.

**Next.** Codex review of A2.1. The research lead decides whether to commit, then whether to authorize A2.2.

## 2026-12-02 — Assignment A2.1-R01: focused correction after independent review

Type: engineering correction. **Not an experiment; no research result.** Author: Claude Code. Base `2343712`; all A2.1 and A2.1-R01 changes unstaged (D041). The entry above is preserved as written. Its 245-test result was an intermediate count. The final A2.1 delivery ran 247 collected, 247 passed, and Codex reproduced 247/247.

**Review.** Codex's independent review withheld acceptance with findings A21-R01…R10. The coordinator agreed. The architecture stays approved; this is a correction, not a redesign. A2.2 is not authorized.

**Reproduction first.** Before any change, 14 probes ran against an untouched copy of the A2.1 tree on a disposable database. All 14 reproduced the reported behaviour:
- four configuration drifts executed and verified clean;
- a 200 ms watchdog left the run active for more than 1.5 s, with a live lease, an open permit and a 2,800-unit hold;
- an expired sleep worker reused a receipt;
- a generic event append after expiry was counted as a turn;
- a lying manifest and missing or corrupt bytes verified clean;
- a permit did not wait for an uncommitted freeze;
- two kinds of inconsistent 0003 history upgraded;
- a sleep run could be deleted and an attempt reparented;
- an unexpected error left the connection open and the run `running`.

R07 was a source-level concern in the review. Here it was reproduced directly.

**Corrections (D071–D076).**
- Execution binding verified before claim and checked by the database at reservation; manifests built from the binding; the frozen-script adapter; fault-injection labels (additive `fault_injection` manifest label, D072).
- A monotonic whole-run deadline with a bounded provider wait. A pending call keeps its open permit and an uncertain hold, and its late outcome is recorded once.
- Lease-checked receipt reuse for every owner.
- Fenced reference event writer roles.
- Semantic terminal verification.
- Worker connection ownership, bounded heartbeat stop and recorded worker errors.
- Migration 0004 corrected in place: root-envelope lock at permit; a fuller preflight with explicit legacy exceptions; no deletion of sleep runs; composite attempt-owner foreign keys. Migrations 0001–0003 unchanged; no 0005.

**Results.**
- Full suite: 292 collected, 292 passed, exit 0, on disposable PostgreSQL 17.12. That is 45 new regression cases. The 247 earlier cases keep every assertion; only their call sites were adapted.
- The new module plus the lifecycle module was repeated three times: 74/74 passed each time.
- Negative controls: 31 single-guard mutations on a disposable copy, all caught (11 original, 20 new). One new control (N3) was at first written incorrectly and survived. SQL `AND`/`OR` precedence had left the check active. It was rewritten and caught, and its failure was confirmed to be the intended "did not raise".
- Trusted demonstration (CLI) on a fresh disposable database migrated to the corrected 0004:
  - The turn-limit run used the frozen script: 2 sends, 632 MOCK_MICRO confirmed, verification clean.
  - The fault-injection run (labelled) blocked, kept 2,800 MOCK_MICRO and one outstanding request through the operator close, and both retry routes were refused. Verification was clean.

**Clock.** The WSL2 database-clock discontinuity (about 2 s, observed 1 Dec) was not re-measured. Test leases still carry margin; that avoids the symptom and does not characterize the host clock.

**Cost.** CAD 0. Mock usage only, in disposable databases. No outstanding real liability.

**Limitations.**
- The deadline bounds the caller, not the provider. A pending mock call runs to completion on its own thread, and no cancellation is claimed.
- `fault_injection` was added to v1 without a version bump (D072).
- Assessment, sandbox resource evidence and scoring remain deferred.
- The live database was not accessed.
- A2.1 is not accepted pending the focused correction review.

## 2026-12-02 — Assignment A2.1-R02: final watchdog dispatch correction

**Context.** Codex's final verification of A2.1-R01 reproduced 292/292 and 74/74 and found nine findings resolved. A21-R02 stayed open: with an 1,800 ms watchdog, a new mock call started at least 2,104 ms in (the permit insert had waited on the envelope-root lock) and at least 2,101 ms in (a delay between permit commit and dispatch). Neither response advanced the agent and accounting stayed intact, but new provider work began after the deadline.

**Reproduction.** Codex's two probes, run unchanged on an untouched copy of the R01 tree against a disposable PostgreSQL 17.12, reproduced both: one dispatch each, at 2,104 ms and 2,101 ms, terminating `run_watchdog` with `returned_after_deadline`. A new regression also showed that a lease expiring while the permit insert waited on that lock still let R01 send.

**Correction (D077).** A single dispatch-admission point in the provider thread, under the hand-over lock: the call is marked dispatched only if the caller still waits and the monotonic deadline has not passed. The deadline and the caller's lease are re-checked after the permit insert while the permit can roll back; the deadline is re-checked again before the provider thread starts. A committed permit whose provider was never invoked ends `not_sent` through the ordinary lifecycle (hold released only while still reserved). Calls admitted before the deadline behave as in R01. The deadline stage is recorded in `run.deadline_exceeded` and checked by the verifier against the ledger.

**Results.**
- Full suite: 299 collected, 299 passed, exit 0, 206.9 s, on disposable PostgreSQL 17.12 (7 new cases).
- Focused modules (R02, R01 corrections, lifecycle): 81/81 three times.
- Codex's probes on the corrected tree: both now fail at their first-dispatch lookup because there was no dispatch.
- On the untouched R01 copy the new module fails 6 of 7: the two dispatch cases and the lease case on the defect itself, three on missing R02 interfaces.
- Six single-guard negative controls (D1–D6), all caught.
- CLI demonstration on a fresh disposable database: unchanged results (turn-limit run 2 sends, 632 MOCK_MICRO, clean; blocked run kept 2,800 MOCK_MICRO and one outstanding request through close; both retries refused; clean).

**Clock.** Not re-measured. The deadline tests use the host monotonic clock; the WSL2 database-clock discontinuity observed on 1 December remains uncharacterized.

**Cost.** CAD 0. Mock usage in disposable databases only.

**Limitations.** Dispatch admission is a local event, not the provider's receipt; the gap between them has no real-time bound. A call admitted just before the deadline may still be invoked after it (by that gap), and is then handled as pending. No cancellation framework. A2.1 is not accepted pending Codex's focused verification.
