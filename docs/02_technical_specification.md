# Portfolio Optimizer — Technical Specification

`docs/01_functional_specification.md` defines financial and user-facing behavior; this document defines architecture, persistence, external integrations, tax/solver math, and API/runtime contracts.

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

Architecture is a **modular monolith** managing one configured E\*TRADE account—no microservices, message queues, Docker, PostgreSQL, or React. Optimizer solves run off the FastAPI event loop in a bounded, supervised worker process under a **10.0-second timeout budget (`SOLVER_TIMEOUT_SECONDS = 10.0`)** and return synchronously in the HTTP response.

## 2. Module boundaries

| Area | Path | Responsibility |
| --- | --- | --- |
| Backend API & DTOs | `backend/app/routers/`, `backend/app/schemas.py` | FastAPI route handlers, request/response Pydantic DTOs, error envelopes |
| Backend app wiring | `backend/app/main.py`, `backend/app/dependencies.py` | Lifespan, Alembic startup upgrade, local-write/CORS middleware, runtime DI |
| Finance core | `backend/app/domain/` | Pure Python/Decimal/rational allocation, IRS tax netting, wash rules, exposure, portfolio accounting (callable without FastAPI) |
| Optimizer | `backend/app/optimizer/` | Two-pass screening/solve (`core.py`), independent validator (`validation.py`), supervised worker runtime (`runtime.py`) |
| Services | `backend/app/services/` | Atomic sync publication, policy validation/save, optimizer run lifecycle, CSV/JSON export, Vanguard/iShares look-through cache |
| Broker adapter | `backend/app/broker/` | E\*TRADE OAuth 1.0a (`etrade_oauth.py`), read/sync client (`etrade_read.py`), env factory (`etrade_factory.py`), protocol |
| Persistence | `backend/app/db/`, `backend/migrations/` | SQLAlchemy ORM (`models.py`), SQLite WAL session setup, Alembic migrations |
| Frontend app | `frontend/src/{pages,components,stores,services,types}/` | Routed views, reusable shadcn-vue components, Pinia state, typed API client (`services/api.ts`), generated API types (`types/api.ts`) |

Keep API, SQLAlchemy, broker, and solver concerns out of Vue components, and keep financial math out of the frontend.

## 3. Data flow & trust boundaries

```text
E*TRADE API ──> broker adapter ──> atomic single-account sync (SQLite)
Vanguard JSON / iShares CSV ────> exposure cache (SQLite, manual refresh)
                                        │
saved policy + wash history ──> 2-pass small-batch solver (worker, <= 10s)
                                        │
                      independent exact rational/Decimal validation
                                        │
                      immutable run snapshot + ranked groups (SQLite)
                                        │
                      FastAPI DTOs ──> Vue/Pinia UI (subset re-solve / export)
```

Only the backend holds E\*TRADE credentials and talks to E\*TRADE. Validate untrusted broker payloads (types, pagination, timestamps, IDs, quantities, cost bases, duplicates) before publishing. Selecting groups/lots or running the optimizer never submits an order.

## 4. Relational persistence model

### 4.1 Principles

- Maintain **one latest complete broker state** for the single managed account, replaced atomically per successful sync generation—no time-series quote/position/lot snapshots on every sync.
- Preserve (a) broker transaction history needed for 30-day wash restrictions and (b) immutable frozen input bundles for saved optimizer runs (policy, positions/lots, cash, actual quote prices and provenance, exposures, wash history, solver settings, and checksums). A confirmed Activity reset deletes all `activity_event` and `optimizer_run` rows in one SQLite transaction; FK cascades remove saved groups, legs, and baskets. It creates no audit event and leaves broker transactions, current account/portfolio/pricing state, and policy intact.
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
| `policy` | Singleton row (`id = 1`); all 18 settings + `us_etf_target_pct` + `save_token`. Exact decimal text for rates/money/weights; integer batch caps |
| `policy_sleeve` | Child of `policy`; `sleeve_key`, `name`, `sort_order`, `target_pct`, `drift_band_pp`, `is_direct_index_container`, `is_cash_sleeve`. Exactly one US DI container, at most one cash sleeve (partial unique indexes), targets sum to exact `100` |
| `policy_allowed_security` | Ordered replacement ETFs per sleeve (`(sleeve_id, ticker)` PK, unique `ticker` across sleeves, ascending `priority`). Referenced security must be an ETF; rejects `VB`/`VXF` |
| `optimizer_run` | Run ID, as-of date, source generation, solver metadata/status, metrics/warnings, input fingerprint, and immutable frozen JSON inputs including the exact quote inputs. Run Optimizer never writes current quote rows. |
| `recommendation_group` | Run FK, rank, economic intent type, sleeve key, rationale, tax/exposure/count deltas, dependency/selection state |
| `recommendation_leg` | Canonical run-level BUY or consolidated ticker SELL leg; account, security, shares, unit price, realized ST/LT P/L, sequence |
| `recommendation_group_leg` | Join table `(group_id, leg_id)` allowing a consolidated leg to be shared across groups |
| `recommendation_selected_lot` | Child rows of SELL legs (`(leg_id, broker_lot_id)` unique); exact shares, acquired date, unit basis/realized P/L reports, ST/LT term, selected flag |
| `activity_event` | User-resettable audit history for sync, policy, run, selection, and future order/reconciliation events with correlation ID and JSON details |
| *Planned (deferred)* | `order_record` and `order_fill` tables will be added when manual order placement is implemented |

