# Somnia — current status
A2.1 reviewed (acceptance withheld); A2.1-R01 verified except A21-R02; dispatch correction A2.1-R02 delivered, pending focused review | 2 December 2026 | base `23437125f4cf24cc929f5d61b45bec225a2e293f` (unstaged changes)

## Outcome
**Assignment B1 is complete.** The public checkpoint/restart development evaluator and its B1-R01 identity-binding correction were reviewed, accepted, committed and pushed by the research lead at `2343712` (D062). The joint Claude/Codex contract review produced a consolidated resolution, adopted as `contracts/reference-execution-spec-v1.md` with coordinator amendments C01 and C02 (D063).

**Assignment A2.1 (Claude Code) is implemented in the working tree; Codex's independent review withheld acceptance (A21-R01…R10). Codex's verification of correction A2.1-R01 found nine findings resolved and A21-R02 still open (a new mock call could start after the deadline when permit acquisition waited or dispatch was delayed). The final dispatch correction A2.1-R02 is delivered for focused review. A2.1 is not accepted. Nothing is committed.** It covers:
- the shared reference-execution contracts and strict wire codec (D064), with all golden vectors reproduced;
- migration 0004 execution owners (D065);
- the C02 send-permit rule and owner-validated reuse (D066);
- the non-resumable reference lifecycle with database-clock leases and a heartbeat (D067);
- acyclic provenance finalization and independent verification (D068);
- refusal of cross-attempt retries (D069);
- CAS write hardening (D070);
- A2.1-R02 dispatch correction (D077): no new provider work starts after the whole-run deadline. The deadline and the caller's authorization are re-checked at the final permit-grant boundary (the permit rolls back), again before the provider thread starts (a committed permit ends `not_sent`), and inside the provider thread at a single dispatch-admission point. A call admitted before the deadline keeps the R01 behaviour (uncertain hold, open permit, late outcome recorded once, no agent advance). The verifier checks the recorded deadline stage against the ledger.
- A2.1-R01 corrections (D071–D076): execution binding verified before claim, a whole-run deadline that bounds pending calls, lease-checked receipt reuse for every owner, fenced reference event writers, semantic terminal verification, worker resource cleanup and error states, and migration 0004 corrected in place (freeze/permit lock, fuller preflight, lifetime ownership).

**Evidence.** A trusted CAD 0 demonstration admitted a development/mock request, ran two bounded mock-inference turns through the existing gateway and ledger, and finalized `task_failed/turn_limit` with zero verification problems. A second run blocked on an unknown provider outcome, kept its liability, and was closed by an operator without any resend.

**Tests.** The final A2.1 delivery ran **247 collected, 247 passed** on disposable PostgreSQL 17.12 (an intermediate record said 245; two direct guard tests were added before delivery). Codex reproduced 247/247 and twelve probes showing defects. After A2.1-R01: **292 collected, 292 passed** (exit 0; 45 new regression cases). The 247 earlier cases keep every assertion; only their call sites changed where the corrected API now requires a verified binding or the frozen-script adapter. Negative controls on a disposable copy, one guard removed at a time: all 11 original A2.1 controls and all 20 new controls (N1–N20) were caught. N3 was first written incorrectly (SQL operator precedence left the check active) and survived; it was corrected and then caught. Codex's verification of R01 reproduced 292/292 and 74/74 and two post-deadline dispatches (2,104 ms and 2,101 ms into an 1,800 ms watchdog). After A2.1-R02: **299 collected, 299 passed** (exit 0, 206.9 s; 7 new cases); the focused modules passed 81/81 three times; Codex's two probes now find zero dispatches; six dispatch-boundary negative controls (D1–D6) were all caught.

**Experimental cost:** CAD 0. No provider, embedding or network model calls.

**Not yet done.** A2.1 has no sandbox, no tool loop, no submission intake, no assessment and no scoring. Those are A2.2 and A2.3. EXP-000 and every scientific result remain open. Mock runs are labelled `mock_model_development` and are engineering evidence only.

## Documentation integration and reconciliation (1 December 2026)
- **Integration.** The package's guarded `apply_documentation.py` verified HEAD `27f372c`, the 19 base file blobs and a clean worktree, ran a read-only dry run, then applied: 15 specifications replaced, RESEARCH_QUESTIONS.md added, append-only addenda added to DECISIONS.md (D050–D061), RESEARCH_JOURNAL.md and BUDGET.md with every previously committed byte preserved, and SHA256SUMS.txt regenerated. Originals were backed up outside the checkout. Report and review ZIP: `Somnia Review\somnia-docs-v0.2.1-27f372c*`.
- **Reconciliation.** root coordinator instructions replaced with the v0.2.1 text (D061 funding, D021 public repository) and, at the user's direction, renamed `CHATGPT_PROJECT_INSTRUCTIONS.md` → [RESEARCH_COORDINATOR.md](RESEARCH_COORDINATOR.md); a D061 supersession notice added at the top of BUDGET.md, with the historical text and D044–D049 safeguards unchanged; current version labels standardized to v0.2.1; work assignments written as "Assignment B1" etc. to separate them from EXP-002 conditions B0–B4; literature register reclassified as unverified candidate references (blocker below); the D046 attestation limitation made explicit (blocker below); the curated knowledge copy renamed `SOMNIA_PROJECT_KNOWLEDGE.md` → [SOMNIA_KNOWLEDGE.md](SOMNIA_KNOWLEDGE.md), with its example description and status corrected; the eight-document research context set exported to `Somnia Review\Somnia Research Context`; SHA256SUMS.txt regenerated over 20 documentation files. Report and review ZIP: `Somnia Review\somnia-docs-reconciliation-v0.2.1-27f372c*`.
- Documentation only: no application code, contract, dependency, migration or test changed; tests not rerun; Docker and the database not started; no model, network or paid calls. Cost CAD 0.

