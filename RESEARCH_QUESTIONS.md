# Somnia — open research questions and resolution register
v0.2.1 | 30 November 2026, reconciled 1 December 2026 | Live register; hypotheses are not answers

Purpose: preserve unresolved issues rather than hold documentation hostage to empirical uncertainty. IDs A/B/C match the design-review discussion; E questions capture engineering blockers and D questions refine diagnostics. Question IDs use two digits (B01, D01, E07); they are distinct from work assignments (Assignment B1, HANDOFFS.md), EXP-002 conditions (condition B1, EXPERIMENTS.md) and decision IDs (D001–D061). Status **design proposed** means a testable starting policy exists, not that research is solved. **Open** requires evidence. Close only with linked dated evidence, effect/limitations, owner, decision update if relevant. No final assessment leakage or new spend authorization. Review at milestone gates; keep negative/inconclusive results.

## A — Design review outcomes (all eight discussed)
| ID | Question | Current proposed resolution / remaining work | Owner / gate |
|---|---|---|---|
| A01 | Distinct contribution vs prior art? | Candidate references suggest strong overlap, but none is verified yet (correction 1 Dec 2026, RESEARCH.md); precise novelty open. Verify sources, then pin/audit/reproduce comparators and update claim; RQ B04/C03. | Coordinator + Codex, before claims |
| A02 | Trigger/terminate sleep? | Explicit experimental trigger; conditional stop/defer; compare timing later. | Claude, EXP-000; C06 |
| A03 | Prioritize learning? | Auditable ordinal heuristic, same eligible menu and fixed control; calibrate thresholds on dev. | Claude + Codex, B04 |
| A04 | Expand knowledge scope? | Preserve specifics; cross-instance replay and boundary tests. Evidence needed. | Claude, B05/B07 |
| A05 | Retrieve/trust/maintain? | Scope filter, unknown applicability, versioning/rollback, raw vs combined tests. | Claude, B06/B08/D03 |
| A06 | Experimental contract? | EXP-000/001/002 design, M3/M2 primary mechanism; freeze after pilot. | Codex, B09 |
| A07 | Independent evaluator communication? | Private scoring/retrieval/requests, bounded gate receipt, trusted export; not implemented. | Joint, E02–E08 |
| A08 | Roadmap/publication? | Gate-driven working days, transparent report and evidence-led publication. | Research lead/coordinator |

## B — Implementation and pilot questions
| ID | Open question / competing explanation | Resolution criterion | Owner / phase |
|---|---|---|---|
| B01 | Which target/optimizer model? Too weak vs ceiling vs cost. | Verified model access/prices/limits; same public dev tasks, tool/schema success, direct supplied-skill use, cost, variability; choose one before pilot, not favorable treatment delta. | Coordinator/user + Codex, EXP-000 |
| B02 | Appropriate difficulty and domains? | Dev baseline not floor/ceiling; reference solvable, independent roots, varied semantics, public contracts. | Codex, EXP-000 |
| B03 | Valid hypotheses/scenarios? | Reference/mutation/reachability/repeat checks; report invalid rate and cause; independent oracle. | Joint, EXP-000 |
| B04 | Does adaptive acquisition beat fixed/replay? | M3−M2 paired contrast with matched menu/allowance, actual usage/uncertainty; M2−M1 secondary. | Codex, EXP-001 |
| B05 | How much evidence to promote? | Predefined validation/retention/boundaries; calibrate repeat count, thresholds, query budget; measure later harm without using sealed results for tuning. | Codex, pilot |
| B06 | Raw vs distilled vs combined memory? | Matched context/online allowances, independent transfer and retrieval diagnostics; report losses and costs. | Codex, EXP-001 follow-up |
| B07 | Structural rehearsal/abstraction improves transfer? | Root-disjoint tasks and changed causal assumptions vs repeated practice; same resources. | Codex, mechanism follow-up |
| B08 | Does agent use correct knowledge? | Direct-injection and withdrawal on reserved dev tasks, trace and objective outcome; separate acquisition/retrieval/utilization. | Joint, EXP-000/pilot |
| B09 | Sample size, meaningful effect, learning-run variability? | Pilot cost/variance, root and run dependence, prespecified power/precision and analysis. If infeasible label exploratory. | Codex, before final freeze |
| B10 | Real cost of useful cycle? | Actual all-in CAD/usage, retries/invalids/validation included, high-cost pilot estimate and protected final allowance. | Coordinator + Codex, pilot |