### 4.3 Authoritative lot basis & precision

- E\*TRADE `PositionLot.totalCost` (`current_tax_lot.broker_total_cost_usd`) is authoritative for a lot's remaining shares. Full sales realize `totalCost` exactly; partial sales allocate `totalCost * shares_sold / remainingQty` using exact rational arithmetic. Legacy rows without `broker_total_cost_usd` fall back to `adjusted_unit_basis_usd`.
- Exact rational values govern candidate screening, wash classification, IRS tax netting, and independent validation. Nonterminating per-share basis and realized P/L reports use deterministic 12-place half-even conversion and emit `lot_unit_basis_approximate` / `nonterminating_lot_realized_pl_reported_to_12_decimal_places`; position-derived price/P&L uses the same report conversion. `position_value_mark_estimated` marks every same-generation holding-derived price, including terminating marks. Rounded reports never decide feasibility.

### 4.4 Policy defaults & holding resolution

- **Defaults:** tax rates `null`; carryforwards and YTD realized `0`; `target_retained_net_loss_usd = 3000.00`; `gain_budget_usd = 0`; `max_incremental_tax_cost_usd = null`; batch limits `10` tickers / `20` lots / `12` total orders; TLH thresholds `3.0` pp and `$100.00`; four objective weights `1.0`; `us_etf_target_pct = 100`. Fixed model constants (not stored): `$3,000` ordinary-income deduction limit and `0.50` carryforward discount factor.
- **Validation & saves:** `PUT /api/v1/policy` atomically validates and replaces the singleton policy and children. Targets must sum to exact `100` (no epsilon). Valid saves may insert missing `security` rows for validated replacement ETF tickers in the same transaction without altering existing security classifications. Reject cross-sleeve duplicates, `VB`/`VXF` in replacement lists, and unresolved noncash holdings; failed saves perform zero writes.
- **Pricing (d-0064):** New E*TRADE runs and Overview use validated cached last-trade prices. Held value is exact last synced shares × that price; the persisted broker position value is not a fallback. New runs freeze the inputs with `etrade_market_quotes_v1`; retain historical pricing modes and never reprice saved runs. Other sources keep their existing mark derivation. Overview reports quote source, broker UTC time/status, independent price publication time, and missing held symbols; aggregate valuation and allocation are unavailable if any held mark is missing.

## 5. E\*TRADE adapter & ETF look-through providers

### 5.1 Single-account E\*TRADE OAuth 1.0a (`oob`)

- Configured via `ETRADE_CONSUMER_KEY`, `ETRADE_CONSUMER_SECRET`, and optional `ETRADE_ACCOUNT_ID_KEY` in process environment (e.g. `uvicorn --env-file .env`). App construction, startup, and local status GETs never contact E\*TRADE.
- `POST /api/v1/auth/etrade/start` fetches a temporary request token (`oauth_callback="oob"`) and returns `{authorize_url}`.
- `POST /api/v1/auth/etrade/verify` exchanges the user's `oauth_verifier` for an access token/secret held in backend process memory only (discarded on shutdown). Authentication does not create a durable account binding; first binding publishes atomically on the first complete sync.
- E\*TRADE tokens idle-timeout after 2 hours (auto-renew via `GET /oauth/renew_access_token` when idle > 90 min) and hard-expire at midnight US Eastern. `GET /api/v1/auth/etrade/status` reports live session state.
- E\*TRADE `accountName` is display-only (blank/absent falls back to `"E*TRADE account"`).