## Verified checkpoint and provenance
- Current base `23437125f4cf24cc929f5d61b45bec225a2e293f` (B1 accepted, D062); A2.1 changes are unstaged for the research lead (D041).
- **Database state, 1 Dec 2026:**
  - **Live development database:** NOT inspected. The research lead declined read-only access for A2.1. The last documented state is migration 0002, with 0003 tested only on disposable copies. Its actual version is unknown.
  - **Migration 0004:** applied only to disposable databases.
  - **Before any live upgrade (E09):** verify the database identity and version; take a consistent database-and-artifact backup; inspect outstanding requests and sender state; verify a restore into a separate disposable environment; rehearse the migration; and obtain separate research-lead authorization.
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
| Reference execution (A2.1 + A2.1-R01 + A2.1-R02, unstaged, not accepted) | Execution binding verified before claim; whole-run deadline with a dispatch-admission boundary (A2.1-R02); fenced event writers; semantic verifier (A2.1-R01). Strict wire codec and shared contract family v1. Execution owners and reference runs (migration 0004). Owner-bound ledger and C02 permit rule. Non-resumable lifecycle: DB-clock leases, separate-connection heartbeat, blocked state, operator close, recovery. Acyclic finalization and verifier. Owner accounting view. `somnia reference` operator commands. Development/mock/MOCK_MICRO only; no sandbox. |

The B1 evaluator runs locally authored public fixtures. A2.1 adds reference-execution infrastructure with a scripted mock lifecycle driver, not a reference agent. A real provider adapter, semantic embedding, generated-code executor, reference agent, independent promotion gate, API/dashboard and sealed evaluation remain open. The reported 101 pre-B1 tests and the new B1 checks measure engineering behavior. Scientific learning remains unmeasured. Mechanisms in EXPERIMENTS.md, SLEEP_ENGINE.md, MEMORY.md and ARCHITECTURE.md beyond this table are proposals.

## Open blockers, ordered by next milestone
| Blocker | Owner / resolution |
|---|---|
| Reference agent/scorer contract | Adopted (D063); A2.1 subset implemented; review withheld acceptance; A2.1-R01 verified except A21-R02; A2.1-R02 pending focused review. Assessment messages (A2.2) and evaluator records (A2.3/B2) remain |
| Objective task/oracle integration | Public B1 fixtures and paired records implemented. Real runner and private evaluator integration remain open |
| Generated-code execution isolation | Not started: A2.1 has no sandbox. Next is the A2.2 host probe on Docker Desktop/WSL2: quota, mounts, network, cleanup. Then Codex review |
| Private evaluation retrieval, logs and provider gateway | Joint interface work, Codex owns evaluator; no full task/prompt leakage to learner ledger |
| Independent digest/receipt trust and bounded gate feedback | Evaluator-owned manifest/receipt channel; contract change and validation required |
| Real API access, exact model, billing bounds and authorization | Coordinator/user BUDGET preflight and an explicitly authorized finite allocation (D061); no paid calls until passed |
| Lease heartbeat, bounded stage retries and request recovery | Reference runs: heartbeat on a separate connection plus DB-clock leases (A2.1). Sleep runs: still heartbeat only between stages. Bounded stage retries: not built. Operator retry workflow for operator-only receipts (D049): not built, so such runs stay paused or blocked. Cross-attempt technical retry: refused (D069), deferred to A2.3 |
| Retry while a send permit is still open (D046) | A request whose sender holds an open send permit can be retried without a response only via `somnia budget abandon-request` with provider-side evidence **and** an operator `--sender-stopped` attestation that the sender can no longer send. The database cannot verify that attestation, so there is no fully automatic retry after a sender stalls mid-send; removing this needs provider-side idempotency. Claude Code + Codex |
| Run manifests lack commit, dirty-tree, lock hashes | Reference-run manifests record commit, dirty flag and dirty-tree digest, lock digest, Python version and platform (A2.1). Sleep-run reports still lack them. Image and sandbox identity are needed with A2.2 |
| Separate roles/credentials (local dev currently superuser) | Claude Code + Codex; test separation |
| Literature references unverified | Coordinator (Codex for comparator code/licence): the 30 Nov source rechecks could not be substantiated, so every RESEARCH.md entry is a candidate reference requiring verification before it is cited, used to claim overlap or chosen as a comparator (RESEARCH_QUESTIONS.md A01) |
| Comparator reproduction/license, actual difficulty/sample size/utility | Codex and coordinator; source verification first, then pilot and source audit |

| Host clock on Docker Desktop/WSL2 | Observed 1 Dec 2026: the database clock jumped about 2 s ahead of host time within 0.4 s. A 1 s test lease therefore expired early, which failed safe as `lease_lost`. Lease TTLs must leave margin above such jumps (production default 30 s). Longer test leases avoid the symptom; they do not characterize the host clock, which remains uncharacterized (not re-measured in A2.1-R01 or A2.1-R02; the R02 deadline tests use the host monotonic clock, not the database clock) |

## Next gate
Codex conducts a focused verification of the A2.1-R02 dispatch correction (the remaining finding A21-R02), using `Somnia Review\somnia-claude-a2-1-2343712-r02-report.md` and its review ZIP. A2.1 is accepted only after that review; the research lead then decides whether to commit. A2.2 (mock reference-agent loop, sandbox supervisor, program execution and assessment) needs separate authorization after that review. No live database migration without the E09 gate.
