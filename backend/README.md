# Backend

Local-only FastAPI + SQLite backend (`127.0.0.1`) managing a single E\*TRADE brokerage account. Individual previews require an explicit request from Recommendations. Submission remains disabled (`503`).

## Run locally

From `backend/`:

```bash
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
```

## Local storage

By default the API and Alembic use shared XDG storage. Startup applies pending migrations. Run [worktree setup](../README.md#worktree-setup) before starting an experimental branch.

An isolated checkout reads `.local/storage.toml` from the repository root independently of the working directory. Its `[storage]` keys `data = "data"` and `state = "state"` refer to directories relative to that file. Setup publishes the file only after verification and dependency installation. Missing configuration inside `.local/`, invalid paths or a missing snapshot block startup instead of selecting live storage.

Explicit application database arguments take precedence over `PORTFOLIO_DATABASE_URL`, then checkout storage, then XDG defaults. `PORTFOLIO_STATE_DIR` overrides the application state directory (recordings go under `recordings/`). Explicit overrides do not lift the worktree trading restriction. Credentials still come from the process and shared XDG configuration.

| XDG base (default) | Files under `portfolio-optimizer/` |
| --- | --- |
| `XDG_CONFIG_HOME` (`~/.config`) | `.env` |
| `XDG_DATA_HOME` (`~/.local/share`) | `portfolio.sqlite3`, manual `backups/` and `imports/` |
| `XDG_STATE_HOME` (`~/.local/state`) | `recordings/`; use `logs/` for manually saved logs |

Only absolute XDG paths are honored. Logs go to the console by default. Keep directories private (0700), files 0600, and all account data outside Git.

## E\*TRADE credentials and logging

For a new installation, copy `backend/.env.example` to `~/.config/portfolio-optimizer/.env` and set `ETRADE_CONSUMER_KEY`, `ETRADE_CONSUMER_SECRET` and optionally `ETRADE_ACCOUNT_ID_KEY`. The backend reads these automatically; process values take precedence. No `--env-file` is needed. Do not overwrite an existing configuration.

- App creation, startup, and status GETs never contact E\*TRADE.
- Completed OAuth access survives backend reloads via the OS keyring (Linux Secret Service/KWallet, macOS Keychain or Windows Credential Manager). Use the same OS user and an unlocked keyring. If unavailable, the backend warns and runs memory-only; there is no plaintext fallback. A pending verifier exchange must be restarted after reload.
- The next requested broker operation renews access after two hours idle. Sign in again at midnight US Eastern or if authorization is rejected. Restoring access never restores an order preview. First durable account binding happens on the first successful sync.
- Canonical ITOT and IVV look-through is registered by default for manual `POST /api/v1/market-data/exposures/refresh`; startup, cache reads, and portfolio sync do not fetch it. See `docs/01_functional_specification.md` and `docs/02_technical_specification.md`.
- This is a single-user local app: backend runtime logs are unrestricted and may include full E\*TRADE requests, responses, and payloads for debugging.

## Debug Tools

**Inspect without recording.** In **Debug Tools**, run an E*TRADE order, lot, funding or recent-activity check and open **Latest E*TRADE exchange** to see the sanitized requests and responses. This view is replaced by the next check and cleared when you leave Debug Tools. It does not save exchanges to disk. Only the owner should run live checks; report field names and outcomes, not values.

**Record for later.** Name a session without personal information and start recording. All tabs share one recorder. It captures reads, previews and individual placement attempts (`place`), including the sanitized request and broker response or transport failure, even if the app cannot verify a receipt. A recording is not proof of acceptance or execution. Stop and open the saved session to review it offline, including after restart. Never submit or repeat an order just to capture it.

**Stop and reconcile.** If a submission may have occurred, stop initiating orders. Closing the app does not cancel an order already sent. Preserve the database and backend logs. For an unverified placement response, the local log records the client ID, failure stage, HTTP status and response bytes when available. Treat any ID there as a lead for manual verification, not a receipt. In Debug Tools inspect **App order submissions**, compare receipts to E*TRADE online, then check status explicitly. A missing receipt, missing status, or expired preview is not a cancellation. Never retry a possibly placed order. After a restore, assume the backup can predate any receipt or dispatch; reconcile the entire gap directly at E*TRADE, including fills, open commitments and transactions, before considering any release. Keep unresolved holds. Account access, status checks and cancellation at E*TRADE are separate from local submission controls.

**Placed but missing a receipt.** Keep the saved plans through the database upgrade. In Debug Tools → App order submissions, after preview expiry choose **Check status**. Match the attempt, broker order ID and exact placement time against the original placement receipt. Choose **Link receipt** and confirm only that match. The app rechecks List Orders, links locally and does not submit anything. If unsure, leave the reservation intact.

**Count completed sales.** Choose **Check status** again. This reads ordinary orders and, for eligible completed app sales, individual fills, not transaction history. Check counted shares, net gain/loss, gross positive gain and remaining estimated gain hold. The active budget uses selected basis and net fills; multi-lot results model a common net price per share. Partial, incomplete or conflicting evidence stays pending. Neither settlement nor saved YTD is updated.
**Confirmed not placed.** After verifying directly at E*TRADE that the order was never placed, wait for submission to finish and the preview to expire. In Debug Tools → App order submissions, refresh submissions, find the exact ticker, quantity and attempt time and choose **Delete reservation**. This permanently removes only that local submission and its holds. It cannot cancel an order. A missing receipt or order listing is not sufficient evidence.
**Owner-only after-hours preview check** (one recording per side; do not place anything):

1. Connect in Overview. Use a saved, uncounted active-transition plan. In Debug Tools start `BUY-preview` or `SELL-preview`. In Recommendations → Proposed orders find a BUY or specific-lot SELL. Check the proposed quantity and, for a sale, each full or partial allocation privately.
2. Choose **Preview with E*TRADE** once. Compare to E*TRADE online without submitting. Note any mismatch, including stale or closing quotes, queued-session warnings, omitted dates, fee coverage and possible substitution. Use **Back to orders** or Escape. Stop recording even on error. If no eligible proposal exists, do not change the account to manufacture one.
3. Inspect the saved preview request and response locally. Report only field names, shapes, warning codes and match/absence: exact quantity and lot echo (`lots.lot`, ID and size), preview ID presence/count, time format/units if established, session/date, disclosures, order value, commission, fees and whether net debit/credit was explicit. Client and preview IDs are masked. Note HTTP status and whether the app rejected or displayed it. If there was no POST, report the preflight blocker. Do not share raw recordings, identifiers, balances, positions or screenshots.

**Broker probes.** To compare broker grouping, start a recording and click **Compare executed orders & fills** once. The app verifies the bound account once, then pages List Orders with `status=EXECUTED` and `status=INDIVIDUAL_FILLS`. Compare rows with the same order ID, including filled quantity and order value. Repeated IDs are preserved, not summed. No transaction history, transaction details or local order updates are involved. Stop the recording to review it later.

**Optional transaction diagnostics.** Only use **Check transactions & fills** on an expanded order if you need transaction history. It also makes matching transaction details available for separate inspection using validated same-account links on the fixed API base.
Private account data stays under `~/.local/state/portfolio-optimizer/recordings/<uuid>/` (directories 0700, files 0600). Each numbered JSON file is one attempt. Debug Tools shows the HTTP status and reported media type when available. It formats JSON and displays UTF-8 XML, HTML and other text literally, never as active markup. The recorder masks known client IDs and account keys in non-JSON text. Suspected sensitive content and unreadable bodies are withheld and flagged incomplete. No other response headers are saved. Interrupted sessions do not resume. Closing a tab does not stop recording. Files have no automatic expiry; keep them out of Git, reports and shared folders.

At m-026 close, review removal of temporary captures and probes with the owner. Preserve access to order checks and local submissions; confirm retention before deleting any saved evidence.
## Typical workflow

1. Save a complete policy atomically via `PUT /api/v1/policy` (sleeve targets must sum to exact `100`).
2. Authorize E\*TRADE OAuth (`/api/v1/auth/etrade/start` → `verify`) and start sync via `POST /api/v1/portfolio/sync` with a new `{"request_id":"<uuid>"}`. Poll the returned `status_url` until `completed` or `failed`; reloads do not restart broker reads.
3. Run the optimizer via `POST /api/v1/optimizer/runs` with `{}` (or optional batch overrides).
4. Review recommendations or select optimizer-produced groups through `selection`. Lots are read-only.

## Tests, lint, and typecheck

```bash
uv run pytest
uv run ruff check .
uv run pyrefly check
```

The default suite includes the compact IVV stock-exit regression. Run the full-size
variant separately with `uv run pytest -m stress`. It exercises scale, not a runtime
threshold. The full-size stock-hold regression remains in the default suite.

Automated tests cover local domain, persistence, optimizer, and API logic. **Real E\*TRADE OAuth, sync, and market-data connections must be tested manually by a human.**

## Generated API contract

FastAPI Pydantic schemas generate `backend/openapi.json` and `frontend/src/types/api.ts`. After changing routes or schemas, regenerate and verify offline from `backend/`:

```bash
uv run --offline python scripts/generate_api_contract.py
uv run --offline python scripts/generate_api_contract.py --check
```
