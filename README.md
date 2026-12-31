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

**Without worktree setup, all checkouts share the live database and broker configuration.** See [worktree setup](#worktree-setup) before launching a development branch. Keep credentials, account data, and recordings out of Git.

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

## Worktree setup

In Orca, set the repository's worktree creation script to **Ask every time**:

```bash
"$ORCA_WORKTREE_PATH/scripts/setup-worktree.sh"
```

- **Run** (recommended): use a private SQLite snapshot and copies of completed debug sessions from shared XDG storage. The hook runs `npm ci`. Wait for the ready message before starting the backend or Alembic. Outside Orca, run `./scripts/setup-worktree.sh` in the new checkout.
- **Skip**: no snapshot or dependency install. Run `npm ci` in `frontend/` as needed. **The backend and Alembic use live storage**, including startup migrations. Manual trading remains available.

Use the usual launch commands above. If main is already running, give the snapshot its own API and web ports in separate terminals:

```bash
cd backend
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8001

# In a second terminal
cd frontend
PORTFOLIO_API_TARGET=http://127.0.0.1:8001 npm run dev -- --port 9001
```

Check for **Worktree snapshot · Live order placement disabled**. The connected API determines isolation, not the frontend checkout. A UI targeting main can still place real orders. Snapshots share credentials; user-requested reads and previews still contact E*TRADE.

The ignored `.local/` contains private account data. Never commit or merge it. A rerun preserves an existing snapshot. Failed setup blocks startup; fix the error and rerun if `.local/` is empty. Inspect partial files before recovery. Removing the entire directory restores shared defaults on the next launch. See [backend storage](backend/README.md#local-storage).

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
