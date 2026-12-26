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

## Temporary Debug Tools (t-0325)

Off by default. Run one backend process with the normal local environment:

```bash
ETRADE_DEBUG_READS=1 uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --env-file .env
```

Reload the app. In **Debug Tools**, name a session without personal information and start recording. All tabs share one recorder. Use **Activity → Check orders**, wait for completion, then **Stop recording**. Restart with the flag, reload and open the saved session. Expand a read to inspect it. Review never contacts the broker. Only the owner should run live checks; report field names and outcomes, not values.

During an active recording, Activity → **Individual fills** requests the account-wide List Orders filter. For **Transaction details**, check recent activity in that recording, then use the button on the posted trade. Only a validated, same-account `detailsURI` with matching transaction and store is eligible. Requests are reconstructed on the fixed API base. Stop recording to inspect the responses, even if a check failed. Neither probe establishes a fill or changes account state.
Private account data stays under `~/.portfolio-optimizer-reads/<uuid>/` (directories 0700, files 0600). Each numbered JSON file is one attempt. Invalid/non-JSON bodies are withheld and flagged incomplete. Interrupted sessions do not resume. Closing a tab does not stop recording. Omit the flag and restart to disable access. Files have no automatic expiry; keep them out of Git, reports and shared folders.

At m-026 close remove the recorder module and its hooks in `main.py`, `routers/orders.py`, `etrade_read.py` and `OrderInspection.vue`, the debug test, frontend debug service/page/recording strip, route, layout and sidebar references, and this section. Confirm retention with the owner before deleting any evidence.
## Typical workflow

1. Save a complete policy atomically via `PUT /api/v1/policy` (sleeve targets must sum to exact `100`).
2. Authorize E\*TRADE OAuth (`/api/v1/auth/etrade/start` → `verify`) and start sync via `POST /api/v1/portfolio/sync` with a new `{"request_id":"<uuid>"}`. Poll the returned `status_url` until `completed` or `failed`; reloads do not restart broker reads.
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
