# Backend

Local-only FastAPI + SQLite backend (`127.0.0.1`) managing a single E\*TRADE brokerage account. Live order preview and submission are disabled (`503`).

## Run locally

From `backend/`:

```bash
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Pending Alembic migrations also run automatically on startup (additive; existing data is preserved). The default SQLite database is `backend/data/portfolio.sqlite3`; override with `PORTFOLIO_DATABASE_URL`.

## E\*TRADE credentials and logging

Copy `backend/.env.example` to `backend/.env`, fill in `ETRADE_CONSUMER_KEY` and `ETRADE_CONSUMER_SECRET` (plus optional `ETRADE_ACCOUNT_ID_KEY`), and restrict file permissions (`chmod 600 backend/.env`). Never commit `.env` or `backend/data/`.

The app does not load `.env` automatically; pass `--env-file .env` to Uvicorn:

```bash
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --env-file .env
```

- App creation, startup, and status GETs never contact E\*TRADE.
- OAuth state is held in backend memory only and discarded on shutdown (restarts require re-authorization). First durable account binding happens on the first successful sync.
- Canonical ITOT and IVV look-through is registered by default for manual `POST /api/v1/market-data/exposures/refresh`; startup, cache reads, and portfolio sync do not fetch it. See `docs/01_functional_specification.md` and `docs/02_technical_specification.md`.
- This is a single-user local app: backend runtime logs are unrestricted and may include full E\*TRADE requests, responses, and payloads for debugging.
- State-changing requests require a loopback `Host`, and browser writes with an `Origin` header must match the same origin or a configured local Vite dev origin (`localhost`/`127.0.0.1` on ports `9000` or `5173`).

## Typical workflow

1. Save a complete policy atomically via `PUT /api/v1/policy` (sleeve targets must sum to exact `100`).
2. Authorize E\*TRADE OAuth (`/api/v1/auth/etrade/start` → `verify`) and sync via `POST /api/v1/portfolio/sync`.
3. Run the optimizer via `POST /api/v1/optimizer/runs` with `{}` (or optional batch overrides).
4. Review recommendations, select optimizer-produced groups through `selection`, or export CSV/JSON. Lots are read-only.

## Tests, lint, and typecheck

```bash
uv run pytest
uv run ruff check .
uv run pyrefly check
```

Automated tests cover local domain, persistence, optimizer, and API logic. **Real E\*TRADE OAuth, sync, and market-data connections must be tested manually by a human.**

## Generated API contract

FastAPI Pydantic schemas generate `backend/openapi.json` and `frontend/src/types/api.ts`. After changing routes or schemas, regenerate and verify offline from `backend/`:

```bash
uv run --offline python scripts/generate_api_contract.py
uv run --offline python scripts/generate_api_contract.py --check
```
