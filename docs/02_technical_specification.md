# Portfolio Optimizer — Technical Specification

The [functional specification](01_functional_specification.md) defines financial and user-facing behavior. This document covers architecture, persistence, integrations, tax calculations and API contracts.

**Optimizer:** [Priorities](optimizer/README.md) · [Financial rules](optimizer/functional_specification.md) · [Search and validation](optimizer/technical_specification.md) · [Quality assessment](optimizer/quality_assessment.md)

## 1. Architecture & stack

| Concern | Implementation |
| --- | --- |
| Deployment | Local-only, single-user, single-account Linux workstation (`127.0.0.1`) |
| Toolchain | `mise.toml`: CPython 3.14, Node 24, `uv` |
| Backend | FastAPI, Pydantic v2, SQLite + SQLAlchemy 2 + Alembic |
| Frontend | Vue 3, TypeScript, Vite, shadcn-vue (Reka UI), Tailwind CSS 4, Pinia, Vue Router |
| Computation & solver | NumPy, SciPy, Polars, CVXPY + OSQP (primary), CLARABEL (fallback), HiGHS (discrete repair) |
| Broker & market data | E\*TRADE OAuth 1.0a (`oob`) read adapter; Vanguard JSON and iShares CSV ETF look-through |
| Testing & checks | Pytest, Hypothesis, Ruff, Pyrefly (`strict`); Vitest, Playwright, ESLint/Prettier, `vue-tsc` |

