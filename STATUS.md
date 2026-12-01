# Somnia — current status
Documentation v0.2.1 committed | 1 December 2026 | Assignment B1 base `1aa67f826a9076212c0f2e43251c897122aa9aa9`

## Outcome
The research lead committed and pushed documentation v0.2.1 at `1aa67f8`. Codex independently checked that local `foundation` and `origin/foundation` point to that commit and began Assignment B1 with a clean checkout.

Assignment B1 implemented the [public checkpoint/restart task](fixtures/development/checkpoint_restart.md), trusted fixture execution and deterministic scoring, and scheduled paired records that retain missing and invalid arms. The interrupted reference and rebuild fixtures passed. The missing-output and duplicate-output fixtures failed on their expected assertions. An unreachable cut produced an invalid result. Two deliberate test mutations (suppressed duplicate and payload assertions in the same process) were caught. The DB-free run passed 35 tests including 30 new evaluator cases. The remaining 96 collected cases require PostgreSQL and were not executed. B1 cost CAD 0 and is pending coordinator and research-lead review.

The coordinator reproduced the original fixture evidence and identified B1-R01, which allowed an execution to be attributed to two planned arms. The correction binds the fixture and full scheduled identity at execution admission and records both identities before scoring. A mismatched arm is invalid, and a pair containing it stays incomplete. Separate scheduled runs still pair normally. The revised DB-free run passed 42 cases, including 37 evaluator cases. Revised artifacts are ready for final review. The binding applies inside the trusted evaluator. Authenticated evidence exchange remains open.

The learning engine remains mock-only. B1 establishes public fixture behavior and supplies a [runner and evaluator contract proposal](contracts/reference-agent-proposal.md) for joint review. EXP-000 and all scientific learning results remain open.

## Documentation integration and reconciliation (1 December 2026)
- **Integration.** The package's guarded `apply_documentation.py` verified HEAD `27f372c`, the 19 base file blobs and a clean worktree, ran a read-only dry run, then applied: 15 specifications replaced, RESEARCH_QUESTIONS.md added, append-only addenda added to DECISIONS.md (D050–D061), RESEARCH_JOURNAL.md and BUDGET.md with every previously committed byte preserved, and SHA256SUMS.txt regenerated. Originals were backed up outside the checkout. Report and review ZIP: `Somnia Review\somnia-docs-v0.2.1-27f372c*`.
- **Reconciliation.** root coordinator instructions replaced with the v0.2.1 text (D061 funding, D021 public repository) and, at the user's direction, renamed `CHATGPT_PROJECT_INSTRUCTIONS.md` → [RESEARCH_COORDINATOR.md](RESEARCH_COORDINATOR.md); a D061 supersession notice added at the top of BUDGET.md, with the historical text and D044–D049 safeguards unchanged; current version labels standardized to v0.2.1; work assignments written as "Assignment B1" etc. to separate them from EXP-002 conditions B0–B4; literature register reclassified as unverified candidate references (blocker below); the D046 attestation limitation made explicit (blocker below); the curated knowledge copy renamed `SOMNIA_PROJECT_KNOWLEDGE.md` → [SOMNIA_KNOWLEDGE.md](SOMNIA_KNOWLEDGE.md), with its example description and status corrected; the eight-document research context set exported to `Somnia Review\Somnia Research Context`; SHA256SUMS.txt regenerated over 20 documentation files. Report and review ZIP: `Somnia Review\somnia-docs-reconciliation-v0.2.1-27f372c*`.
- Documentation only: no application code, contract, dependency, migration or test changed; tests not rerun; Docker and the database not started; no model, network or paid calls. Cost CAD 0.