### 5.2 Read sync & publication (`POST /api/v1/portfolio/sync`)

- Single publication seam: fetch and resolve the account, then fetch transaction history with `startDate` 30 calendar days before the current Eastern date and no `endDate` query parameter, then balances, and finally paginated positions and exact per-position lots from `/accounts/{accountIdKey}/portfolio/{positionId}` (`PositionLotsResponse.PositionLot`, spaced ≥ 0.5s apart via monotonic clock; never rely on `lotsRequired=true`). After the snapshot is fetched, load the active policy and eligible security records in a short read session; request only eligible, unheld configured tradable fund BUY candidates with a valid assignment. Validate with `get_quotes((), tickers)` using the existing signed read transport (≤25 symbols per batch) and `detailFlag=FUNDAMENTAL`. Require a valid broker UTC epoch timestamp and a finite positive `Fundamental.lastTrade`; store it as the mark without bid or ask. Successful quote responses with usable prices are accepted without a quote-status or age gate, including nights and weekends, with no warning. Persist accepted quotes to `current_quote` in the same atomic generation publication; failures preserve the prior snapshot. Keep `coverage.quotes` false because it describes held quote coverage. Overlapping pages retain the last decoded row per transaction ID; skip rows with a broker trade date after the local history end date (the current Eastern date during normal sync) before computing coverage or actual date extrema and before publication, while per-page row-count checks, fixed-path marker validation, repeated-marker detection, and termination checks remain enforced. Ignore `totalCount`: E*TRADE can report a query total on the first page and a page total on subsequent pages.
- Resolve the account, then fetch transaction history with `startDate` 30 calendar days before the current Eastern date and no `endDate`, then balances, paginated positions and exact per-position lots from `/accounts/{accountIdKey}/portfolio/{positionId}` (`PositionLotsResponse.PositionLot`, spaced ≥ 0.5s apart via monotonic clock; never rely on `lotsRequired=true`). After validating the snapshot, collect every published holding and eligible unheld configured tradable fund BUY candidate with a valid assignment. Fetch their quotes as the final broker read and publish them with the snapshot, or retain the prior complete data on failure. Overlapping transaction pages retain the last decoded row per ID; skip rows dated after the local history end date before computing coverage or date extrema and publishing. Retain per-page row-count, fixed-path marker, repeated-marker and termination checks. Ignore `totalCount` (query total or page total).
- Transaction history follows validated continuations without a fixed page limit. The portfolio pagination limit is unchanged.
- If a listed position's individual lot-detail request has a non-auth HTTP or transport failure, or returns no detail/empty lots, log the ticker and reason and omit that position and its lots from this sync. Continue with subsequent positions after the existing request retries and pacing. Authentication/session failures (including HTTP 401/403), portfolio/account-wide read failures, required-quote failures, malformed returned detail/lot rows, exact-basis failures, and position/lot reconciliation mismatches remain fail-closed and preserve the prior generation. Validate duplicate position IDs and tickers before attempting detail, so an unavailable duplicate still fails validation. Never reuse old lots or synthesize prices/basis for an omitted position.

