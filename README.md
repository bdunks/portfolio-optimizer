# Portfolio Optimizer

Local, single-user, **single-account**, tax-aware decision-support app for one managed E\*TRADE brokerage account. It produces ranked, small-batch, lot-specific SELL and BUY proposals in 0.001-share increments for configurable allocations and gradual US direct-indexing-to-ETF consolidation. **Nothing trades automatically. Each order requires a fresh E\*TRADE preview and separate approval.**

**Individual stocks are on hold by default.** To enable tax-aware exits, save the full-exit goal in Policy. Use Refresh ETF Look-Through to compare remaining stocks with IVV. Ticker and sector gaps guide trims and produce warnings, not sale restrictions. VB and VXF remain protected. See [concentration guidance](docs/optimizer/functional_specification.md#reading-ivv-gaps).

## Prerequisites

- Linux with [mise](https://mise.jdx.dev/) installed (`mise.toml` manages Python 3.14, Node 24, and `uv`).
- SQLite is embedded (no database server or Docker).

## Local development

```bash
# Terminal 1 — Backend API (http://127.0.0.1:8000/docs)
cd backend
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000  # ITOT and IVV refresh is available manually by default
# Terminal 2 — Frontend UI (http://127.0.0.1:9000)
cd frontend
npm install
npm run dev
```

For local E\*TRADE read debugging, start the backend with `uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000 --log-level debug` from `backend/`. DEBUG logs include complete raw E\*TRADE response bodies and may contain sensitive account data; keep them local and do not share or commit them.

**All checkouts share the live database and broker configuration by default.** See [backend storage](backend/README.md#local-storage) for locations. Keep credentials, account data, and debug recordings out of Git.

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
XDG_CONFIG_HOME="$PWD/data/preview/config" XDG_STATE_HOME="$PWD/data/preview/state" \
PORTFOLIO_DATABASE_URL=sqlite:///data/preview.sqlite3 \
  uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8001
```

Then start Vite with `PORTFOLIO_API_TARGET=http://127.0.0.1:8001`. For simultaneous previews, assign each worktree unused web/API ports (e.g., `9002`/`8002`).

## Review recent optimizer runs

In the UI, open **Activity**, filter to **Optimizer run**, and reopen a saved run to see its frozen assumptions. From the shell, use API port `8000` on `main` or typically `8001` for an active worktree running its own backend. If the worktree points to `main`'s API, use `8000` and expect `main`'s run history.

```bash
api=http://127.0.0.1:8000/api/v1  # Use 8001 for the typical worktree backend.
curl -fsS "$api/activity?event_type=production_optimizer_run&limit=5" |
  jq '.items[] | {created_at, run_id: .details.run_id, status: .details.status}'

run_id='<run ID from the list>'
curl -fsS "$api/optimizer/runs/$run_id/recommendations"
```

Activity returns newest first; use `limit=1` for just the latest run. Both requests are read-only: they neither rerun the optimizer nor contact the broker. For screening, pruning, and solver diagnostics, see the [synthetic SQLite inspection workflow](docs/optimizer/legacy/quality_assessment.md#inspecting-saved-decision-diagnostics). Those private diagnostics are not in the API response.

## Documentation

- [Backend runbook](backend/README.md)
- [Frontend runbook](frontend/README.md)
- [Functional specification](docs/01_functional_specification.md)
- [Technical specification](docs/02_technical_specification.md)
- [How the optimizer chooses trades](docs/optimizer/README.md)
- [Read-only US exposure and data coverage check](docs/optimizer/legacy/quality_assessment.md#checking-ivv-coverage)
