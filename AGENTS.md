# Agent instructions — Portfolio Optimizer

## Product & safety boundaries

Local, single-user, **single-account** tax-aware decision-support app for a single managed E\*TRADE brokerage account. It produces ranked, explainable, small-batch tax-lot SELLs and BUYs in 0.001-share increments, capped for sales at each remaining lot balance.

- Never implement unattended trading, multi-account routing, or multi-year projection workflows.
- Live broker writes/order placement remain disabled without explicit owner release authorization (Backlog `d-0004`).
- Keep credentials backend-only and bind locally (`127.0.0.1`). There is no user-facing DEMO mode.
- Never commit or include `backend/.env`, `backend/data/`, real E\*TRADE tokens, account IDs, or live account payloads in Git, source, fixtures, or reports. **Local backend runtime logs are unrestricted**—this is a single-user app and backend logs may contain full E\*TRADE payloads for debugging.

## Repo layout & verification

- `backend/`: Python 3.14 (`uv`), FastAPI, SQLite + SQLAlchemy/Alembic, CVXPY/OSQP/CLARABEL/HiGHS.
- `frontend/`: Node 24, Vue 3, Vite, TypeScript, Pinia, Vue Router, Tailwind/shadcn-vue.
- Toolchain is managed via `mise.toml`. Do not introduce Docker, PostgreSQL, or React.
- **Typecheck (strict):** `mise run typecheck` (`pyrefly` strict mode on backend + `vue-tsc` on frontend). Ruff also enforces `ANN` type annotations in tests.
- **Format / lint:** `mise run format` — run `mise run --output summary format` before considering an implementation task complete.
- **Tests:** `cd backend && uv run pytest`; `cd frontend && npm test`, `npm run test:e2e`.
- **Migrations:** Schema changes go through Alembic (`backend/migrations/`, `cd backend && uv run alembic upgrade head`).
- **API contracts:** When FastAPI routes or schemas change, regenerate `backend/openapi.json` and `frontend/src/types/api.ts` via `cd backend && uv run python scripts/generate_api_contract.py` (verify with `--check`).

## Source precedence & decisions

1. `docs/01_functional_specification.md` covers application behavior. The [optimizer guide](docs/optimizer/README.md) and its linked business rules govern optimizer semantics, including eligibility, gains, allocation and plan comparisons.
2. `docs/02_technical_specification.md` — architecture, data model, tax netting equations and APIs.
3. `docs/portfolio_tax_optimizer_reference.html` — visual/layout reference **only**; its illustrative numbers never override specs.

- All sleeves, target percentages, ETF candidates, wash-sale rules, tax rates, carryforwards, TLH targets, gain budgets, and batch limits are configurable product data, not constants.
- Backlog is the canonical decision record. Use the [`backlog-decisions` skill](.agents/skills/backlog-decisions/SKILL.md) when starting or resuming Backlog work and before cross-cutting financial, lifecycle, API, or persistence changes. Cite applicable decisions in briefs. Default to no new record: apply the skill’s trade-off and risk test first. Keep requirements in specs and delivery scope and approvals in the affected task or milestone.
- Resolve routine technical choices autonomously. Ask the owner about business semantics, workflow restrictions, or decisions that materially change scope, behavior, or risk. Use the agent's interactive question tool when available for clear choices, and give a recommendation and its trade-off. For open-ended questions or when the tool is unavailable, ask in chat. Pause affected work until the owner replies; never infer approval.
- Decisions cannot override specs—update affected specs for approved behavior changes and verify agreed behavior end to end.
- For optimizer quality/benchmark work, use the measurement guidance in `docs/optimizer/legacy/quality_assessment.md` only where consistent with the current optimizer guide. Archived material does not set business rules.

## Core invariants

- Use `Decimal` and exact rational arithmetic for money, lot basis, tax, and cash checks; preserve the normalized current-state SQLite schema and exact broker lot IDs.
- Automated tests cover local domain, persistence, optimizer, and API logic. **Real E\*TRADE and external provider connections must be tested by a human.**
- Report actual test/build/benchmark outcomes; never claim a check or integration was verified without running it.

## Testing discipline

- Test public outcomes and regressions, not private helpers (`_screen`, `_fingerprint_bundle`, `_oauth`), internal runtime wiring (`importlib.reload`), or monkeypatched belt-and-suspenders guards.
- Test each invariant once at its owning layer (domain, adapter, or API); do not re-test the same validation error across schema, domain, solver, and HTTP layers.
- Avoid giant multi-phase "task checklist" integration tests that re-verify flows already covered by focused tests, and avoid mid-test SQLite row mutations to simulate legacy states.
- Keep migration tests to one populated upgrade check per migration; do not test unused Alembic modes (`--sql` offline, CLI downgrades, or pre-corrupted DBs).
- Reserve Playwright E2E (`frontend/e2e/`) for real end-to-end flows; do not add Playwright tests that mock the API with `page.route` just to test UI state transitions (use Vitest instead).

## Backlog

- Use `backlog` for substantial or multi-step work, or when asked; skip it for small fixes.
- From a linked worktree, pass `--project p_OXOGALRXP5TTZQI5ZCFTAE4FOZ` to project-scoped Backlog commands unless you specify a task or milestone ID.
- Inspect relevant projects, milestones, and tasks before structural changes (`backlog task next --json` suffices to start eligible work).
- Never initialize/reset the backlog database, delete work, promote `Draft` items, or mark tasks `Done` without a request or agreed plan.
- When creating, editing, or completing backlog tasks, use the `backlog-authoring` skill (`.agents/skills/backlog-authoring/SKILL.md`).