- The successful endpoint response includes `omitted_tickers: string[]` (empty when none). This response-only metadata is not persisted. The published current portfolio is the filtered atomic snapshot with complete state and unchanged coverage requirements; Overview uses `lastSync` for the warning, while recommendations, basket review, and exports receive no warning or new restriction. Each sync retries every holding currently listed by E*TRADE.
- For E*TRADE CASH account balances, use `Computed.cashAvailableForInvestment` for account cash and `Computed.settledCashForInvestment` for settled buying power; do not use `Computed.cashBalance` (which can be negative). If `BalanceResponse.asOfDate` is absent, use the balance response receipt time as snapshot as-of and leave the optional broker as-of metadata unset; validate a broker timestamp when supplied.
- Require complete coverage of the local transaction history window. A retained row dated before the requested start date fails coverage; never infer coverage from returned-row extrema.
- For `Product.securityType = EQ`, classify `securitySubType = ETF` as `ETF` and every other or absent subtype as `EQUITY`. Retain otherwise complete positions with a missing or unsupported `securityType` as `UNCLASSIFIED`; never infer classification from other identifiers. Unclassified holdings remain unassigned and block new optimizer runs/re-solves while current, without invalidating saved-run reads.
- Validate all payloads, quantities, and exact cost basis before writing; publish the entire generation in one serialized immediate SQLite transaction. Any fetch/validation failure preserves the prior complete generation.
- The latest accepted sync attempt's start (`sync_state.last_attempted_at`) drives the lot cache status and prevents delayed older failures from replacing current sync errors. Clearing Activity does not change it or the published generation's timestamps.
- `GET /api/v1/lots` is strictly read-only and reconciles embedded cache/freshness metadata directly from persisted positions, lots, account, and `sync_state`.
For the Tax Lots page only, when displaying a legacy quote-free E*TRADE snapshot, derive current price from a matching current-generation position only when its shares, value, and as-of match are usable; compute lot P/L from the exact ratio and lot basis, and add `position_value_mark_estimated`. This does not advertise quote coverage.
- **Price-only publication** (`POST /api/v1/portfolio/refresh-prices`): Read the published holdings/generation in a short SQLite session; fetch only their distinct symbols. For both manual actions, reuse authenticated `get_quotes((), tickers)` with at most 25 symbols per batch and `detailFlag=FUNDAMENTAL`. Require complete coverage and a finite positive `Fundamental.lastTrade` with valid broker UTC epoch seconds; store the broker status without a status or age gate. After HTTP, serialize the write and verify the captured holdings generation and price publication time still match; full sync also rechecks the policy token. Price-only success replaces only held quote rows, updates held quote coverage and returns `prices_updated_at`. No quantities, lots, cash, transaction history, unheld quotes or full-sync timestamps change. Failed or superseded reads leave prior prices intact.
- Treat E*TRADE `PositionLot.remainingQty` as the sole lot quantity for optimizer planning and persist it as `CurrentTaxLot.shares`; do not map `availableQty` or infer order reservations. It is only a planning ceiling, not broker-verified executable quantity or a reservation check; any future execution workflow must recheck broker state. Frozen run bundles carry `lot_quantity_authority: "remainingQty"`.

### 5.3 ETF look-through market data (`services/market_data.py`, `ishares_market_data.py`, `exposure_cache.py`)

Cached in `security_exposure` (valid up to 95 days) so optimization never makes network calls:

- **Vanguard (`provider='vanguard'`):** `https://advisors.vanguard.com/investments/products/api/funds/{FUND_ID}/holdings/latest`. Parse `latestEffectiveDate` and `percentOfFunds` from `equity` and `fixedIncome` arrays. Keep equity `sector` (industry labels) separate from policy sleeves; never renormalize partial coverage or include overlapping reserve sections.
- **iShares ITOT (`provider='ishares'`):** `https://www.ishares.com/us/products/239724/ishares-core-s-p-total-u-s-stock-market-etf/latest-holdings.csv`. Compute equity-sleeve weights from positive equity `Market Value` divided by total positive equity `Market Value` (not the rounded `Weight (%)` column). Exclude non-equity rows; keep unmatched eligible equities in the denominator and report coverage gaps without rescaling. Other iShares ETFs (e.g., `DGRO`, `IEMG`, `MUB`) must not inherit ITOT's parser without separate verification.
- **Local CSV fallback (`provider='manual_csv'`):** Supported for ETFs without public endpoints (e.g., `SCHD`, `SCHF`).
- **Default registration:** The standard app configures canonical credential-free ITOT refresh with an app-owned `httpx.Client` (10s timeout, redirects disabled). Refresh remains manual; startup, cache reads, and portfolio sync make no iShares requests. Injected exposure sources (including an explicitly empty source list), client, and clock remain authoritative; mixed-provider configurations retain their existing behavior.

### 5.4 Broker order writes (deferred)

`POST /api/v1/orders/{leg_id}/preview` and `POST /api/v1/orders/{leg_id}/submit` currently fail closed with HTTP `503`. Future implementation requires fresh pre-order validation, exact per-order fingerprint + affirmative approval, idempotent submission, and fill/lot reconciliation.

## 6. Tax-aware joint optimizer

### 6.1 Candidate generation

