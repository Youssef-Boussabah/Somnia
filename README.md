# Somnia
Research specification v0.2.1 | 30 November 2026, reconciled 1 December 2026 | Foundation implemented with mocks; no measured learning gains

Somnia investigates how AI agents can improve through experience, active evidence acquisition and independently validated knowledge. Sleep is an engineering metaphor for a conditional learning process, not a claim of consciousness or weight adaptation. The initial experiments freeze the base model and use controlled executable Python tasks. See [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md) and [STATUS.md](STATUS.md).

## Start here
| Document | Purpose |
|---|---|
| [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md) | compact handoff and accepted constraints |
| [PROJECT.md](PROJECT.md) | mission, scope and scientific milestones |
| [RESEARCH.md](RESEARCH.md) | source register, reuse plan, competing mechanisms |
| [RESEARCH_QUESTIONS.md](RESEARCH_QUESTIONS.md) | open questions, owners and resolving evidence |
| [ARCHITECTURE.md](ARCHITECTURE.md) | modules, interfaces, evaluator and execution boundary |
| [MEMORY.md](MEMORY.md) | knowledge representation, retrieval and maintenance |
| [SLEEP_ENGINE.md](SLEEP_ENGINE.md) | conditional controller and proposed selector |
| [EXPERIMENTS.md](EXPERIMENTS.md) | feasibility, mechanism and comparative study protocol |
| [BUDGET.md](BUDGET.md) | flexible funding, authorized allocations and request/accounting safeguards |
| [DASHBOARD.md](DASHBOARD.md) | secondary research console and brain interface |
| [ROADMAP.md](ROADMAP.md) | gates, sprint, publication |
| [HANDOFFS.md](HANDOFFS.md), [AGENTS.md](AGENTS.md), [CLAUDE.md](CLAUDE.md) | assignments and working rules |
| [RESEARCH_COORDINATOR.md](RESEARCH_COORDINATOR.md) | research-coordinator instructions |
| [DECISIONS.md](DECISIONS.md), [RESEARCH_JOURNAL.md](RESEARCH_JOURNAL.md) | append-only decisions and dated evidence |
| [STATUS.md](STATUS.md) | actual implementation, blockers and next action |
| [SOMNIA_KNOWLEDGE.md](SOMNIA_KNOWLEDGE.md) | curated project reading copy, not editing source of truth |

## Development quickstart (existing mock path)
Verify local migration, DB backup and prerequisites before running. These commands are from the existing repository, not rerun by the documentation revision.
```powershell
uv sync
# Copy .env.example to .env only if it does not already exist; set local-only password.
docker compose up -d --wait
uv run somnia db migrate
uv run somnia demo
uv run pytest
```
The demo uses synthetic events and mock model/execution/gate outputs. It is not a scientific result. Current public interfaces in [contracts/README.md](contracts/README.md). Changes proposed in architecture must be implemented/versioned/reviewed separately.

## Research integrity and continuity
Accepted decisions ≠ proposed design ≠ implemented behavior ≠ measured result ≠ literature claim. Latest explicit user direction wins. Source review not reproduction; use pinned source/license and actual run. No model spending or release implied by docs; No fixed project-wide cap; paid work requires finite approved allocations and explicit authorization for increases (D061). Sealed tasks and logs outside learner/public tree. User alone stages/commits/pushes. Work locally and keep secrets out. No claim of novel sleep, autonomous learning or validated improvement. No code changes accompany this documentation revision.

## Research coordinator setup
The research coordinator's instructions are [RESEARCH_COORDINATOR.md](RESEARCH_COORDINATOR.md) at the repository root (renamed from `CHATGPT_PROJECT_INSTRUCTIONS.md` on 1 December 2026; v0.2.1 text with filename, checkpoint and assignment labels updated). The coordinator's current reference set is eight documents: [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md), [STATUS.md](STATUS.md), [SOMNIA_KNOWLEDGE.md](SOMNIA_KNOWLEDGE.md), [RESEARCH_QUESTIONS.md](RESEARCH_QUESTIONS.md), [DECISIONS.md](DECISIONS.md), [EXPERIMENTS.md](EXPERIMENTS.md), [RESEARCH.md](RESEARCH.md) and [HANDOFFS.md](HANDOFFS.md). Refresh them after significant changes and retrieve the repository for full authoritative records; do not use a ZIP as a substitute for readable Markdown. Exported copies of the reference set go in a `research_context` directory (formerly `chatgpt_project`) outside the repository; the current export is `Somnia Review\Somnia Research Context`. Keep [SOMNIA_KNOWLEDGE.md](SOMNIA_KNOWLEDGE.md) (renamed from `SOMNIA_PROJECT_KNOWLEDGE.md`) synchronized after significant changes; edit specialist sources first. The former combined reading copy is superseded. `SHA256SUMS.txt` lists SHA-256 digests of the root documentation files; regenerate it after documentation changes. Historical checksums belong to earlier checkpoints in Git.