## C — Long-term research (do not block feasibility)
| ID | Question | Possible resolving study |
|---|---|---|
| C01 | Accumulate improvement over many cycles without forgetting? | Prequential development streams with retention panels, frozen independent checkpoints; compare fixed memory and continual methods |
| C02 | Discover unencountered weaknesses? | Reserved underassessed capabilities, rare cases and decoys; compare exploratory and failure-driven policies |
| C03 | Learn how to learn? | Fixed vs adapted priority/stop policies on independent runs, credit assignment, untouched streams |
| C04 | Cross-model transfer? | Same learned artifact with different calibrated model/harness; separate transfer vs utilization |
| C05 | Learn retain/forget/revalidate? | Utility-aware vs age/frequency maintenance, rare high-impact knowledge, compaction/withdrawal |
| C06 | Sleep vs immediate/on-demand? | Matched total resource/access, online latency and quality, task recurrence/predictability |
| C07 | Can learned world models support useful simulated practice? | Calibrate simulation fidelity against real execution, prevent self-confirming synthetic experience |
| C08 | Consolidate verified knowledge into weights without forgetting? | Separate open-weight fine-tuning study, matched datasets/compute, held-out and retention; not authorized v0.1 |
| C09 | Generalize across domains? | Real repos/tool/research environments after controlled reference agent; domain-specific oracles and replicated transfer |

## D — Diagnostic and methodological refinements
| ID | Question | Evidence to seek |
|---|---|---|
| D01 | Is new evidence causal, or extra compute/pretrained elicitation? | Evidence withdrawal, opposite-world correct observations, strong supplied checklist, compute-matched reasoning |
| D02 | Learn from successes vs failures and when to stop? | Contrast matched outcome mixtures and safe fallback cases; measure redundancy and invalid discoveries |
| D03 | Detect false/unknown applicability and interacting skills? | Boundaries/changed semantics, direct probe, whole-set with/without and retention; calibrate confidence |
| D04 | Can compression preserve performance? | Paired frozen before/after, raw support accessible within same context |
| D05 | Is priority utility estimable before investigation? | Log ordinal estimates and realized independent outcomes; calibration, strong static/cheap alternatives; no invented probabilities |
| D06 | Exploration/exploitation/maintenance balance? | Fixed policy variants and independent streams; rare high-value tasks vs obsession with unlearnable weakness |
| D07 | What is scientifically novel relative to full prior art? | Mechanism-level table, pinned code/license and reproducible comparison; no universal first claim |
| D08 | Does skill count/context growth cause interference? | Multi-skill interaction and retrieval stress under equal context, rollback evidence |

## E — Engineering and feasibility blockers
| ID | Blocker | Resolve before / test | Owner |
|---|---|---|---|
| E01 | Reference agent + public task/result contract | Assignment B1 joint spec; valid/invalid fixtures and stable IDs | Codex + Claude |
| E02 | Sandbox isolation and hidden oracle | Before generated code; escape/mount/network/quota/artifact tests | Claude + Codex |
| E03 | Learner/evaluator roles/credentials and private final retrieval | Before independent gate/sealed run; denied access and no learner logs | Joint |
| E04 | Digest trust channel / gate receipt schema | Evaluator-controlled pinned manifest and authenticated bounded verdict; stale/hash/mock tests | Joint |
| E05 | Provider recovery, operator-only retry, heartbeat, bounded stage retry | Before unattended paid calls; verify D044–49 invariants, late replies/cost coverage; never invent receipt | Claude + Codex |
| E06 | Run manifests/versioning | Before scientific run; code/dirty/lock/image/config and usage hashes | Claude |
| E07 | Budget across private evaluator and learner | Nonoverlapping allocations or atomic opaque ledger, no task-text leakage, unresolved liability tests; preflight | Joint |
| E08 | Real provider/API/model/embedding access | Before paid call; verified current pricing/controls/authorization, no unofficial subscription automation | User/coordinator |
| E09 | Local DB migration/backup status | Before migration; verify live version, disposable copy upgrade and restoration | Claude/user |
| E10 | Faithful baseline/code/license | Verify the candidate source, then pin, run documented example, adaptation diff and cost coverage; narrow claim if unavailable | Codex/coordinator |
| E11 | UI API/role security and truthful data | Stable real events, read-only first, labeled fixtures, no sealed payload/unsafe controls | Claude frontend/backend + review |

## Resolution entry template
`Date | ID | status (open / proposed / tested / inconclusive / resolved / superseded) | evidence (commit, source, run IDs, hashes) | result + uncertainty | cost | limitations | decision/affected docs | next action`. No unresolved empirical question is considered solved merely because this document exists.

## Resolution log
`2026-12-01 | A01 (also D07, E10) | open | correction, no new evidence: the 30 Nov 2026 source rechecks could not be independently substantiated by the research coordinator; RESEARCH.md entries R01–R15 and T01–T02 reclassified as unverified candidate references | no result | CAD 0 | no new literature search performed | RESEARCH.md, SOMNIA_KNOWLEDGE.md, STATUS.md, RESEARCH_JOURNAL.md | verify each candidate reference before citing it, claiming overlap or selecting comparators`