Loads current lot remaining quantities, exact basis, cash, saved policy, cached look-through exposures, and wash-sale restrictions. With E*TRADE, use the latest accepted held and eligible unheld quote rows associated with the published generation, without broker access or an age check. Missing held marks direct the user to Refresh Prices; missing eligible unheld marks require Sync Portfolio. Solver and independent validation share mark derivation. Freeze mark provenance and price publication time; recheck them with the current generation/policy before publishing or re-solving. Existing saved runs remain read-only with their original prices if inputs change. Exclude ineligible candidates and refuse to run without a saved policy or while any current noncash holding is `UNCLASSIFIED` or unresolved.

E*TRADE SELL positions and lots must match the frozen full-sync generation and must not be dated after its completion. The account as-of remains the balance timestamp; holdings read after the balance within that generation are not stale. A later quote timestamp does not imply later quantities.

Generates four candidate types: stock loss harvests, gain-aware stock/small-lot cleanup exits into sleeve ETFs, approved ETF swaps, and sleeve-drift / `0%`-target sleeve exits. **No minimum sell-notional filter:** small legacy/DRIP lots are desirable cleanup candidates. Apply `min_tlh_loss_pct` and `min_tlh_loss_usd` only to TLH screening (tested on exact ratios), without blocking cleanup within `gain_budget_usd` or out-of-band drift repair. Return no trades if no valid basket improves the configured objective over the no-trade baseline.

For a given basket, select at most one BUY candidate per sleeve: the first ETF in saved order after excluding tickers blocked by executed or proposed loss sales. Select by rank before checking tradability or marks. If the selected ticker cannot be bought, do not fall through to a lower rank for tradability, missing marks, score, funding, or share-increment rounding. An ETF TLH SELL requires a positive BUY of the selected wash-sale-eligible alternative from the entire saved sleeve list, excluding the harvested fund.
Apply §7 during screening. Review-only gaps neither remove candidates nor trigger ETF fallback, wash exclusions or harvest-depth variants. Preserve saved rank, required positive ETF replacements and all independent feasibility constraints.

### 6.2 Exact IRS ST/LT tax netting (`domain/tax.py` & `optimizer/core.py`)

Decision variables: $s_l \in [0, \text{remaining}_l]$ (shares sold from lot $l$), $b_i \ge 0$ (shares bought of allowed security $i$), no short positions. Post-trade shares $q'_i = q_i - \sum_{l \in \text{lots}(i)} s_l + b_i$.

Realized lot P/L uses exact basis allocation: $g_l = s_l p_i - B_l (s_l / q_l)$ (exact $B_l$ on full sale; $s_l (p_i - \text{unit\_basis}_l)$ if legacy lot omits $B_l$).

Pre-trade baseline net ST/LT positions (negative = net loss):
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

**Region enumeration:** Because $T(S, L)$ is not globally convex, enumerate its bounded affine regions (ST/LT sign, cross-netting, $3,000 deduction, and retained-loss breakpoints). Solve each feasible region as a convex CVXPY/OSQP subproblem (CLARABEL fallback) under the shared deadline, then compare independently validated rounded baskets using the exact `Decimal`/rational objective (including no-trade). Rounding may cross a region boundary; always recompute exact tax afterward.

### 6.3 Drift bounds, objective, and exposure

For each sleeve $s$ with target $w_s^*$, drift band $\pm \delta_s$, and current weight $w_s^{\text{cur}}$ (over total economic portfolio including cash):

- **Hard non-worsening bound:** $w_s^{\text{post}} \in [\min(w_s^{\text{cur}}, w_s^* - \delta_s),\; \max(w_s^{\text{cur}}, w_s^* + \delta_s)]$.
- **Soft band slack:** $\xi_s \ge |w_s^{\text{post}} - w_s^*| - \delta_s$, $\xi_s \ge 0$.
- **Conceptual objective** (using the four configured weights):
  $$\min\; \lambda_{\text{band}} \sum_s \xi_s + \lambda_{\text{alloc}} \sum_s (w_s^{\text{post}} - w_s^*)^2 + \lambda_{\text{tax}} \cdot \text{IncrementalTaxCost} - \lambda_{\text{cleanup}} \cdot \text{CleanupReward}$$
