# Backend foundation (Phase 1A)

This backend is local-only and runs against the explicitly configured read-only broker adapter. Deterministic `FakeBroker` snapshots are test fixtures only, not a user-facing DEMO mode. Live order preview/submission and unattended trading remain disabled.

## Dependency compatibility

Dependencies were checked against PyPI on 2026-11-12 and refreshed with `uv lock --upgrade`. `sparsediffpy` remains at `0.6.1` rather than `0.8.0` because the latest CVXPY (`1.9.3`) requires `sparsediffpy>=0.6.0,<0.7.0`. Upgrade when CVXPY relaxes that constraint.

## Run locally

From `backend/`:

```bash
uv run alembic upgrade head
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

The application also applies pending Alembic migrations at startup. Migrations are additive and never reset the database. The default SQLite database is `backend/data/portfolio.sqlite3` (created with private directory/file permissions and excluded from Git). Existing database contents are retained. The Alembic CLI uses `PORTFOLIO_DATABASE_URL` when set, otherwise the URL in `alembic.ini`. To use an isolated database or broker fixture in tests, call `app.main:create_app(database_url="sqlite:///...", broker=FakeBroker(...))`.

The production application starts without broker credentials or any account/policy seed data. Portfolio sync is available only when a read-only broker adapter is explicitly configured; a fresh database remains empty until the owner syncs an account and configures a policy. Automated tests use deterministic fixtures through `tests.test_support:create_app`.


## E*TRADE credential file and loading

`backend/.env.example` contains placeholder values only. For local credential storage, copy it to `backend/.env`, replace the placeholders, and restrict access with `chmod 600 backend/.env`. Never commit it or expose its contents. From `backend/`, load it explicitly with Uvicorn's supported env-file option:

```bash
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --env-file .env
```

The application does not read `.env` itself. Loading credentials does not enable OAuth or create a live HTTP transport: default `create_app()` intentionally has no OAuth transport, remains disabled even when these variables are present, and makes no broker requests. The OAuth service is separately injected with an HTTP transport; this task's API lifecycle tests use only deterministic fake HTTP transport. No credentials or tokens are stored in SQLite or returned to the browser.

The policy draft endpoint accepts `settings`, `sleeves`, `allowed_securities`, `overrides`, and optional `reassignments` (`{old_sleeve_key: enabled_target_sleeve_key}`). Targets are exact decimal strings; top-level targets and each enabled nested allocation must total exactly `100`. Drafts are saved even when target sums are invalid, but activation rejects invalid sums and unassigned holdings. Posting a new draft creates a new immutable revision; an activated revision cannot be edited or reactivated.

Phase 1 has no browser login/session authentication. Writes accept local CLI requests without an `Origin` header. Browser writes require a loopback `Host` and a supplied `Origin` matching either an explicitly configured CORS origin or the request's actual same origin (normalized scheme/host/port); an arbitrary loopback origin is not sufficient. Remote hosts, remote/malformed/null origins, and unconfigured cross-origin origins are rejected. Cross-origin CORS is limited to the explicit Vite development origins `http://localhost:9000`, `http://127.0.0.1:9000`, `http://localhost:5173`, and `http://127.0.0.1:5173`; credentials are disabled.

## Tests and lint

```bash
uv run pytest
uv run ruff check .
```


## Advisory optimizer workflow

1. Activate a policy revision.
2. Sync the account using the explicitly configured read-only broker.
3. Request an advisory optimizer run with `POST /api/v1/optimizer/runs` and `{}`.
4. Review recommendations and, if desired, select an exact subset of groups and broker-lot IDs. Selection is review only; it does not approve, preview, or execute trades. Basket recommendations are not live-validated execution instructions.

The application remains local-only, binds to `127.0.0.1`, and keeps credentials backend-only. Fake broker data is for automated tests, not a user-facing demo. Never commit credentials, tokens, or account data.

## Generated API contract

Pydantic response DTOs on every route generate the canonical `backend/openapi.json`; the same artifact generates `frontend/src/types/api.ts`. Monetary/share values are exact decimal strings; arbitrary provenance/details are JSON values. From `backend/`, regenerate or verify without network access:

```bash
uv run --offline python scripts/generate_api_contract.py
uv run --offline python scripts/generate_api_contract.py --check
```

The check fails if either generated file has drifted. Contract regression tests inspect OpenAPI schemas, error envelopes, DTO validation, and CSV/JSON export content types.

## Deferred work and local boundary

There is no browser session/login layer yet. Same-origin calls need no CORS permission; cross-origin development writes are accepted only from configured origins. State-changing requests require a loopback `Host`; the backend must continue binding only to `127.0.0.1`.