- **2026-12-01 · E01 open.** B1 fixture results carry stable suite, task, root, repeat, condition and run identities. Tests cover valid and invalid execution, complete and incomplete pairs, and conflicting delivery. The [typed runner/evaluator draft](contracts/reference-agent-proposal.md) awaits joint review and implementation. CAD 0.
- **2026-12-01 · E02 open.** B1 [public development fixtures](fixtures/development/checkpoint_restart.md) verify a process restart and preserved file state under a trusted logical cut. Both processes use the same credentials. Sandbox, credential separation and private oracle denial tests remain prerequisites for later execution. CAD 0.
- **2026-12-01 · B03 open.** For one public root, the reference and rebuild passed, both known faults failed after the prescribed cut, an unreachable cut remained invalid, and fresh repeats matched. See [B1 tests](tests/test_dev_eval.py). This evidence covers trusted fixtures and one logical failure model. General scenario validity, invalid rates and learning remain unmeasured. CAD 0.
- **2026-12-01 · E01 and E04 open, B1-R01 correction.** The trusted fixture executor now binds an observation to the full scheduled identity at admission. The scorer rejects a different run, condition, fixture, repeat, task or intervention before grading. Reusing one execution gives an invalid arm and an incomplete pair. Independently scheduled executions remain pairable. The [runner/evaluator draft](contracts/reference-agent-proposal.md) records the admission requirement. Joint review and authenticated supervisor evidence exchange remain open. CAD 0.
- **2026-12-01 · E01 open (contract adopted, A2.1 subset implemented).** The consolidated reference-execution specification was adopted with amendments C01/C02 (D063). Implemented and tested: solve-side messages, strict wire codec, golden vectors, owner-bound ledger, lifecycle and acyclic finalization (D064–D068). Still open: assessment messages (A2.2), evaluator records and scoring integration (A2.3/B2), and Codex review. CAD 0.
- **2026-12-01 · E05 open (progress).** Reference runs now have DB-clock fenced leases, a heartbeat on a separate connection, recovery that never resumes, and the C02 single-permit-winner rule (D066–D067). The D044–D049 equivalents pass for reference owners. Still open: bounded stage retries, the D049 operator retry workflow, and cross-attempt retry (refused, D069). New observation: the WSL2 database clock can jump about 2 s, so lease TTLs need margin. CAD 0.
- **2026-12-01 · E06 open (progress).** Reference-run manifests record the commit, dirty flag and dirty-tree digest, lock digest, Python version and platform. Unavailable observations are explicit, never zero. Sleep reports and sandbox image identity are still missing. CAD 0.
- **2026-12-01 · E02, E03, E04, E07, E08 unchanged.** A2.1 executes no generated code, has no sandbox, no credential separation, no authenticated evidence channel, no evaluator ledger and no real provider.
- **2026-12-01 · E09 open.** Migration 0004 was verified only on disposable databases, including an upgrade of a disposable 0003 database whose legitimate residual holds, discrepancies, alerts and exact bytes were preserved. The live development database was not inspected (access declined); its version is unknown. The E09 gate applies before any live upgrade.
- **2026-12-02 · E01 open (A2.1 review and correction A2.1-R01).** Codex's independent review withheld A2.1 acceptance (A21-R01…R10). Corrections (D071–D076): the executing configuration is verified before claim and bound to the run; manifests describe the bound execution and label fault injection; the terminal verifier now checks semantic relationships, not only the hash chain. Pending: focused correction review. A2.1 is not accepted. CAD 0.
- **2026-12-02 · E05 open (progress, A2.1-R01).** A monotonic whole-run deadline now stops agent advancement while a provider call is still pending, without releasing the hold, closing the permit or claiming the call stopped; late outcomes are recorded once. Completed-receipt reuse requires the live lease for sleep owners too (C02). Freeze and permit serialize on the envelope-tree root. Unexpected worker errors are recorded and leave a recoverable state. The WSL2 database-clock jump remains uncharacterized; longer test leases only mask it. CAD 0.
- **2026-12-02 · E06 open (progress, A2.1-R01).** Reference manifests take their configuration from the execution binding recorded at claim, which includes the mock script digest; the script snapshot is retained in the CAS. Sleep reports and sandbox image identity are still missing. CAD 0.
- **2026-12-02 · E09 open (A2.1-R01).** Migration 0004 (still uncommitted) was corrected in place: a fuller upgrade preflight with explicit legacy exceptions, lifetime ownership guards and the freeze/permit lock. Disposable upgrade tests show atomic refusal of seven kinds of inconsistent history and exact preservation of legitimate records. The live database was not accessed; the E09 gate still applies. CAD 0.
- **2026-12-02 · E05 open (progress, A2.1-R02).** Codex showed the R01 deadline still let a new mock call start after expiry (2,104 ms and 2,101 ms into an 1,800 ms watchdog). Correction D077: dispatch admission in the provider thread, deadline and lease re-checked at the final permit grant, a committed but never-invoked permit ended `not_sent`. Evidence: 7 new tests, Codex's two probes now see zero dispatches, six negative controls caught; 299/299. Mock-only engineering evidence; no real-provider timing claim.