- Hard bounds enforce remaining lot shares, single-account settled cash, wash-sale exclusions, allowed ETFs, `gain_budget_usd`, `max_incremental_tax_cost_usd`, and batch limits.
- Per basket, `gain_budget_usd` caps $\sum_l \max(0, g_l)$ across individual sold lots. Do not offset negative $g_l$, YTD losses, or carryforwards. A zero cap excludes every appreciated-lot sale; a positive cap is inclusive; `null` leaves this bound unset. Independently, `max_incremental_tax_cost_usd` caps $T(S_1,L_1)-T(S_0,L_0)$. A zero tax-cost cap allows appreciated-lot sales if that difference is nonpositive and the gain budget and other hard bounds allow them.
- SELL legs use exact positive lot-attributed quantities up to each frozen remaining balance (full exits are preferred, not required); BUY quantities must be exact multiples of 0.01 shares.
- Cached ETF look-through is for analysis and reporting only. Use ITOT as a benchmark for US direct-indexing overlap analysis, not as a substitute for other funds' holdings. Missing, stale, or partial constituent coverage does not affect recommendation eligibility or validation. Omit numerical tracking error when benchmark inputs are incomplete.

### 6.4 Two-pass small-batch solve, validation, and timeout

1. **Pass 1 — Full-portfolio screening (`< 1s` target):** Vectorized score of all lots and eligible ETF swaps by tax savings, drift repair, and full-position/small-lot cleanup value.
2. **Pass 2 — Exact joint solve on top-$K$ batch (`< 3s` target):** Select top candidates up to `max_sell_tickers_per_batch`, `max_sell_lots_per_batch`, and `max_total_orders_per_batch`; lock unselected securities to zero and solve jointly with replacement ETF buys across $T(S, L)$ affine regions.
   - For a fresh solve, decide harvest-depth variants up front from the single greedy screen's loss signature, only in sleeves where screened losses conflict with the preferred BUY. A variant restricts the screened loss-sale candidates in those sleeves to represent a different depth of wash exclusions in saved rank order. Evaluate at most four harvest-depth variants per fresh solve using the same tax-region loop and quantity repair. If the cap or shared deadline prevents evaluating all planned variants, report a warning and `search_incomplete` rather than claiming the search completed; the worker timeout rule below still applies.
3. **Quantity repair & consolidation (`< 2s` target):** Keep exact per-lot SELL quantities within remaining-share/position caps (preferring full lot exits but allowing partial amounts), floor BUYs to 0.01-share increments, and repair the continuous solution against exact owner validation. Consolidate multi-lot sells of the same ticker into one `SELL` `recommendation_leg` with explicit `selected_lots`. This bounded repair is not an exhaustive share-quantity search.
4. **Independent validation:** `app.domain.portfolio_accounting.evaluate_portfolio()` + `app.optimizer.validation` independently recompute exact rational/Decimal cash, tax netting, wash rules, drift bounds, and remaining lot quantities from the frozen `FinancialInputs` (never trusting solver totals). Never publish an unvalidated basket.
   - For both fresh solves and frozen-input group re-solves, the exact owner validator derives proposed wash exclusions from the actual rounded basket, not the screen's loss signature. Enforce §6.1 against that basket: reject a BUY at the wrong rank, split BUYs across tickers within one sleeve, or an ETF TLH SELL without its required positive replacement BUY. Screened but unsold lots must not trigger fallback.
   - Recompute §7 for the final exact basket on fresh solves and authorized group re-solves. Reject blocking conflicts, not review-only gaps. Derive notices only from included actions, associating shared legs with each affected owning group and retaining exact lot attribution. Do not reuse rejected-candidate diagnostics as group or run warnings.
5. **Group re-solve:** Selecting optimizer-produced recommendation groups re-runs Pass 2 + quantity repair using the exact source lots owned by those groups to resize replacement BUY legs from frozen inputs, including E*TRADE candidate quotes, followed by independent validation. Lots are not manually selectable. No quote request occurs during review.
6. **Worker isolation & 10s deadline:** Computation runs in a supervised worker process (`ProcessSupervisor`, bounded concurrency) with a monotonic `10.0s` deadline passed into native solver time limits. Overrun workers are terminated and reaped; only the request owner writes to SQLite and rejects late/stale results. If the deadline expires without a validated basket, persist and return `status = "timeout"`.

## 7. Wash-sale implementation (`domain/wash.py`, `services/wash_sales.py`)

