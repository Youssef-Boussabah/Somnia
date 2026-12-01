# Somnia — memory and learned knowledge
v0.2.1 | 30 November 2026 | Proposed learning semantics

Memory is persisted information available to future model invocations. No model weight change in the initial study. Use shared typed records in PostgreSQL + pgvector; six functional categories are not six databases.

| Category | Contents |
|---|---|
| Working | Bounded current task state/context; disposable derived view |
| Episodic | Immutable permitted observations, actions and outcomes with replay refs |
| Semantic | Scoped versioned facts/environment properties |
| Procedural | Actionable strategies, diagnostic methods, applicability and exclusions |
| Evaluative | Immutable tests, counterexamples, contradictions, validity, observed outcomes |
| Prospective | Open hypotheses, opportunities, unknown capabilities and deferred actions |

v0.1 foundation supports episodic/procedural/evaluative path with mock retrieval; additional semantics/exports are proposals, not implemented. Start with a small set of procedures; version contracts if semantic facts participate in frozen export. Do not smuggle unvalidated fact text into a validated skill.

## Representation and provenance
Every material record: stable ID/project/scope, immutable version/body hash, type/origin (observed, user-supplied, inferred, synthetic), date/environment/config, source event/artifact IDs, support/contradiction refs, validity, sensitivity, supersedes. Skill additionally: title, actionable procedure, applicability predicate, exclusions, prerequisites, expected effect, recovery/diagnostic steps if needed, evidence and known limits, candidate hash, validated baseline, suite/validator/model/harness, verdict, version, token length. Separate correctness (support), applicability (conditions), utility (measured behavioral effect), freshness (current validity). Confidence estimates are not calibrated probabilities; unknown is explicit. Untrusted memory never overrides permissions or system/user constraints.

## Learning and progressive generalization
Preserve source experiences under retention/privacy policy; link summaries to episodes. Repeated copies are not independent evidence. A narrow verified observation can become a scoped fact without pretending to explain causality. A broader procedure needs evidence across genuinely different implementations and counterexamples. Cluster by mechanism and scope, not semantic similarity alone; test cross-instance behavior before merging. Retain specific facts or raw examples if they are useful. Generalization and compaction are reversible hypotheses, not mandatory output. Compare raw trajectories, consolidated knowledge, combined concise procedure + evidence and no memory at equal allowed context. A correct lesson may be useless or harmful under changed assumptions.

Example (public, unvalidated): two service implementations accept a request ID; only one deduplicates. Store each fact under its service/version. Candidate diagnostic procedure: determine whether effects occurred and whether retries are safe before choosing recovery. If known safe regardless of cause, no additional investigation needed. If not identifiable, preserve uncertainty and use permitted safe fallback; do not generalize one service behavior.

## Retrieval and use
1. Enforce permission/project, active lifecycle, scope and known exclusions; separate verified from disputed/inferred. Hard reject false applicability. Unknown applicability is not true: present conditional diagnostic guidance only if authorized and distinguish uncertain claims; default do not prescribe action without checking conditions.
2. Retrieve candidate versions by exact tags/IDs and text; optional semantic candidates, compatible embedding spec. Use deterministic ranking/fusion (RRF possible) and deduplicate. Similarity is not applicability. For EXP-000/001 use simple deterministic selection where sufficient, same retrieval policy and context allowance across comparisons; avoid introducing vector quality as confound. Keep pgvector from day one. Mock feature-hash is not semantic relevance.
3. Pack concise useful guidance within common context ceiling. Original development default <=3 skills/1500 memory tokens; provisional, tune on development only and freeze, not a universal limit. On-demand supporting evidence as permitted; count context and inference costs across conditions. No indiscriminate transcript injection.
4. Record query, eligible/selected/rejected IDs, reason, conditions, token count, retrieval version, use/contradiction observations; final logs evaluator-owned under D039. A model claiming it used a skill is not causal proof; diagnostic direct-injection, withdrawal and behavior tests distinguish acquisition/retrieval/utilization.

## Lifecycle and maintenance
Observed/inferred → candidate → validated/staged → active → superseded/retired; rejected/inconclusive retained as research evidence. Facts require source/scope check; behavioral changes require independent gate vs exact baseline. Never overwrite active knowledge during summarization. Stage/activate separately; rollback preserves history. Experimental automatic activation only under frozen protocol; real agent adoption explicitly authorized. If conflict: identify scope, temporal change, reliability, independent evidence; newer is not necessarily true. Log unresolved contradiction and schedule revalidation. Single LLM objection is not deletion; predefined risk policy can suspend unsafe guidance pending review. Reassess affected dependencies, applicability, interactions, retention. Merge duplicates only when preservation demonstrated; retire from retrieval not evidence history by default. Rare high-impact knowledge may be valuable; frequency/age is not utility. Privacy deletion removes authorized raw/derived/cached text and linked derivatives, keeps only non-sensitive tombstone when appropriate. Immutable evidence does not override deletion obligations.

## Evaluation and future extensions
Measure task behavior, paired gains/losses, retrieval coverage on labeled queries, applicability mistakes, context/latency, interaction/regressions, retention after compaction. Separate storage size from context size. Whole-set validation matters because individually good skills can conflict; D032 baseline binding prevents unvalidated combinations. Record evidence for later learned utility, compaction, scope expansion and meta-learning; no learned policy or graph engine required for first cycle. Embedding provider (Voyage provisional) verify access, model/revision, dims, normalization, hash and costs; re-embed versioned, never mix spaces. All current quality claims require experiment.