Architecture is a **modular monolith** managing one configured E\*TRADE account—no microservices, message queues, Docker, PostgreSQL, or React. Solves run off the FastAPI event loop in a supervised, cancellable process with bounded concurrency. The [optimizer specification](optimizer/technical_specification.md#selection-and-publication) defines completion and publication without an elapsed-time limit.

## 2. Module boundaries

| Area | Path | Responsibility |
| --- | --- | --- |
| Backend API & DTOs | `backend/app/routers/`, `backend/app/schemas.py` | FastAPI route handlers, request/response Pydantic DTOs, error envelopes |
| Backend app wiring | `backend/app/main.py`, `backend/app/dependencies.py` | Lifespan, Alembic startup upgrade, write-origin/CORS middleware, runtime DI |
| Finance core | `backend/app/domain/` | Pure Python/Decimal/rational allocation, IRS tax netting, wash rules, exposure, portfolio accounting (callable without FastAPI) |
| Optimizer | `backend/app/optimizer/` | Candidate search and sizing (`core.py`), independent validator (`validation.py`), supervised worker runtime (`runtime.py`) |
| Services | `backend/app/services/` | Atomic sync publication, policy validation/save, optimizer run lifecycle, Vanguard/iShares look-through cache |
| Broker adapter | `backend/app/broker/` | E\*TRADE OAuth 1.0a (`etrade_oauth.py`), read/sync client (`etrade_read.py`), env factory (`etrade_factory.py`), protocol |
| Persistence | `backend/app/db/`, `backend/migrations/` | SQLAlchemy ORM (`models.py`), SQLite WAL session setup, Alembic migrations |
| Frontend app | `frontend/src/{pages,components,stores,services,types}/` | Routed views, reusable shadcn-vue components, Pinia state, typed API client (`services/api.ts`), generated API types (`types/api.ts`) |

Keep API, SQLAlchemy, broker, and solver concerns out of Vue components, and keep financial math out of the frontend.

## 3. Data flow & trust boundaries

```text
E*TRADE API ──> broker adapter ──> atomic single-account sync (SQLite)
Vanguard JSON / iShares CSV ────> exposure cache (SQLite, manual refresh)
                                        │
policy + wash history + provisional transition budget ──> supervised optimizer
                                        │
                      independent exact rational/Decimal validation
                                        │
                      immutable run snapshot + ranked groups (SQLite)
                                        │
                      FastAPI DTOs ──> Vue/Pinia UI (subset re-solve)
```

Only the backend holds E\*TRADE credentials and talks to E\*TRADE. Validate untrusted broker payloads (types, pagination, timestamps, IDs, quantities, cost bases, duplicates) before publishing. Selecting groups, counting estimates or running the optimizer never submits an order.

## 4. Relational persistence model

### 4.1 Principles

- Maintain **one latest complete broker state** for the single managed account, replaced atomically per successful sync generation—no time-series quote/position/lot snapshots on every sync.
- Preserve broker transactions for wash checks, independent transition state (§4.5), and immutable saved planning inputs (policy, mode, balances, lots, quote provenance, exposures, wash history, transition reference, revision and checksums). Activity reset deletes every `activity_event` and `optimizer_run` in one transaction; cascades remove dependent saved baskets, groups and legs. It creates no audit event. It must not erase budgets, order evidence, reservations, broker data or policy.
- SQLite runs with `PRAGMA journal_mode=WAL`, `foreign_keys=ON`, `busy_timeout=5000`, and serialized immediate transactions for publication. Never hold a SQLite write transaction during broker HTTP calls or solver execution.
- Store monetary totals, rates, percentages, and weights as canonical exact-decimal `TEXT` (`DecimalText`), never SQLite `NUMERIC` (which can store floats). Use `Decimal` and exact `Fraction` arithmetic for mark × shares, authoritative lot-basis, tax, cash, drift, and feasibility checks. Use `float64` only inside solver matrices.

### 4.2 Core tables (`backend/app/db/models.py`)

| Table | Responsibility & key invariants |
| --- | --- |
| `account` | Single managed E\*TRADE account (`broker_account_id_key`, nickname, account type, cash/settled buying power, active flag) |
| `security` | Unique `ticker`, broker identifiers, `asset_type` (`EQUITY` \| `ETF` \| `UNCLASSIFIED`), `is_completion_etf` (`VB`/`VXF`), provider fund metadata |
| `current_position` | Unique `(account_id, security_id)`; last synced shares, separately retained broker-reported market value, sync generation, broker position/product IDs |
| `current_tax_lot` | Unique `(account_id, broker_lot_id)`; security FK, acquired date, remaining shares, adjusted unit basis, authoritative `broker_total_cost_usd` (remaining-share total cost), wash metadata, sync generation |
| `current_quote` | Unique `security_id`; bid/ask/last, source, broker timestamp/status, quality and holdings generation. E*TRADE sync caches held and eligible unheld quotes; price-only refresh replaces held quotes only. `coverage.quotes` describes held coverage. |
| `broker_transaction` | Stable broker transaction key, account, security, kind, timestamp, shares, amount, acquisition flag, lot attribution |
| `sync_state` | Current holdings generation, successful full-sync start/completion timestamps, coverage/completeness, last sync attempt/error, and independent `prices_updated_at` (local price publication time, never a substitute for broker quote time) |
| `security_exposure` | Cached ETF look-through constituent/dimension weights (`vanguard` \| `ishares` \| `manual_csv`), `as_of_date` |
| `exposure_cache_state` | Per-ticker publication revision, source date, cache/attempt timestamps, provider, status, error summary |
| `exposure_dimension_coverage` | Composite PK `(ticker, dimension)`; exact decimal `covered_weight`, completeness flags, observed/scope counts |
| `exposure_listing` | Current provider evidence keyed by `(fund_ticker, ordinal)` for the same cache publication. Retain listing identifiers, raw industry/sector and exact or unavailable weight, including unmatched rows. |
| `policy` | Singleton (`id = 1`); saved financial policy, explicit stock goal and save token. No solver weights or order, ticker or lot caps in the target schema. |
| `policy_sleeve` | Child of `policy`; `sleeve_key`, `name`, `sort_order`, `target_pct`, `drift_band_pp`, `is_direct_index_container`, `is_cash_sleeve`. Exactly one US DI container, at most one cash sleeve (partial unique indexes), targets sum to exact `100` |
| `policy_allowed_security` | Ordered replacement ETFs per sleeve (`(sleeve_id, ticker)` PK, unique `ticker` across sleeves, ascending `priority`). Referenced security must be an ETF; rejects `VB`/`VXF` |
| `optimizer_run` | Run ID, as-of date, source generation, solver metadata/status, metrics/warnings, input fingerprint, and immutable frozen JSON inputs including the exact quote inputs. Run Optimizer never writes current quote rows. |
| `recommendation_group` | Run FK, rank, economic intent type, sleeve key, rationale, tax/exposure/count deltas, dependency/selection state |
| `recommendation_leg` | Canonical run-level BUY or consolidated ticker SELL leg; account, security, shares, unit price, realized ST/LT P/L, sequence |
| `recommendation_group_leg` | Join table `(group_id, leg_id)` allowing a consolidated leg to be shared across groups |
| `recommendation_selected_lot` | Child rows of SELL legs (`(leg_id, broker_lot_id)` unique); exact shares, acquired date, unit basis/realized P/L reports, ST/LT term, selected flag |
| `activity_event` | User-resettable audit history for sync, policy, run, selection, and future order/reconciliation events with correlation ID and JSON details |
| Provisional transition (§4.5) | Account-scoped opening reference, lifecycle, counted estimates and verified app-fill adjustments independent of Activity and deletable recommendations. Not an all-account realized ledger. |
| Manual orders (§5.4, planned) | Account-bound dispatch intent, reservations, broker order and fill evidence independent of deletable plans. Base the schema on verified broker identifiers. |

### 4.3 Authoritative lot basis & precision

- E\*TRADE `PositionLot.totalCost` (`current_tax_lot.broker_total_cost_usd`) is authoritative for a lot's remaining shares. Full sales realize `totalCost` exactly; partial sales allocate `totalCost * shares_sold / remainingQty` using exact rational arithmetic. Legacy rows without `broker_total_cost_usd` fall back to `adjusted_unit_basis_usd`.
- Exact rational values govern candidate screening, wash classification, IRS tax netting, and independent validation. Nonterminating per-share basis and realized P/L reports use deterministic 12-place half-even conversion and emit `lot_unit_basis_approximate` / `nonterminating_lot_realized_pl_reported_to_12_decimal_places`; position-derived price/P&L uses the same report conversion. `position_value_mark_estimated` marks every same-generation holding-derived price, including terminating marks. Rounded reports never decide feasibility.

### 4.4 Policy defaults & holding resolution

- **Defaults:** tax rates `null`; carryforwards and YTD realized `0`; retained-loss target `3000.00`; gross-gain ceiling `0`; maximum incremental tax `null`; TLH thresholds 3.0 pp and $100.00. Keep the fixed $3,000 ordinary deduction and 0.50 carryforward discount. An omitted review mode means **20 orders**.
- **Policy compatibility:** Never infer exit consent from an ETF percentage. Do not accept obsolete sizing or scoring controls. Preserve financial facts and current-format run history. Upgrades assume empty prototype history; fail rather than discarding incompatible data or converting old baskets.
- **Full exit:** `stock_exit` is `hold` until explicitly saved as `full`. The one starter policy freezes the IVV benchmark and advisory ticker/sector thresholds plus the extra retirement minimum with each run. Review the gain and tax caps alongside it. No separate tuning or gain switch.
- **Validation & saves:** `PUT /api/v1/policy` atomically validates and replaces the singleton policy and children. Targets must sum to exact `100` (no epsilon). Valid saves may insert missing `security` rows for validated replacement ETF tickers in the same transaction without altering existing security classifications. Reject cross-sleeve duplicates, `VB`/`VXF` in replacement lists, and unresolved noncash holdings; failed saves perform zero writes.
- **Pricing (d-0064):** Broker holdings use exact synced shares × accepted last-trade prices, not a fallback from persisted position value. New E*TRADE runs use effective shares (§4.5) and freeze the same accepted marks and provenance. Never reprice saved results. Other sources keep their existing mark derivation. Report broker UTC time/status and price publication separately from holdings and local adjustments. Incomplete valuations must be identified.

### 4.5 Provisional transition state

- One active transition per managed account, shared across modes and independent of Activity. Persist opening financial facts, ceilings, progress reference, lifecycle, counted estimates, verified app-fill contributions, outstanding holds and revision through restarts. Lock YTD ST/LT, rates, carryforwards and deduction assumptions on every policy write while active, including pauses. Preserve atomic edits to allocations, ranks and other unlocked settings. No automatic year rollover: require explicit finish and reviewed new start. Only that sequence renews allowances; never overwrite YTD or wash history.
- Replan from the current published portfolio and accepted prices. Only broker evidence establishes holdings, exact lots, spendable settled cash and executed wash facts. Temporary checkboxes do not change inputs. No manual fill entry, inference from holdings deltas or matching of outside trades.
- For external-only revisions, on explicit confirmation count the entire independently validated frozen basket revision once, including estimated losses even for skipped trades. Use frozen exact quantities, marks, term and allocated basis, not updated prices, observed deltas, rounded displays or checkbox state. Guard against duplicate or competing advances, wrong account/transition, obsolete selections and reuse of the same batch. Do not track later sync generations for estimate review or confirmation. Do not prompt for sync before planning (`d-0122`). Sync never counts an estimate or starts a solve.
- For revisions traded in-app (§5.4, `d-0115`, `d-0129`), serialize dispatch against estimate confirmation. Refuse execution of counted revisions and whole-estimate confirmation of submitted revisions. Only explicit Check status can post a completed app SELL. Pin the active transition revision before broker reads. In one immediate transaction recheck identity and revision, record observations and replace each complete order contribution, subtracting its previous contribution first. Identical checks do not advance the revision. Never add observations across checks or reverse from absence.
- Freeze each selected lot’s acquisition date and exact allocated adjusted cost at claim (§6; preserve nonterminating ratios). For older claims recover these only from matching intact frozen plans. Use actual Eastern trade date. Sum individual net proceeds once and subtract total selected basis. For gross positive gains and signed ST/LT, allocate net proceeds by selected share fraction, with no additional fee deduction. Recompute cumulative modeled tax from opening facts and all counted revisions. Replace only the corresponding planned gain hold, not duplicate-dispatch protection. Keep partial/cancelled or unverifiable exposure reserved. Preserve overruns, frozen reports and saved YTD.
- Freeze transition identity, revision and budget context with each applicable run. Recheck currentness before in-place selection and atomic publication; a separate version of a reopened plan uses the frozen context (§8). Explicit estimate confirmation retains its own eligibility checks. Preserve guarded historical reads. No cross-year projections or historical backfilling.

## 5. E\*TRADE adapter & ETF look-through providers

### 5.1 Single-account E\*TRADE OAuth 1.0a (`oob`)

- Configured via `ETRADE_CONSUMER_KEY`, `ETRADE_CONSUMER_SECRET`, and optional `ETRADE_ACCOUNT_ID_KEY` in process environment (e.g. `uvicorn --env-file .env`). App construction, startup, and local status GETs never contact E\*TRADE.
- `POST /api/v1/auth/etrade/start` fetches a temporary request token (`oauth_callback="oob"`) and returns `{authorize_url}`.
- `POST /api/v1/auth/etrade/verify` exchanges the one-use verifier. Only the completed access token, secret, last activity and original expiry persist, in the OS keyring scoped to the production consumer and configured account (`d-0123`, amending `d-0011`). If unavailable warn and continue in memory; never use plaintext files or SQLite. Restore locally with a new preview session identity. Pending tokens stay in memory. Authentication does not create a durable account binding; first binding publishes atomically on the first complete sync.
- `GET /api/v1/auth/etrade/status` reports local grant state without renewing or recording activity. `idle_expires_at` marks inactivity, not logout: after ≥2 hours idle set `renewal_due` and renew via `GET /oauth/renew_access_token` before the next requested read or explicit preview. Never extend the original next America/New_York midnight deadline (`expires_at`). Discard expired, rejected (HTTP 401) or unsuccessfully renewed grants. No background keepalive or replay.
- E\*TRADE `accountName` is display-only (blank/absent falls back to `"E*TRADE account"`).

### 5.2 Read sync & publication (`POST /api/v1/portfolio/sync`)

- **Manual scope (`d-0122`):** `all` (default) follows the full sequence below. `holdings` reads balances, positions and lots only; preserve transaction coverage, applicable saved quotes, original price timestamps and unresolved symbols still held. Recompute held quote coverage. `transactions` reads only the normal bounded history, refreshing rows and history coverage without changing holdings, lot, balance or price values or timestamps. All resolve the managed account, share operation tracking and publish atomically. Advance the input generation, carrying forward unchanged rows with their original source times. Record the scope in Activity. Do not wait for a sync or warn about read times to start planning; keep financial validation and publication race checks.
- **Quote scope (`d-0064`):** use a short read session for the active policy and security records. The last-trade mark rule applies to held and eligible unheld symbols; store accepted quotes in `current_quote` without a bid/ask adjustment. Quote coverage describes held quotes, not constituent coverage (§5.3).
- Pace authenticated broker requests by monotonic start time across calls and retries. Independent clocks allow 100 ms between market quote batches, 125 ms between Accounts reads (including balances, portfolio, lots and transactions), and 250 ms between order history reads. Require at least 200 ms between position-lot starts in addition to Accounts pacing. Keep 750 ms between order operations whenever either is a preview or placement. These are local scheduling targets for on-demand reads.
- Resolve the account, then fetch transaction history with `startDate` 30 calendar days before the current Eastern date and no `endDate`, then balances, paginated positions and exact per-position lots from `/accounts/{accountIdKey}/portfolio/{positionId}` (`PositionLotsResponse.PositionLot`, read sequentially; never rely on `lotsRequired=true`). After validating the snapshot, collect every published holding and eligible unheld configured tradable fund BUY candidate with a valid assignment. Fetch their quotes as the final broker read. Missing or unusable held prices, malformed responses and transport failures block publication. Treat an absent `lastTrade` like null. Publish without unpriced unheld candidates’ quotes, dropping any stale marks. Record missing candidates in Activity and expose current eligible unpriced unheld tickers as `unpriced_candidates` on the portfolio. Overlapping transaction pages retain the last decoded row per ID; skip rows dated after the local history end date before computing coverage or date extrema and publishing. Retain per-page row-count, fixed-path marker, repeated-marker and termination checks. Ignore `totalCount` (query total or page total).
- Transaction history follows validated continuations without a fixed page limit. The portfolio pagination limit is unchanged.
- If a listed position's individual lot-detail request has a non-auth HTTP or transport failure, or returns no detail/empty lots, log the ticker and reason and omit that position and its lots from this sync. Continue with subsequent positions after the existing request retries and pacing. Authentication/session failures (including HTTP 401/403), portfolio/account-wide read failures, required-quote failures, malformed returned detail/lot rows, exact-basis failures, and lot identity mismatches remain fail-closed and preserve the prior generation. When present, lot detail `positionId` must match the requested position. Reconcile only consumed position fields across product aliases, ignoring empty optional identifiers and normalizing symbol, classification, CUSIP and ISIN case and whitespace. Reject conflicting populated identities. Validate duplicate position IDs and tickers before attempting detail, so an unavailable duplicate still fails validation. Never reuse old lots or synthesize prices/basis for an omitted position.

- Use the optimizer's backend-owned operation pattern (`d-0106`): reserve one sync at a time, deduplicate client UUIDs before busy checks (409 if the scope differs), and reject overlap (409) rather than queuing. Run paced broker I/O off the event loop. Report live stages and the current holding number, not an estimated percentage. Remember the UUID before POST; reconnect by ID or discover active work without repeating POST. Store identity, scope and outcome in `sync_operation`. Use the observed scope for progress and price-conflict recovery, not the browser’s last selection. On restart mark unfinished work interrupted; never automatically resume. Commit completion with the published generation and Activity; retain the prior portfolio on failure.
- Replace `sync_state.omitted_tickers` with the skipped symbols on each successful holdings or full sync (empty if none; null for pre-migration or unsynced state). Return them in the result and portfolio sync status. Overview and estimate review use the current portfolio warning, not browser memory. Failed syncs and price refreshes leave it unchanged. No completeness certification or optimizer gate (`d-0107` amends `d-0046` and `d-0082`).
- For E*TRADE CASH account balances, use `Computed.cashAvailableForInvestment` for account cash and `Computed.settledCashForInvestment` for settled buying power; do not use `Computed.cashBalance` (which can be negative). If `BalanceResponse.asOfDate` is absent, use the balance response receipt time as snapshot as-of and leave the optional broker as-of metadata unset; validate a broker timestamp when supplied.
- Require complete coverage of the local transaction history window. A retained row dated before the requested start date fails coverage; never infer coverage from returned-row extrema.
- Classify `Exchange Received In` and `Exchange Delivered Out` as `OTHER`, without issuer, event date, cash amount, or matching-leg checks (`d-0103`). Normal history validation still applies. Neither leg is wash-sale trade evidence; a potential wash sale that depends on an exchange leg is not detected. Synced lots remain authoritative for basis and holding dates.
- Classify `Security Sold` with an explicit zero share quantity and positive cash proceeds as `OTHER`, not wash-sale trade evidence. Otherwise it uses the same `SELL` validation as `Sold`, including a positive reported share quantity and positive USD proceeds.
- For `Product.securityType = EQ`, classify `securitySubType = ETF` as `ETF` and every other or absent subtype as `EQUITY`. Retain otherwise complete positions with a missing or unsupported `securityType` as `UNCLASSIFIED`; never infer classification from other identifiers. Unclassified holdings remain unassigned and block new optimizer runs/re-solves while current, without invalidating saved-run reads.
- Validate all payloads, quantities, and exact cost basis before writing; publish the entire generation in one serialized immediate SQLite transaction. Any fetch/validation failure preserves the prior complete generation.
- The latest accepted sync attempt's start (`sync_state.last_attempted_at`) drives the lot cache status and prevents delayed older failures from replacing current sync errors. Clearing Activity does not change it or the published generation's timestamps.
- `GET /api/v1/lots` is strictly read-only and reconciles embedded cache/freshness metadata directly from persisted positions, lots, account, and `sync_state`.
For the Tax Lots page only, when displaying a legacy quote-free E*TRADE snapshot, derive current price from a matching current-generation position only when its shares, value, and as-of match are usable; compute lot P/L from the exact ratio and lot basis, and add `position_value_mark_estimated`. This does not advertise quote coverage.
- **Price-only publication** (`POST /api/v1/portfolio/refresh-prices`, `d-0117`): Read published holdings in a short SQLite session; fetch only their distinct symbols. Sync All and Prices use authenticated `get_quotes((), tickers)` with up to 50 symbols per batch (at most 100 batches) and `detailFlag=FUNDAMENTAL&skipMiniOptionsCheck=true&overrideSymbolCount=true`. Valid quotes require finite positive `Fundamental.lastTrade` and valid broker UTC epoch seconds, without a status or age gate. After HTTP, serialize the write and recheck the holdings generation, price publication time and unresolved-symbol list; full sync also rechecks the policy token. For price-only refresh, replace only usable held quotes and record `unrefreshed_tickers` in the existing sync-state coverage JSON. Expose this list separately from cached coverage and do not modify retained quote rows. A completed symbol-scoped read with no usable quotes records the list without advancing `prices_updated_at`. Transport-wide and malformed reads publish nothing. Neither partial refresh nor recovery changes quantities, lots, cash, transaction history, unheld quotes or full-sync timestamps. A complete held refresh or successful full sync clears the list. The list is advisory for planning: new solves and re-solves use the last usable held quote and still reject missing required marks. In-flight optimizer publication fences on actual price publications, not warning-only changes.
- Treat E*TRADE `PositionLot.remainingQty` as the sole lot quantity for optimizer planning and persist it as `CurrentTaxLot.shares`; do not map `availableQty` or infer order reservations. Sync and planning do not compare the sum of lot quantities with `Position.quantity`; the endpoints can report different precision. Preserve both values and cap sales by both the position and the selected lots. `remainingQty` is only a planning ceiling, not broker-verified executable quantity or a reservation check; any future execution workflow must recheck broker state. Frozen run bundles carry `lot_quantity_authority: "remainingQty"`.

### 5.3 ETF look-through market data (`services/market_data.py`, `ishares_market_data.py`, `exposure_cache.py`)

Cache in `security_exposure` (current through 95 days inclusive) so optimization never makes network calls:

- **Vanguard (`provider='vanguard'`):** `https://advisors.vanguard.com/investments/products/api/funds/{FUND_ID}/holdings/latest`. Parse `latestEffectiveDate` and `percentOfFunds` from `equity` and `fixedIncome` arrays. Keep equity `sector` (industry labels) separate from policy sleeves; do not infer size. Use the configured fund identity and convert percentages to exact fractions. Blank means unavailable, not zero. Never renormalize partial coverage or include reserves, derivatives or alternate arrays. Publish security keys only for unambiguous US equity tickers. Preserve CUSIP and SEDOL, with separate bond CUSIP exposure. Reject duplicate listings, not distinct SEDOLs sharing a CUSIP.
- **iShares ITOT and IVV (`provider='ishares'`):** Pin each fund to its own `latest-holdings.csv` URL (`239724` and `239726`, respectively). Count every positive equity row's `Market Value` in the fund denominator, never the rounded provider weights; exclude non-equities and reject exact repeated holdings records. For common-stock rows that iShares reports on a recognized US exchange, sum rows sharing the same normalized equity ticker into one security exposure. Use `Location` only for country exposure. Positive equity outside ticker matching still contributes to the denominator and applicable sector and country totals. Do not rescale partial coverage or accept arbitrary fund URLs.
  Normalize a single-letter share-class suffix separated by a space, slash, hyphen, or dot for matching (e.g., `BRK B` and `BRK/B`); do not rewrite broker symbols or merge different classes. Exclude unlisted instruments, warrants, CVRs and escrow from common-stock matching. Never reduce a warrant such as `SKYD/WS US` to its common-stock ticker. The cache details report the percentage of value mapped by dimension and identify iShares holdings without a published ticker weight.
- **Local CSV fallback (`provider='manual_csv'`):** Supported for ETFs without public endpoints (e.g., `SCHD`, `SCHF`).
- **Default registration:** The standard app configures canonical credential-free ITOT and IVV refresh with an app-owned `httpx.Client` (10s timeout, redirects disabled). Refresh remains manual; startup, cache reads, and portfolio sync make no iShares requests. Injected exposure sources (including an explicitly empty source list), client, and clock remain authoritative; mixed-provider configurations retain their existing behavior.
- **Failed refresh:** Keep the prior publication intact and return a sanitized API error. Log the specific failure per rejected fund and provider on the backend without logging raw response bodies.

**DI guidance.** Read the frozen IVV publication: security weights by ticker, sector weights by provider label and a single listing sector per ticker only if all of its rows agree on a known sector. Use weights from the same provider and effective date. Retain dates, coverage and revisions for currentness checks; never rescore saved results from a later publication. No dependence on the holdings of ITOT, completion funds or proposed BUYs. No additional classifications or size data required.

Keep existing source integrity checks. Warn on stale data using the existing cache window, but permit dated guidance. Missing or future IVV data means no comparison; a partial match means partial guidance. Neither case limits stock-sale eligibility. An input change during a solve still invalidates publication.

### 5.4 Manual E\*TRADE orders

Preview is explicit and applies to one proposed order. Manual placement is available under the owner authorization in `t-0314`; each order still requires its own fresh matching preview and separate approval. Follow [functional §5](01_functional_specification.md) and the [execution plan](transaction_execution_plan.md).

**Combined preview.** The proposed order row calls preview directly. The server returns the saved ticket alongside the broker estimates. SELL legs in saved recommendations include `plan_lots` for that ticker from the frozen input bundle. Match selected shares by exact broker ID; show all lots or selected only. Round the exact basis ratio to six decimals only for display. These rows never become broker instructions. Refresh issues a new explicit preview for the same leg and revision, discarding the old approval. The row's status check reads List Orders then reloads locally reconciled submissions.

- **Read only what is needed.** Start with user-requested List Orders for the bound account. Validate identity and pagination. Use verified order detail when available; check affected position lots, transactions, balances and quotes separately as needed. Preserve source times and unknowns. Do not publish partial portfolio generations, infer execution from missing orders or substitute a narrow read for wash coverage.
- **Use the saved instruction (`d-0124`).** Check publication integrity, bound account, exact run, revision, leg and selected lots. Keep counted estimates and app submissions mutually exclusive. The owner assesses all post-plan financial eligibility. Do not call the optimizer, recheck financial limits or refresh orders, quotes, balances, positions, lots or transactions. BUY funding links and frozen balances are context only.
- **Bind one preview.** Verify the login and account at preview. Use MARKET / REGULAR / GOOD_FOR_DAY, the exact quantity and lots and a unique client ID. Preserve estimates, disclosures and messages; reject changed terms or conflicting allocations. Bind the preview ID, reviewed response and verified timestamp to the ticket. Expire three minutes after broker preview; never infer an execution date. On individual approval check local identity, validity and duplication only. Use the account verified at preview for receipt matching. No broker read or renewal between approval and submission.
- **Admit once.** Authenticate the local action and apply the shared write-origin rules (§10). Atomically consume approval, claim dispatch and retain the lot instructions and estimated exposure for accounting before broker I/O. Do not hold a database write lock across HTTP. No redirects, retries or implicit preview on placement. A timeout, unexplained missing receipt or crash after claiming dispatch means possibly placed, even after restart. Preserve commitments until authoritative resolution.
- **Placement rejection.** Post to `/v1/accounts/{account}/orders/place.json` using the previewed ticket, including exact JSON numbers for SELL lot sizes. Treat a standalone JSON `Error` object with a code or message as a rejection regardless of HTTP status, code or wording. Redact bound identifiers and atomically store the broker code and message in `order_intent.rejection` for display and replay. Keep its approval consumed and exclude it from reservations, recovery and accounting. Report failure only after commit. Keep ambiguous responses and earlier unresolved claims reserved.
- **Reconcile separately.** Persist a matching Place Order receipt as submitted, not filled (`d-0128`). Accept creation (1026) and next-session review (1027) without returned lots. Reject conflicts or substitution. Check status uses the bound receipt ID and ordinary List Orders for identity, execution status and cumulative quantity. For completed app SELLs, page `INDIVIDUAL_FILLS` once across the eligible IDs, preserving repeated IDs. Require matching EQ, ticker, action, execution day, positive individual quantities and net values and exact aggregate shares. Never use ordinary or EXECUTED-filter orderValue for cash. Under `d-0129`, assume the selected specific lots when echoes are absent, not confirmation of actual per-lot prices. Do not infer cancellation or settlement. Keep transaction diagnostics, portfolio sync and wash coverage independent. No automatic submission, background polling or app-managed cancellation.
- **Owner-confirmed receipt recovery (`d-0130`).** Require the same unresolved attempt and dispatch safeguards as deletion. Verify the original ID and exact broker placement instant against a fresh bound List Orders read, within claim and preview expiry, matching one EQ, side, symbol and exact quantity. Check uniqueness and link atomically. No placement or budget change.
- **Owner-confirmed non-placement.** For the exact bound run, revision, leg and claim instant, recheck eligibility under an immediate SQLite transaction. Exclude in-flight dispatch, unexpired or undated previews, receipts, observations and sale contributions. Delete only the intent; the expired preview and its ticket no longer reserve anything. No broker call, resolution row or budget entry.

## 6. Tax-aware joint optimizer

### 6.1 Optimizer contract

The optimizer consumes frozen local inputs and returns a self-contained, independently validated basket or an explicit explanation of why none was published. It does not fetch broker data or execute trades.

The [optimizer technical specification](optimizer/technical_specification.md) defines candidate generation, tax-region sizing, rounding, hard limits, exposure calculations, ranking and publication. The shared tax calculation below applies to every alternative and to provisional budget checks.

Broker holdings and remaining lot balances have at most three decimal places. Keep them and their costs unchanged. For new recommendations, require positive multiples of 0.001 share for each SELL lot allocation and BUY. Prefer full exits, omit rounded zeros and use the repaired, revalidated quantities for accounting and publication. Preserve historical recommendations as recorded. When previewing or counting a verified pre-grid transition basket, recheck the exact saved allocations under the original SELL precision rule without rounding them.

### 6.2 Exact IRS ST/LT tax netting

Use exact arithmetic for short-term (ST) and long-term (LT) positions. For a sale of $s_l$ shares at price $p_i$, let $q_l$ be the remaining lot quantity and $B_l$ its remaining total basis.

Realized lot P/L uses exact basis allocation: $g_l = s_l p_i - B_l (s_l / q_l)$ (exact $B_l$ on full sale; $s_l (p_i - \text{unit\_basis}_l)$ if legacy lot omits $B_l$).

Start with the effective YTD facts. During a transition include signed external-plan estimates and verified app SELL results once each for provisional planning (§4.5); never overwrite actual YTD. Negative values mean net losses:
$$S_0 = \text{ytd\_realized\_st\_usd} - \text{st\_loss\_carryforward\_usd}, \qquad L_0 = \text{ytd\_realized\_lt\_usd} - \text{lt\_loss\_carryforward\_usd}$$

With basket realized P/L $\Delta S = \sum_{l \in \text{ST}} g_l$, $\Delta L = \sum_{l \in \text{LT}} g_l$, post-trade positions $S_1 = S_0 + \Delta S$ and $L_1 = L_0 + \Delta L$, marginal rates $\tau_{\text{st}} \ge \tau_{\text{lt}} \ge 0$, and carryforward valuation rate $\tau_{\text{cf}} = 0.50 \times \tau_{\text{lt}}$, the exact piecewise-linear tax function $T(S, L)$ is:

1. **Both nonnegative ($S \ge 0, L \ge 0$):**
   $$T(S, L) = \tau_{\text{st}} S + \tau_{\text{lt}} L$$
2. **Opposite signs, net overall gain ($S + L \ge 0$, IRC §1222 cross-netting):**
   $$T(S, L) = \begin{cases} \tau_{\text{st}}(S + L) & \text{if } S > 0, L < 0 \\ \tau_{\text{lt}}(S + L) & \text{if } L > 0, S < 0 \end{cases}$$
3. **Net overall capital loss ($S + L < 0$, let $N = -(S + L) > 0$):**
   $$N_{\text{ord}} = \min(N, 3000), \qquad N_{\text{cf}} = \max\Big(0, \min(N, \text{target\_retained\_net\_loss\_usd}) - N_{\text{ord}}\Big)$$
   $$T(S, L) = -\big(\tau_{\text{st}} N_{\text{ord}} + \tau_{\text{cf}} N_{\text{cf}}\big)$$
   *(The retained-loss target caps discounted carryforward credit, not the ordinary deduction or the loss a basket can realize. No separate scoring reward applies for TLH qualification.)*
4. **Incremental tax impact:**
   $$\text{IncrementalTaxCost} = T(S_1, L_1) - T(S_0, L_0), \qquad \text{EstimatedTaxBenefitUSD} = -\text{IncrementalTaxCost}$$

If either tax rate is `null`, report realized ST/LT P/L and set `estimated_tax_benefit_usd = null` (`status = "tax_profile_incomplete"`). Continue to enforce the gain budget. Reject positive-gain sales and reject nonempty baskets if a maximum incremental tax cost is configured but cannot be verified.

For solver treatment of this piecewise function, see [sizing and repair](optimizer/technical_specification.md#sizing-and-repair). See [tax and gain ceilings](optimizer/technical_specification.md#tax-and-gain-ceilings) for the opening, counted and proposed comparisons.

## 7. Wash-sale implementation (`domain/wash.py`, `services/wash_sales.py`)

Wash-sale verdicts use current lots, broker transactions and the proposed basket. Neither estimated budget usage nor checklist entries establish execution or history coverage:

1. Single managed E\*TRADE account only; assume DRIP disabled and no outside-account conflicts; honor GainsKeeper adjusted basis and tacked acquisition dates.
2. **30-day lookback:** Block loss sales of $X$ if any BUY of $X$ occurred in `[trade_date - 30d, trade_date]` or in the proposed basket, unless 100% of shares acquired in that 30-day window are sold in full in the same trade group.
3. **30-day forward restriction:** Record and enforce do-not-buy for $X$ from `loss_sale_date` through `loss_sale_date + 30d` (eligible day `+31`) for executed and proposed loss sales.
4. Distinct approved replacement ETFs are treated as not substantially identical per user policy; same-ticker repurchases are always blocked.

5. **Planning coverage:** For frozen proposed date D, compare the inclusive window [D − 30 calendar days, D] with the verified local transaction-history interval of the published generation. Use coverage metadata, not transaction extrema, sync receipt time or today. A date gap is the uncovered portion of that window, including either or both ends. Never extend coverage, invent transactions or treat unknown data as verified. Missing or untrusted coverage metadata, failed sync, unsupported events and unknown attribution are not date-gap exemptions.
6. **Precedence:** Evaluate available in-window evidence and the proposed basket even when dates are missing. Apply existing recent-acquisition attribution, quantity and full-disposal rules, same-security BUY restrictions, executed and proposed loss restrictions, and unknown loss attribution safeguards. Any independent blocker wins. Otherwise, a date gap yields eligible with manual review: `incomplete_acquisition_history` for each exact loss SELL lot and `incomplete_executed_loss_history` for each BUY. Neither reason alone yields `sell_wash_sale_ineligible` or `buy_wash_sale_ineligible`. A non-loss SELL does not need acquisition review. Complete verified coverage without a blocker needs no such notice.

## 8. Backend API contracts

All routes live under `/api/v1` (except `/health`) and return the error envelope `{code, message, details, correlation_id}` with an `X-Correlation-ID` response header. Exact request/response schemas are generated from Pydantic models into `backend/openapi.json` and `frontend/src/types/api.ts` (monetary and share fields serialize as exact decimal strings).

| Endpoint | Contract |
| --- | --- |
| `GET /health` | API and schema readiness |
| `GET /api/v1/auth/etrade/status` | Local E\*TRADE OAuth session, renewal and expiry status (`account_id_key` is always `null`) |
| `POST /api/v1/auth/etrade/start` | Fetch OAuth 1.0a request token (`oob`) and return `authorize_url` |
| `POST /api/v1/auth/etrade/verify` | Exchange `oauth_verifier` for backend-only access credentials |
| `POST /api/v1/portfolio/sync` | Accept `{request_id: UUID, scope?: "all" | "holdings" | "transactions"}`; HTTP 202 with `{operation_id, status_url}` |
| `GET /api/v1/portfolio/sync/operations/active` | Current sync operation or null in `operation` |
| `GET /api/v1/portfolio/sync/operations/{operation_id}` | State (`active`, `completed`, `failed`), scope, stage, structured error or result `{generation, status: "complete", as_of, coverage, account, omitted_tickers: string[]}` |
| `POST /api/v1/portfolio/refresh-prices` | Refresh only published held quotes. Returns `{prices_updated_at, unrefreshed_tickers}` for a completed read, including partial or zero updates, without advancing the holdings generation. `GET /api/v1/portfolio` exposes the persisted unresolved symbols. |
| `GET /api/v1/portfolio` | Current positions, cash, current sleeve comparison (`current_sleeves`), sync metadata, and nullable `us_transition` |
| `GET /api/v1/lots` | Server-driven search (`ticker`, `term`, `fractional`, `search`), sort, and pagination (`offset`, `limit` 1–500) plus embedded read-only cache/freshness metadata |
| `GET /api/v1/market-data/exposures/cache` | Read SQLite exposure cache status list (never fetches; `[]` if unconfigured) |
| `POST /api/v1/market-data/exposures/refresh` | Bodyless manual refresh of configured look-through sources (`503` if unconfigured) |
| `GET /api/v1/policy` | Returns `{policy: <saved or null>, policy_revision_id: <UUID or null>, defaults}`; performs zero writes |
| `PUT /api/v1/policy` | Validates and atomically replaces singleton policy and sleeves; returns `200 {policy, policy_revision_id}`, or `422` with structured `details.errors` (zero writes on error) |
| `POST /api/v1/optimizer/runs` | Accept a tracked local solve (`202`) with request UUID, mode and frozen inputs. No sizing/time parameters. |
| `GET /api/v1/optimizer/runs/{run_id}/recommendations` | Authoritative read of persisted run metrics, frozen context, groups, and consolidated legs (`selected_lots`) |
| `POST /api/v1/optimizer/runs/{run_id}/selection` | Accept a tracked selection solve (`202`) with request UUID, explicit group IDs and expected basket revision. |
| `GET /api/v1/wash-sales` | Managed-account wash history, active/proposed restrictions, and next eligible dates |
| `GET /api/v1/activity` | Filterable activity history for syncs, policy saves, and optimizer runs and basket selections |
| `DELETE /api/v1/activity` | Bodyless; rejects filters. Returns `204` after one transaction deletes every event and saved run/basket, not financial or transition records (§4.1). |
| `GET /api/v1/orders/submissions` | Local-only app submissions for the bound account, including attempts without a verified receipt. Return last verified status, cumulative fill evidence, discrepancies and pending checks. For SELLs in the current, unfinished transition, show verified budget contributions and the outstanding estimated gain hold, excluding the planned slice already replaced by verified actuals. No broker call or matching by similarity. |
| `POST /api/v1/orders/delete-reservation` | Require `run_id`, `basket_revision`, `leg_id`, `claimed_at` and explicit `confirmed_not_placed: true`. Recheck the eligibility shown by `can_delete_reservation` (§5.4); return 204 on deletion or 409 on conflict. |
| `POST /api/v1/orders/link-receipt` | Require exact run, revision, leg, claimed_at, broker_order_id, placed_at and confirmed_placement=true. Recheck §5.4; 204 on link, 409 on conflict. |
| `POST /api/v1/orders/check` | Explicit paged List Orders and, for fully executed linked sales, individual fills (§5.4). Return dated listing, messages and budget_changed. Save observations and apply §4.5. No transactions, portfolio publication or order placement. |
| `POST /api/v1/orders/check-position?ticker=…` | Explicit inspection of one synced stock or ETF. Reconcile exact lot quantities and known acquisition dates. Require fresh position summaries for stale position IDs, changed quantities or new lot IDs. A newly observed ID does not establish continuity with a prior lot. Return dated remaining quantities and symbol-filtered open or unresolved orders. Neither order quantities nor remaining shares establish lot holds or executable availability. No publication. |
| `POST /api/v1/orders/check-activity?order_id=…` | Re-read bound orders, individual fill rows and relevant details for deduplicated in-window trades. Rebuild validated detail paths; require exact plain account ID, transaction ID and detail order number matching the selected order ID for verified linkage. Show list and detail quantities separately. A row link cannot establish complete history. Return dated observations, not fill attribution, wash coverage, budget changes or a portfolio publication. |
| `POST /api/v1/orders/check-funding?ticker=…` | Explicit read of the bound account’s orders, investable cash, settled buying power, open-order cash, purchase and withdrawal holds, unsettled investment cash and cash call, then one symbol’s last trade. Return order observations, broker as-of times when supplied, receipt times and quote status/quality. Quality describes the mark, not execution freshness. Never publish, deduct or credit commitments, or infer spendable funds. |
| `POST /api/v1/orders/{leg_id}/preview` | Accept `{run_id, basket_revision}`. Verify the saved instruction and account, persist a client ID and request one broker preview. Return review, terms, messages, estimates, disclosures, blockers and deadline. Only a matching preview without blockers can return an approval token. Keep broker identifiers server-side. |
| `POST /api/v1/orders/{leg_id}/submit` | Apply the shared write-origin rules (§10). Require affirmative `confirm`, request UUID and the opaque approval token for that exact preview. Return the pending broker order ID or null for possibly placed. A placement rejection returns HTTP 409 `order_placement_rejected` with the broker error in `details.Error`. No retry. |

Debug Tools uses private inspection routes to run the same reads and show their sanitized broker requests and responses. Exchanges are not saved unless a recording was already active. Activity only handles audit and saved-plan history.

**Current sleeve comparison.** Only the ready `GET /api/v1/portfolio` response supplies `current_sleeves` in saved policy order (`sort_order`, then sleeve key). Rows supply `sleeve_key`, `display_name`, `market_value_usd`, `weight_pct`, `target_pct`, `target_gap_pp`, `lower_pct`, `upper_pct`, and `outside_band_usd`. From the same exact current snapshot, let `V` be the assigned sleeve value (including any assigned cash), `T` the full portfolio value including cash and priced unassigned holdings, and `L`/`U` the saved target minus/plus its drift band in percentage units. For `T > 0`, weight is `100 × V / T`, the gap is weight minus target in percentage points, and the signed dollar departure is `V − T × L / 100` if below the lower bound or `V − T × U / 100` if above the upper bound. Equal boundaries and values within them yield zero departure. Compute with exact rationals, then serialize as decimal strings (terminating values are lossless; recurring ratios use the existing sign-preserving approximation). Derive Above / Within / Below from the signed dollar string, not from display-rounded weights. With no saved policy or a missing held mark, `current_sleeves` is null; with `T ≤ 0`, weight, gap and dollar departure are null while known sleeve values and policy remain. The property is optional for older clients. Neither the legacy `allocation` object nor any frozen recommendation format changes.

**US transition reporting.** The portfolio and frozen run `portfolio_effects` use the same `us_transition` shape. `stock_exit` reports `opening_usd`, `remaining_usd`, `retired_usd`, `retired_pct` of opening stocks, `already_exited` and `exited_tickers`. An empty opening book has no retirement percentage. Unresolved or unsaved exit evidence is unavailable, not an empty book. `net_out_of_us_usd` is opening minus proposed US value (negative for inflows). Each state reports `completion_etf_value_usd` separately; `etf_pct` measures approved funds within US, and legacy `direct_index_*` still includes completion funds. With no legs, `proposed_basket` is null. Show only current holdings before a run and label run changes as proposals. Never backfill older runs from the combined bucket or current holdings.

**Asynchronous optimizer contract.** The fresh and selection POST routes acknowledge accepted work with HTTP `202`, operation ID and status URL. Fresh requests require client UUID `request_id` and accept `mode: orders_20 | full_portfolio` (default `orders_20`) plus optional proposed date; reject numeric sizing/time controls. Selection requires `request_id`, expected `basket_revision` and an explicit unique `selected_group_ids` list. Omission is invalid; `[]` is no-SELL intent. Validate membership against the run, not an arbitrary 100-group ceiling. Use the frozen mode/date/inputs and require exact requested/emitted SELL-lot set equality; incomplete selections cannot publish. Preserve selected-scope loss-first/cash counterfactuals without substituting them for intent.

Selection accepts `save_as_new: true` when applying edits to a reopened plan. This pins and validates the source basket revision and its frozen input bundle rather than current planning inputs, and rechecks the source basket at publication. Keep the normal current-input and transition fences for fresh runs and in-place selections. The separate result starts at revision 1 with new public group and leg IDs. The operation identifies both runs; publish a saved-plan Activity event for the result with `source_run_id` and `source_basket_revision` for comparison. Use the normal frozen basket seal and the existing order and budget paths; publication makes no broker request and does not grant eligibility for either action.

The client UUID is the operation ID. `GET /api/v1/optimizer/operations/{operation_id}` reads active or terminal state; `GET /api/v1/optimizer/operations/active` discovers the account's active operation; `POST /api/v1/optimizer/operations/{operation_id}/cancel` idempotently requests stopping. Reserve one operation slot through native work, independent validation and reaping, with no request queue. Deduplicate canonical kind/run/revision/body before busy/currentness checks; identical retries recover the original outcome, conflicting UUID reuse rejects. Pin the effective date and applicable source version once at acceptance. The client remembers the UUID before sending and never automatically reposts unknown/deleted operations.

Backend-owned work survives browser disconnection; reconnect observes without restarting. Persist a small operation record for identity, source/date/selection context, status/stage and result/reason. On backend startup, unfinished work becomes interrupted failure, never an automatic resume. Ensure prior native children cannot outlive ownership or permit premature capacity reuse. Keep statuses and financial outcomes distinct: active/stopping, completed, cancelled, failed, superseded or stale; completed outcomes distinguish a validated result, eligible partial fresh result, no improvement, inconclusive and established infeasibility. No elapsed-time telemetry, countdown or ETA. Stages identify preparation, comparison, sizing/repair, independent validation, publication and stopping.

Commit successful operation status, basket, result run/revision and Activity event together after atomic ownership, cancellation and source checks. Cancel marks work non-publishable before termination/reap; a commit that already won reports completion. Preserve the prior confirmed basket on unsuccessful work. Explicit Activity reset fences active work and removes its operation/idempotency records with the planning history; cleanup cannot recreate deleted rows and capacity stays reserved through reap. Never hold a DB session/write transaction across the solve.

Persist mode, effective limits, actual counts, funding, permitted/deferred actions, coverage, comparisons, frozen provenance, stock/alignment metrics and stop/validation evidence. Reads return `basket_revision`; result-specific reads check the expected revision and return that confirmed basket or a conflict, never a silently newer selection. Read metadata and legs consistently; no historical revision archive. The standard file-backed local app enables the supervised worker for fresh and selection requests. Both UI entry points respect backend availability and readiness. Unavailable workers reject starts with HTTP `503`; optimization never requests a broker preview or submits an order. Saved current-format reads remain available.

Provide explicit transition lifecycle, progress and estimate confirmation separate from order APIs. Require idempotent changes against expected state; never charge a retry again. Regenerate OpenAPI and client types on contract changes.

For optimizer creation, reads and selection, persist group-level wash notices with leg, ticker, side, exact affected SELL lots, reason, proposed date, verified and uncovered intervals and instructions. Reopening uses frozen evidence. Only successful authorized re-solve replaces notices. Never interpret missing notices as clearance. The unfiltered Activity reset (§4.1) does not reset transition state or counted estimates.

## 9. Frontend contract

- Six routes in `frontend/src/router/routes.ts`: `/` (Overview), `/recommendations`, `/lots`, `/policy`, `/wash-sales`, `/activity`.
- Built with Vue 3, shadcn-vue, and Tailwind CSS 4; Pinia stores manage API state, unsaved policy form edits, and run selection; `services/api.ts` is the sole typed HTTP layer.
- `ActivityPage.vue` uses an accessible destructive confirmation before full reset; success clears cached filtered/paginated events and active/saved review state, while failure preserves them and uses the standard API error alert.
- `USAllocationTransition.vue` distinguishes current vs proposed stock retirement from ETF composition. `AllocationReview.vue` shows the direct-stock IVV comparison, denominators, coverage and date. Never derive progress locally from the ETF share.
- `PolicyPage.vue` edits the complete singleton atomically with inline validation errors. Group tax facts, separate ceilings, loss-credit assumptions, harvest criteria and approved transition settings per functional §2.2. No solver weights or separate ticker tuning control in the target editor.
- Recommendations and Overview share **20 orders** and **Full portfolio**. Overview groups all manual reads in a split button. Keep broker progress separate from planning. Re-solve only optimizer group selections. Show effective assumptions, comparisons, funded purchases and proposed versus executed progress. Tax Lots stays read-only for selection.
- Saved comparison verifies each requested run and basket revision independently (§8). Render confirmed values separately from eligibility for a signed difference or a scope-only interpretation (functional §4.1). Use only frozen, consistently defined measures; subtract exact values before formatting. A source mismatch alone neither identifies a changed setting nor invalidates a confirmed column. A revision conflict supplies no values for that column; never substitute a later selection, current policy or live snapshot.
- In review, separate temporary SELL-lot and consolidated BUY checkboxes from group selection. Show counted, proposed and combined estimates and remaining limits with the uncertainty warning in functional §4.2. For external-only revisions confirm the whole frozen estimate without requiring a new sync, then offer a separate explicit Plan Next Batch action. For in-app revisions show verified fills, uncertain commitments and remaining headroom instead. Neither workflow authorizes submission.
- Render manual wash review with the affected trade groups in Recommendations and basket review per Functional §4.1. Keep rejected-candidate diagnostics out of the header without suppressing genuine run-level warnings or no-trade explanations.

## 10. Local boundary, logging, and operations

- **Local binding & CORS:** Backend binds to `127.0.0.1`. Browser writes with an `Origin` header must match the request origin or a configured Vite dev origin (`localhost`/`127.0.0.1` on ports `9000` and `5173`). An authenticated reverse proxy must preserve the public `Host` and forward the original scheme. CORS exposes `ETag` and disables credentials.
- **Unrestricted local backend logging:** This is a single-user local application. Backend logs are unrestricted and may log full E\*TRADE HTTP requests, responses, headers, and payloads to aid debugging.
- **Git & local storage hygiene:** Keep `backend/.env`, `backend/data/` (SQLite DB and backups), real credentials, and exported account files out of Git. Protect local DB and `.env` with OS user file permissions.
- **Migrations:** Schema changes go through Alembic scripts in `backend/migrations/versions/` and run automatically on startup (and via `uv run alembic upgrade head`).
  Migration `0003_remove_group_annotations` removes obsolete recommendation-group annotation columns from older databases that still have them, without deleting recommendation rows (historical approval: `d-0050`).

## 11. Verification & testing

- **Automated tests (local):**
  - *Unit & property tests:* exact 100% policy validation, holding resolution (`VB`/`VXF`, `UNCLASSIFIED`), exact rational/Decimal lot basis, IRS ST/LT tax netting and region boundaries, 30-day wash rules, funding/cash accounting.
  - *Optimizer:* test the public outcomes in functional §§2–4 and 7, including protected mixed lots, mandatory clearance and replacement bundles, marginal tax value, cash-only and pooled funding, stock retirement vs dilution, advisory IVV gaps after rounding, partial and unavailable data, budget boundaries, canonical orders and rejected re-solves.
  - *Repeated planning:* verify both modes, independent comparison, locked facts, local replanning, whole-basket confirmation and retries without a new sync, remaining budgets, stale results, restart and Activity reset. Test stage progress, cancellation, worker cleanup and no publication after cancellation using deterministic controls, not elapsed-time assertions.
  - *Manual orders:* use minimal offline examples grounded in documented or human-verified fields. Check admission races, recovery, replay, partial and duplicate fills, reservations, count-versus-dispatch exclusion and independent tickets. No automated broker access or parallel synthetic broker.
  - *Offline search quality:* follow the [quality assessment protocol](optimizer/quality_assessment.md). Measure performance separately from application tests.
  - *API, persistence & UI:* Alembic migration upgrade, atomic policy saves, OpenAPI/TypeScript contract sync, Vitest unit/store tests, and Playwright E2E flows against a temporary local SQLite backend.
- **Wash review examples (synthetic):** For D = December 13 and verified November 6–December 6 coverage, the required window is November 13–December 13 inclusive. With no other blocker, flag December 7–13 on an affected loss SELL and preferred BUY; do not switch ETF rank. A breakeven SELL alone gets no notice.
- With the same gap, a known recent acquisition not fully disposed of blocks the affected loss sale. Proven full disposal in the same group removes that conflict, not the date-gap notice. An executed loss still within its restriction or a proposed same-ticker loss blocks the BUY despite the gap. Unknown executed loss attribution remains distinct from a missing date.
- Complete verified coverage with no conflict produces no review notice. A failed sync cannot publish. Removing the only affected action on a permitted re-solve removes its notice; reopening a saved basket retains the notices belonging to that basket.
- **Human verification (live external connections):** Real E\*TRADE OAuth, portfolio/lot/transaction sync, Vanguard/iShares market-data fetches, order reads, previews and separately released placement **must be tested manually by a human against live endpoints**. Local tests cannot establish integration evidence.

## 12. References

- SQLite WAL: https://www.sqlite.org/wal.html
- Vite: https://vite.dev/guide/ · shadcn-vue: https://www.shadcn-vue.com/docs/introduction.html · uv: https://docs.astral.sh/uv/guides/projects/
- CVXPY: https://www.cvxpy.org/ · OSQP: https://osqp.org/
- E\*TRADE Portfolio & Order APIs: https://apisb.etrade.com/docs/api/account/api-portfolio-v1.html · https://apisb.etrade.com/docs/api/market/api-quote-v1.html · https://apisb.etrade.com/docs/api/order/api-order-v1.html
- Vanguard Holdings API: `https://advisors.vanguard.com/investments/products/api/funds/{FUND_ID}/holdings/latest`
- iShares ITOT Holdings CSV: https://www.ishares.com/us/products/239724/ishares-core-s-p-total-u-s-stock-market-etf/latest-holdings.csv
- iShares IVV Holdings CSV (human verification pending): https://www.ishares.com/us/products/239726/ishares-core-sp-500-etf/latest-holdings.csv