Wash-sale verdicts are computed functions over `current_tax_lot`, `broker_transaction`, and the proposed basket (no separate `wash_sale_assessment` or identity-graph table):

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
| `GET /api/v1/auth/etrade/status` | In-memory E\*TRADE OAuth session and expiry status (`account_id_key` is always `null`) |
| `POST /api/v1/auth/etrade/start` | Fetch OAuth 1.0a request token (`oob`) and return `authorize_url` |
| `POST /api/v1/auth/etrade/verify` | Exchange `oauth_verifier` for in-memory access credentials |
| `POST /api/v1/portfolio/sync` | Run read-only E*TRADE sync, including held and eligible unheld quotes, and atomically publish one complete generation; returns `{generation, status: "complete", as_of, coverage, account, omitted_tickers: string[]}` |
| `POST /api/v1/portfolio/refresh-prices` | Refresh only already-published held quotes; returns `{prices_updated_at}` on success without advancing the portfolio generation. |
| `GET /api/v1/portfolio` | Current positions, cash, resolved sleeve totals, sync metadata, and nullable `us_transition` |
| `GET /api/v1/lots` | Server-driven search (`ticker`, `term`, `fractional`, `search`), sort, and pagination (`offset`, `limit` 1–500) plus embedded read-only cache/freshness metadata |
| `GET /api/v1/market-data/exposures/cache` | Read SQLite exposure cache status list (never fetches; `[]` if unconfigured) |
| `POST /api/v1/market-data/exposures/refresh` | Bodyless manual refresh of configured look-through sources (`503` if unconfigured) |
| `GET /api/v1/policy` | Returns `{policy: <saved or null>, defaults}` + strong `ETag` when saved; performs zero writes |
| `PUT /api/v1/policy` | Validates and atomically replaces singleton policy and sleeves; returns `200 {policy}` + `ETag`, or `422` with structured `details.errors` (zero writes on error) |
| `POST /api/v1/optimizer/runs` | Runs 2-pass optimizer in supervised worker (`10s` budget); returns `201` with `OptimizerRecommendationsResponse` |
| `GET /api/v1/optimizer/runs/{run_id}/recommendations` | Authoritative read of persisted run metrics, frozen context, groups, and consolidated legs (`selected_lots`) |
| `POST /api/v1/optimizer/runs/{run_id}/selection` | Re-solves replacement BUY legs and revalidates for selected optimizer-produced recommendation groups |
| `GET /api/v1/optimizer/runs/{run_id}/export` | Downloads `json` or `csv` (`format` query) with run, policy, as-of, exact lot IDs, and warnings |
| `GET /api/v1/wash-sales` | Managed-account wash history, active/proposed restrictions, and next eligible dates |
| `GET /api/v1/activity` | Filterable activity history for syncs, policy saves, and optimizer runs and basket selections |
| `DELETE /api/v1/activity` | Bodyless, unfiltered full reset; returns `204` after one transaction deletes every activity event and saved optimizer run/basket |
| `POST /api/v1/orders/{leg_id}/preview` | Currently disabled (`503 order_workflow_unavailable`) |
| `POST /api/v1/orders/{leg_id}/submit` | Currently disabled (`503 order_workflow_unavailable`) |
For optimizer run creation, recommendation reads and selection responses, carry manual wash review on affected groups, not in run warnings. Preserve group and leg association, ticker, side, affected SELL lot IDs, reason, proposed date, verified interval, uncovered interval(s) and verification instruction. Persist the validated result with the basket; reopening must not consult current history. Replace notices on successful authorized re-solve, not on failed selection. Preserve group association in CSV and JSON exports. Do not backfill historical baskets or interpret absent wash notices as clearance; unsaved-run formats are not surfaced by history or optimizer read/export routes. `DELETE /api/v1/activity` accepts no filter parameters, clears every event and saved run/basket regardless of the current Activity query, uses SQLite foreign-key cascades for child rows, and records no audit event. Broker transactions/wash history, current account/portfolio/pricing data, sync status, and policy remain.

## 9. Frontend contract

- Six routes in `frontend/src/router/routes.ts`: `/` (Overview), `/recommendations`, `/lots`, `/policy`, `/wash-sales`, `/activity`.
- Built with Vue 3, shadcn-vue, and Tailwind CSS 4; Pinia stores manage API state, unsaved policy form edits, and run selection; `services/api.ts` is the sole typed HTTP layer.
- `ActivityPage.vue` uses an accessible destructive confirmation before full reset; success clears cached filtered/paginated events and active/saved review state, while failure preserves them and uses the standard API error alert.
- `USAllocationTransition.vue` displays Current, Proposed Basket, and Policy Target states with explicit whole-portfolio vs. within-US labels.
- `PolicyPage.vue` edits locally and submits the complete policy atomically to `PUT /api/v1/policy`, surfacing structured `422` field/sleeve errors inline.
- `RecommendationsPage.vue` triggers backend re-solves only for optimizer-produced recommendation group selection (never manual lot picks or independent BUY toggles). `TaxLotsPage.vue` is read-only for selection and may display which optimizer-selected lots appear in the loaded run.
- Render manual wash review with the affected trade groups in Recommendations and basket review per Functional §4.1. Keep rejected-candidate diagnostics out of the header without suppressing genuine run-level warnings or no-trade explanations.

