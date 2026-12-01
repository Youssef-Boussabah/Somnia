# Somnia — research console and interactive brain
v0.2.1 | 30 November 2026 | Proposed UI, not implemented
Owner: Claude frontend, with backend contract and Codex security/integration review.

## Purpose and priority
Make learning inspectable, debuggable, reproducible and controllable: what prompted an investigation, why it was selected, what evidence emerged, what changed, what remains unresolved, what did it cost, did future behavior improve? It is not the scientific mechanism; CLI/reports must support the entire experiment without UI. Useful for researchers now; later authorized external-agent users. Begin after stable report/event/API contracts, not before core real cycle. Prototype labeled fixtures only; no claims from them. No Higgsfield; Next.js, TypeScript, Three.js/React Three Fiber for intended 3D, code-based restrained animation, no unnecessary libraries.

## Identity and layout
Clean dark or neutral research instrument, restrained typography/lighting, accessible contrast, no decorative KPI inflation. Overview includes rotatable brain as functional map (not anatomy or LLM internals), actual phase/event state, run selector and timeline. Hover/focus a region → subtle highlight, extension panel with curved wave/wire connectors and concise summary; select/click/tap → corresponding workspace with evidence. Rotatable 3D is later; provide equivalent 2D controls, keyboard navigation, reduced motion and narrow-screen fallback. Idle/no data/stale/disconnected states explicit. Color is supplemental, not only status cue.

| Region | Actual data mapping |
|---|---|
| Experience/memory | accepted session/event IDs, observation/knowledge provenance, relevant memories |
| Consolidation | summary/evidence links, merges, corrections and candidate versions |
| Learning controller | opportunity queue, rationale, priority factors/unknowns, selected/deferred/stop decisions |
| Investigation | hypotheses, interventions, valid/invalid runs, evidence and attempt outcomes |
| Skill formation | candidate vs prior version, applicability/exclusions, staged/active/superseded |
| Validation | gate receipt, pass/reject/inconclusive, baseline hash, stale state, permitted summary |

Highlight only on persisted events; completed stage differs from active, pending, blocked, rejected. Brain region navigation not a permission grant; no faux neural activity or fabricated live reasoning. Display evidence/decision rationale recorded by system, not hidden chain-of-thought.

## Workspaces and actions
| Workspace | Read / inspect | Authorized action later |
|---|---|---|
| Overview | run/state/config, timeline, progress, reasons, resources | start/pause/resume permitted bounded development run, cancellation with checkpoint |
| Memory explorer | search scoped facts/procedures, source traces, contradictory/archived versions | propose revalidation/retirement, privacy requests via governed workflow |
| Learning agenda | inspect priorities, reasons, unknowns, feasible/invalid candidates | select authorized learning policy/queue development opportunity before protocol freeze |
| Experiment lab | hypothesis, intervention, oracle validity, attempts, artifact refs, failures, cost | rerun allowed development scenario under authorized limits, never expose hidden oracle |
| Skill library | version diffs, applicability/exclusions, evidence, gate receipts, exact baseline | request review/activate/rollback only under validated permissions and study policy; no adoption into real agents by default |
| Research analytics | baseline comparisons, paired gains/losses, n, root/learning-run counts, uncertainty, cost, invalid/missing | export authorized aggregate/report, never tune against final or expose sealed task data |
| Control & budget | allowed config, confirmed spend, unresolved holds, remaining allowance and price snapshots | authorized controls within approved allocation; no implicit spend, provider purchase or override |

Example: open completed sleep run → see a deferred question and one valid experiment → click candidate → compare version/evidence/scope → view independent verdict → inspect later assessment. A rejected candidate can be a useful research finding. Do not show unvalidated improvement, fake activity or an arbitrary "IQ"/brain health/learning percentage. No data ≠ zero; gate pass ≠ final performance; missing ≠ failure. Include denominators, units, simulation labels, timestamps, hashes and source refs. No credentials/private final task text in API, logs, browser caches, screenshots or exported artifacts. Read-only first; explicit confirmation/authorization and idempotency for mutations, enforce backend rules not just UI.

## Implementation gates
1. Versioned report/event and role-safe read-only API contracts; 2D run/evidence views with labeled synthetic fixtures and empty/error cases.
2. Connect persisted real completed runs and progress, replay/cross-check data; stable IDs and time/order, no invented events.
3. Interactive brain after navigation, performance, accessible 2D fallback and real event mapping verified.
4. Authorized control center and later SDK/MCP integration after reference agent works; never let UI bypass cost/validation/evaluator boundaries.

Acceptance: inspect desktop/mobile, keyboard/touch and reduced motion, long evidence text, partial/stale/error/disconnected streams, actual record equality, redaction, role separation, unauthorized mutation rejection. Tests and browser evidence in frontend handoff. No dashboard launch or implementation by this documentation revision.
