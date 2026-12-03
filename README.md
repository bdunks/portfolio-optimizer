# Portfolio Optimizer

Local, single-user, **single-account**, tax-aware decision-support app for one managed E\*TRADE brokerage account. It produces ranked, small-batch, lot-specific SELL and whole-share BUY proposals for configurable allocations and gradual US direct-indexing-to-ETF consolidation. **Nothing trades automatically; live order placement is currently disabled.**

## Prerequisites

- Linux with [mise](https://mise.jdx.dev/) installed (`mise.toml` manages Python 3.14, Node 24, and `uv`).
- SQLite is embedded (no database server or Docker).

## Local development

```bash
# Terminal 1 — Backend API (http://127.0.0.1:8000/docs)
cd backend
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000 --env-file .env
# Optional: enable manual ITOT look-through refresh (no fetch on startup)
PORTFOLIO_ENABLE_ITOT_REFRESH=1 uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000 --env-file .env

# Terminal 2 — Frontend UI (http://127.0.0.1:9000)
cd frontend
npm install
npm run dev
```

For local E\*TRADE read debugging, start the backend with `uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000 --env-file .env --log-level debug` from `backend/`. DEBUG logs include complete raw E\*TRADE response bodies and may contain sensitive account data; keep them local and do not share or commit them.

Keep `backend/.env` and `backend/data/` out of Git. Without E\*TRADE credentials in the environment, the backend starts disconnected until configured.

## Format, typecheck, and test

```bash
# From repository root
mise run format
mise run typecheck

# Backend tests & lint
cd backend && uv run pytest && uv run ruff check .

# Frontend unit tests, build, and E2E
cd frontend && npm test && npm run build
cd frontend && npm run test:e2e
```

Real E\*TRADE OAuth, sync, and market-data connections must be tested manually by a human against live endpoints.

## Preview changes in a worktree

Keep `main` on web port `9000` and API port `8000`. To preview frontend changes in a worktree against `main`'s running API:

```bash
cd frontend
npm ci  # first time in this worktree
PORTFOLIO_API_TARGET=http://127.0.0.1:8000 npm run dev -- --port 9001
```

Open <http://127.0.0.1:9001>. **This is not read-only:** writes hit `main`'s database.

To isolate backend/database writes in a worktree, start a separate API with its own SQLite file and point Vite to it:

```bash
cd backend
PORTFOLIO_DATABASE_URL=sqlite:///data/preview.sqlite3 \
  uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8001
```

Then start Vite with `PORTFOLIO_API_TARGET=http://127.0.0.1:8001`. For simultaneous previews, assign each worktree unused web/API ports (e.g., `9002`/`8002`).

## Documentation

- [Backend runbook](backend/README.md)
- [Frontend runbook](frontend/README.md)
- [Functional specification](docs/01_functional_specification.md)
- [Technical specification](docs/02_technical_specification.md)