## 10. Local boundary, logging, and operations

- **Local binding & CORS:** Backend binds to `127.0.0.1`. State-changing requests (`POST`/`PUT`/`PATCH`/`DELETE`) require a loopback `Host` (`localhost`, `127.0.0.1`, `::1`); browser writes with an `Origin` header must match the same origin or configured Vite dev origins (`localhost`/`127.0.0.1` on ports `9000` and `5173`). CORS exposes `ETag` and disables credentials.
- **Unrestricted local backend logging:** This is a single-user local application. Backend logs are unrestricted and may log full E\*TRADE HTTP requests, responses, headers, and payloads to aid debugging.
- **Git & local storage hygiene:** Keep `backend/.env`, `backend/data/` (SQLite DB and backups), real credentials, and exported account files out of Git. Protect local DB and `.env` with OS user file permissions.
- **Migrations:** Schema changes go through Alembic scripts in `backend/migrations/versions/` and run automatically on startup (and via `uv run alembic upgrade head`).
  Migration `0003_remove_group_annotations` removes obsolete recommendation-group annotation columns from older databases that still have them, without deleting recommendation rows (historical approval: `d-0050`).

## 11. Verification & testing

- **Automated tests (local):**
  - *Unit & property tests:* exact 100% policy validation, holding resolution (`VB`/`VXF`, `UNCLASSIFIED`), exact rational/Decimal lot basis, IRS ST/LT tax netting and region boundaries, 30-day wash rules, funding/cash accounting.
  - *Optimizer & benchmarks:* small-batch limits, small-lot cleanup, non-worsening drift slack, multi-lot consolidation, independent Decimal validation, timeout/infeasible/no-trade handling, subset re-solve, and ~460-security / 2,500-lot performance within `10.0s`.
  - *API, persistence & UI:* Alembic migration upgrade, atomic policy saves, OpenAPI/TypeScript contract sync, Vitest unit/store tests, and Playwright E2E flows against a temporary local SQLite backend.
- **Wash review examples (synthetic):** For D = December 13 and verified November 6–December 6 coverage, the required window is November 13–December 13 inclusive. With no other blocker, flag December 7–13 on an affected loss SELL and preferred BUY; do not switch ETF rank. A breakeven SELL alone gets no notice.
- With the same gap, a known recent acquisition not fully disposed of blocks the affected loss sale. Proven full disposal in the same group removes that conflict, not the date-gap notice. An executed loss still within its restriction or a proposed same-ticker loss blocks the BUY despite the gap. Unknown executed loss attribution remains distinct from a missing date.
- Complete verified coverage with no conflict produces no review notice. A failed sync cannot publish. Removing the only affected action on a permitted re-solve removes its notice; reopening or exporting a saved basket retains the notices belonging to that basket.
- **Human verification (live external connections):** Real E\*TRADE OAuth, portfolio/lot/transaction sync, Vanguard/iShares market-data fetches, and future broker order placement **must be tested manually by a human against live endpoints**.

## 12. References

- SQLite WAL: https://www.sqlite.org/wal.html
- Vite: https://vite.dev/guide/ · shadcn-vue: https://www.shadcn-vue.com/docs/introduction.html · uv: https://docs.astral.sh/uv/guides/projects/
- CVXPY: https://www.cvxpy.org/ · OSQP: https://osqp.org/
- E\*TRADE Portfolio & Order APIs: https://apisb.etrade.com/docs/api/account/api-portfolio-v1.html · https://apisb.etrade.com/docs/api/market/api-quote-v1.html · https://apisb.etrade.com/docs/api/order/api-order-v1.html
- Vanguard Holdings API: `https://advisors.vanguard.com/investments/products/api/funds/{FUND_ID}/holdings/latest`
- iShares ITOT Holdings CSV: https://www.ishares.com/us/products/239724/ishares-core-s-p-total-u-s-stock-market-etf/latest-holdings.csv