## Verified checkpoint and provenance
- Application checkpoint `27f372c92b69a33551f9bbc68bcae762785a384f` (Fix provider request recovery and billing reconciliation), parent `5ac29ee`. The next commit, `1aa67f8`, changed documentation only. The coordinator reported identifying the application checkpoint through a GitHub connector on 30 November 2026, and the 20 Nov handoff/terminal record confirms the review, commit and push.
- [Historical STATUS.md at the pinned checkpoint](https://github.com/Youssef-Boussabah/Somnia/blob/27f372c92b69a33551f9bbc68bcae762785a384f/STATUS.md) (locally: `git show 27f372c:STATUS.md`) and append-only DECISIONS.md/RESEARCH_JOURNAL.md preserve full engineering history. The local 20 Nov `Somnia_Handoff_27f372c(2).md` records post-review facts.
- Recorded test evidence: Claude reported 101 passed, 0 failed, 0 skipped on full PostgreSQL runs and from extracted review ZIP. Focused tests went from 9 failures before fixes to 20 passes after; five deliberate mutations caught; disposable DB copy migrated with six requests backfilled, zero ledger mismatches/alerts. Codex checked ZIP digest and exercised D049 paths with a database test double; it did not independently rerun pinned PostgreSQL suite. These are reported engineering checks, not research results, and were not rerun during the documentation tasks.
- Last documented real experimental model spending CAD 0. Under D061 there is no standing project-wide ceiling and no funding allocation has been approved; no provider account balances or API access verified. Last recorded development DB migration 0002; 0003_request_lifecycle tested on disposable copy. The live database was not inspected; verify current migration and backup before live migration; do not assume it was applied.

## Implemented at pinned checkpoint
| Component | Status |
|---|---|
| Environment | CPython 3.13.14, uv lock, psycopg 3.3.9, pydantic 2.14.3, pytest 9.2.0, jsonschema 4.26.0 dev; PostgreSQL 17.12 + pgvector 0.8.7 pinned image, localhost:5433 |
| Storage | Ordered evidence, immutable candidates, gate records, activation/rollback, snapshots, hash/provenance, forward-only migrations 0001–0003 in source |
| Mock sleep path | Synthetic record → snapshot → consolidate → scenarios → rehearse → extract → gate → activate/report; no generated code executed |
| Retrieval | Domain/required/exclusion tags then exact feature-hash similarity, `mock-hash-v1` (64 dims; not semantic), limited packing; learner-side logging |
| Export/contracts | `SkillSetExport` v2, `GateRequest` v2; `GateVerdict` v1. Offline verification needs independently trusted digest; mock gates cannot qualify for scientific use |
| Durability | Transactional CAD/MOCK separation, reservations, fenced leases, idempotent operations; D032 exact baseline activation, stale validation, D042 operation-kind replay |
| Request lifecycle | D044–49: billing != completion; no resend after reconciliation alone; residual holds, request locking, send permits, late-response evidence, operator-only receipt pauses, invalid usage rejected, exact response bytes preserved |
| Budget envelopes | Operator-created envelopes with explicit limits (`CAD_MICRO` or `MOCK_MICRO`); no built-in CAD amount; last documented state (20 Nov): no CAD envelope created, live database not inspected since |
| Reports | CLI and report schema version 2, budget alerts/unresolved requests; not typed dashboard API |

The B1 evaluator runs locally authored public fixtures. A real provider adapter, semantic embedding, generated-code executor, reference agent, independent promotion gate, API/dashboard and sealed evaluation remain open. The reported 101 pre-B1 tests and the new B1 checks measure engineering behavior. Scientific learning remains unmeasured. Mechanisms in EXPERIMENTS.md, SLEEP_ENGINE.md, MEMORY.md and ARCHITECTURE.md beyond this table are proposals.

## Open blockers, ordered by next milestone
| Blocker | Owner / resolution |
|---|---|
| Reference agent/scorer contract | B1 draft ready for Claude Code and coordinator joint review |
| Objective task/oracle integration | Public B1 fixtures and paired records implemented. Real runner and private evaluator integration remain open |
| Generated-code execution isolation | Claude Code sandbox + Codex review; adversarial containment tests |
| Private evaluation retrieval, logs and provider gateway | Joint interface work, Codex owns evaluator; no full task/prompt leakage to learner ledger |
| Independent digest/receipt trust and bounded gate feedback | Evaluator-owned manifest/receipt channel; contract change and validation required |
| Real API access, exact model, billing bounds and authorization | Coordinator/user BUDGET preflight and an explicitly authorized finite allocation (D061); no paid calls until passed |
| Lease heartbeat, bounded stage retries and request recovery | Claude Code + Codex; no auto resend on uncertain/operator-only receipt; operator retry workflow for operator-only receipts (D049) remains open, so such runs stay paused |
| Retry while a send permit is still open (D046) | A request whose sender holds an open send permit can be retried without a response only via `somnia budget abandon-request` with provider-side evidence **and** an operator `--sender-stopped` attestation that the sender can no longer send. The database cannot verify that attestation, so there is no fully automatic retry after a sender stalls mid-send; removing this needs provider-side idempotency. Claude Code + Codex |
| Run manifests lack commit, dirty-tree, lock hashes | Claude Code; required before scientific runs |
| Separate roles/credentials (local dev currently superuser) | Claude Code + Codex; test separation |
| Literature references unverified | Coordinator (Codex for comparator code/licence): the 30 Nov source rechecks could not be substantiated, so every RESEARCH.md entry is a candidate reference requiring verification before it is cited, used to claim overlap or chosen as a comparator (RESEARCH_QUESTIONS.md A01) |
| Comparator reproduction/license, actual difficulty/sample size/utility | Codex and coordinator; source verification first, then pilot and source audit |

## Next gate
Coordinator and research lead review B1's report and review ZIP in `Somnia Review`. Claude Code and the coordinator jointly review the draft interface before the separately scoped A2 runner, sandbox and manifest work. See HANDOFFS.md.
