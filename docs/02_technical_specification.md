# Portfolio Optimizer — Technical Specification

**Version:** 1.3 · **Date:** 2026-11-05  
**Authority:** `01_functional_specification.md` defines financial behavior; this specification defines implementation. `portfolio_tax_optimizer_reference.html` controls visual design only. `AGENTS.md` defines agent workflow.

## 1. Architecture decision record

| Concern      | Decision                                                                     | Reason                                                    |
| ------------ | ---------------------------------------------------------------------------- | --------------------------------------------------------- |
| Deployment   | Local-only, single-user, **single-account** Linux workstation (`127.0.0.1`)  | No online distribution, multi-account routing or admin    |
| Frontend     | Vue 3, TypeScript, standalone Vite, shadcn-vue, Tailwind CSS 4, Pinia, Vue Router, TanStack Query/Table/Form/Charts                   | Responsive, data-dense trade review without React         |
| Backend      | Standard CPython **3.14** (fallback 3.13), FastAPI, Pydantic v2              | Typed, testable financial services and API                |
| Environment  | Existing mise; uv installed via mise; backend `.venv` managed by uv          | Reproducible setup                                        |
| Database     | **SQLite**, SQLAlchemy 2, Alembic                                            | Durable relational storage with minimal administration    |
| Computation  | NumPy, SciPy, Polars                                                         | Vectorized screening and numerical transforms             |
| Optimization | CVXPY + OSQP primary; CLARABEL fallback; HiGHS for limited discrete problems | Sparse convex solves and selective integrality            |
| Broker       | E*TRADE OAuth 1.0a (`oob`) adapter and deterministic fake adapter            | Single-account isolation, manual-order safety             |
| Testing      | Pytest/Hypothesis, Vitest/Vue Test Utils, browser smoke tests                | Finance/UX correctness and solver benchmarks              |

Use a **modular monolith** managing **one configured E*TRADE brokerage account**. No microservices, message queues, multi-year planner, PostgreSQL, Docker or DB-inspection product feature. Optimizer solves run off the FastAPI event loop in a bounded, supervised worker process with solver-native time limits and deadline enforcement (§6.5) with a **10.0-second timeout budget (`SOLVER_TIMEOUT_SECONDS = 10.0`)** and return synchronously in the HTTP response (see §8). Keep standard (GIL-enabled) Python 3.14; verify dependency installation via `uv sync` on the development Linux machine.

**PyPortfolioOpt:** Do not make it a core dependency. Its discrete-allocation utilities target ticker weights; they do not model source tax lots, gains and losses, approval dependencies or wash-sale restrictions. Build tax-lot-aware integerization/repair in this application. It can be used as an optional comparison tool, not as the trade decision-maker.

## 2. Repository layout and module ownership

Illustrative responsibilities; Codex may split or combine files when useful, but should preserve these boundaries. Existing Vite/uv scaffolding must not be regenerated.

```text
portfolio-optimizer/
├── README.md
├── AGENTS.md
├── mise.toml
├── docs/
│   ├── 01_functional_specification.md
│   ├── 02_technical_specification.md
│   └── portfolio_tax_optimizer_reference.html
├── frontend/
│   ├── package.json
│   └── src/
│       ├── layouts/MainLayout.vue
│       ├── pages/
│       │   ├── OverviewPage.vue
│       │   ├── RecommendationsPage.vue
│       │   ├── TaxLotsPage.vue
│       │   ├── PolicyPage.vue
│       │   ├── WashSalesPage.vue
│       │   └── ActivityPage.vue
│       ├── components/
│       │   ├── USAllocationTransition.vue
│       │   ├── AllocationTargets.vue
│       │   ├── TaxProfileEditor.vue
│       │   ├── TradeGroup.vue
│       │   ├── LotTable.vue
│       │   └── OrderReviewDialog.vue
│       ├── stores/{portfolio,policy,recommendations}.ts
│       ├── services/api.ts
│       └── types/api.ts
└── backend/
    ├── pyproject.toml
    ├── uv.lock
    ├── app/
    │   ├── main.py
    │   ├── api/{health,auth,portfolio,policy,runs,recommendations,approval}.py
    │   ├── schemas/               # Pydantic transport DTOs
    │   ├── core/{config,logging,security}.py
    │   ├── domain/{allocation,tax,wash_sales,exposure,orders}.py
    │   ├── db/{models,session,repositories}.py
    │   ├── broker/{protocol,etrade,fake}.py
    │   ├── services/{sync,market_data,policy_validation,reconciliation}.py
    │   └── optimizer/{candidates,model,rounding,validation,ranking}.py
    ├── migrations/
    ├── tests/{unit,integration,optimization,fixtures}/
    └── data/                     # ignored local database and backups
```

API, SQLAlchemy, broker and optimizer concerns should not leak into Vue components. The finance core should be callable and testable without FastAPI: `optimize(portfolio_state, active_policy) -> ranked_trade_groups`.

## 3. Data flow and trust boundaries

```text
 E*TRADE API ──> validated broker adapter ──> atomic single-account state sync
                                                    │
                 current positions/lots/cash/quotes/transactions (SQLite)
                                                    │
 Vanguard JSON + iShares CSV ETF look-through ──────┤ [coverage + freshness]
                                                    ▼
 tax profile + allocation/batch policy ──> candidates + 30d wash-sale checks
                                                    │
                                                    ▼
                     2-pass small-batch optimizer + whole-share/lot repair
                                                    │
                                                    ▼
                         independent Decimal accounting/risk validation
                                                    │
                                                    ▼
                    immutable run inputs + ranked trade groups (SQLite)
                                                    │
                                      FastAPI DTOs ──> Vue/shadcn-vue/Pinia UI
                                                    │
                         user selects group/lot subset; batch re-solve
                                                    │
                                exact order preview + manual approval
                                                    │
                                broker submit, fills, reconciliation
                                                    │
                         refresh current state; invalidate stale groups
```

Only the backend accesses E*TRADE and holds credentials. The UI presents proposals, never arbitrary broker order payloads. Validate untrusted response types, pagination, timestamps, IDs, quantities, cost bases and duplicates. A selection or optimizer run **cannot** place an order.

## 4. Relational persistence model

### 4.1 Principles

Store single-account broker positions, lots, transactions, targets, approved securities, recommendation legs and executed orders in **typed, indexed relational rows**. Add tables as the corresponding features are implemented; choose schema boundaries from entity relationships and integrity requirements.

Maintain **one latest complete broker state** for the single managed account, refreshed atomically after a successful sync. Do not create time-series quote/position/lot snapshots on every sync. Preserve (a) broker transaction history needed for tax restrictions and fills and (b) a **frozen input bundle per actual optimization run** so saved recommendations can be explained and audited after the current state changes. A frozen run-input JSON bundle is appropriate for immutable provenance, not primary data access.

### 4.2 Core tables

| Table                       | Representative typed fields / responsibility                                                                                                                                                                                                                                                                                                                                                                       |
| --------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `account`                   | Single managed E*TRADE account (`broker_account_id_key`, display name, account type/tax treatment, latest cash/settled buying power, active flag)                                                                                                                                                                                                                                                                  |
| `security`                  | Stable internal ID, unique `ticker`, broker identifiers (CUSIP/ISIN when available), `asset_type` (`EQUITY` \| `ETF` \| `UNCLASSIFIED`), `is_completion_etf` (`true` for `VB`/`VXF`), `vanguard_fund_id`, `ishares_holdings_url`, tradability                                                                                                                                                                                                 |
| `current_position`          | `(account_id, security_id)` unique; shares, market value, as-of/sync generation, nullable broker position/product identifiers                                                                                                                                                                                                                                                                                                                                    |
| `current_tax_lot`           | `(account_id, broker_lot_id)` unique; security FK, acquired date, remaining/available shares, adjusted basis, broker wash adjustments, sync generation, nullable broker total-cost/source (E*TRADE total cost is authoritative for remaining shares), acquired-date source and reserved-quantity metadata                                                                                                                                                                                                                                                             |
| `current_quote`             | Security ID unique, bid/ask/last, source, timestamp, quote quality; includes candidate ETFs not held                                                                                                                                                                                                                                                                                                               |
| `broker_transaction`        | Stable broker transaction/order key, account, security, kind, timestamp, shares, amount, acquisition flag, lot attribution where present                                                                                                                                                                                                                                                                           |
| `sync_state`                | Current published generation, start/completion timestamps, account coverage, look-through freshness, last-error summary and completeness status                                                                                                                                                                                                                                                                    |
| `lot_cache_state` | Retained unchanged as an inert legacy table for schema compatibility; runtime does not read or write it. |
| `security_exposure`         | Security, dimension/key (constituent ticker/CUSIP, sector, country, cap/style, etc.), weight, `provider` (`vanguard` \| `ishares` \| `manual_csv`), `as_of_date`; caches ETF look-through weights                                                                                                                                                                                                                  |
| `exposure_cache_state` | `ticker` PK; successful provider/source date/cache time and nonnegative publication revision; latest attempt provider/time/status and sanitized error. Providers: `vanguard`, `ishares`, `manual_csv`; attempt status: `success` or `failure`. |
| `exposure_dimension_coverage` | PK (`ticker`, `dimension`); `ticker` FK to `exposure_cache_state` with cascading delete. Exact decimal covered weight, completeness and provider-universe flags, and counts with `0 <= observed_item_count <= scope_item_count`. |
| `policy`                   | Singleton settings row; `id INTEGER PRIMARY KEY CHECK (id = 1)`; no lifecycle columns. Every monetary/rate/percentage/weight field is stored as canonical exact-decimal `TEXT` (`DecimalText`), never SQLite `NUMERIC`; batch counts are `INTEGER`. Fields:  `short_term_tax_rate`, `long_term_tax_rate` (nullable fractions 0–1, ST >= LT when both set); `st_loss_carryforward_usd`, `lt_loss_carryforward_usd`, `ytd_realized_st_usd`, `ytd_realized_lt_usd`, `target_retained_net_loss_usd`, nullable `gain_budget_usd`, nullable `max_incremental_tax_cost_usd`; `max_sell_tickers_per_batch`, `max_sell_lots_per_batch`, `max_total_orders_per_batch`; `min_tlh_loss_pct`, `min_tlh_loss_usd`; `objective_band_weight`, `objective_allocation_weight`, `objective_tax_weight`, `objective_cleanup_weight`; `us_etf_target_pct`. Defaults: tax rates `null`; loss carryforwards/YTD `0`; retained net loss `3000.00`; gain budget `0`; incremental tax cap `null`; batch limits `10`, `20`, `12`; TLH thresholds `3.0` percentage points and `$100.00`; objective weights `1.0`; US ETF target `100`. Monetary values are USD; percentages are exact decimal percentage points except tax rates, which are fractions. Nonnegative monetary values when present (realized YTD values may be signed); positive integer batch limits; TLH pct `0..100` (`0` disables that threshold); `min_tlh_loss_usd >= 0` (`0` disables); target `0..100`; objective weights nonnegative with positive sum. Fixed model assumptions, not stored: $3,000 ordinary deduction limit and 0.50 carryforward discount factor. `gain_budget_usd=0` disallows appreciated-gain sales; nullable incremental tax cap means uncapped. All fields not marked nullable are NOT NULL. |
| `policy_sleeve`             | `id INTEGER PRIMARY KEY`; `policy_id INTEGER NOT NULL REFERENCES policy(id) ON DELETE CASCADE`; `sleeve_key VARCHAR(64) NOT NULL`; `name VARCHAR(120) NOT NULL`; `sort_order INTEGER NOT NULL`; `target_pct` and `drift_band_pp` exact decimal text NOT NULL in percentage points (target 0..100, drift >=0). `is_direct_index_container BOOLEAN NOT NULL DEFAULT false`; `is_cash_sleeve BOOLEAN NOT NULL DEFAULT false`. Unique `(policy_id, sleeve_key)` and `(policy_id, sort_order)`; ordered by `sort_order`, then `sleeve_key`. Exactly one US direct-index container and at most one cash sleeve per saved policy; a sleeve cannot hold both roles. Enforce at-most-one with partial unique indexes on `policy_id` where the respective role flag is true, and require exactly one US container during policy validation. Sleeve targets sum exactly 100 with no tolerance. |
| `policy_allowed_security`   | `sleeve_id INTEGER NOT NULL REFERENCES policy_sleeve(id) ON DELETE CASCADE`; `ticker VARCHAR(32) NOT NULL` referencing `security.ticker`; `priority INTEGER NOT NULL CHECK (priority >= 0)` (zero-based ordered position). Composite primary key `(sleeve_id, ticker)`; unique `(sleeve_id, priority)`; `UNIQUE(ticker)` (enforcing cross-sleeve uniqueness within the singleton policy); list order is ascending priority. Rows are approved replacement ETF candidates (the referenced security must be an ETF) for that sleeve only; no sub-sleeve or enabled field. `VB` and `VXF` are reserved for direct-indexing resolution and cannot appear in any approved list. |
| `optimizer_run`             | Run ID, as-of, source generation, solver version/status, batch settings used, metrics/warnings, input fingerprint and frozen input bundle. The bundle contains the exact policy settings and ordered sleeve/candidate representation used by that run. It is run-owned immutable JSON provenance, not a foreign key or lookup of mutable singleton policy state; later policy saves cannot alter historical runs. |
| `recommendation_group`      | Run, group rank/type, sleeve key, rationale, estimated benefit, post-trade exposure impact, lot/position count delta, dependency/selection state                                                                                                                                                                                                                                                                   |
| `recommendation_leg` | Canonical run-level BUY/SELL leg; account, security, total shares, estimated unit price, net ST/LT realized gain/loss and leg sequencing. The API presents an array `selected_lots` on SELL legs from typed child rows, not a SQLite JSON column. |
| `recommendation_group_leg` | PK (`group_id`, `leg_id`), cascading FKs to `recommendation_group` and `recommendation_leg`; index on `leg_id`. Allows a consolidated leg to be shared by groups. |
| `recommendation_selected_lot` | Integer `id` PK; `leg_id` FK to `recommendation_leg` with cascading delete; unique (`leg_id`, `broker_lot_id`) and index on `broker_lot_id`. Stores positive exact-decimal shares, acquisition date, adjusted per-share basis and realized P/L report, ST/LT term, and selected flag. Nonterminating reported values use deterministic 12-place half-even rounding after exact internal accounting. |
| `order_record`              | One exact individually approved order; run/leg reference, order fingerprint, approval timestamp, preview/submit IDs, broker status and reconciliation outcome                                                                                                                                                                                                                                                      |
| `order_fill`                | Order FK, broker fill ID, partial/full quantity, price, timestamp and actual lot attribution where reported                                                                                                                                                                                                                                                                                                        |
| `activity_event`            | Append-only sync, policy, run, approval, order and reconciliation events; redacted metadata and correlation ID                                                                                                                                                                                                                                                                                                     |

**Policy semantics and holding resolution:** Objective weights are the four non-null exact-decimal `policy` fields `objective_band_weight`, `objective_allocation_weight`, `objective_tax_weight`, and `objective_cleanup_weight`, each default `1.0`, nonnegative, with positive sum. Each saved policy is a complete singleton replacement; top-level sleeve targets sum exactly to 100% with no epsilon, normalization, hidden cash, or asset-class constants. US ETF target is `us_etf_target_pct`; US direct-indexing target is exactly `100 - us_etf_target_pct`. Resolve only classified held assets in two tiers; `UNCLASSIFIED` holdings always stay unassigned, are never matched by an approved candidate or completion-ETF label, contribute broker-reported value to account totals, and are excluded from cash and ETF/direct-index exposure. For classified securities: (1) an approved ticker in `policy_allowed_security` maps to its configured sleeve; (2) otherwise, a US equity or reserved completion ETF `VB`/`VXF` maps to the unique US direct-index container. Settled cash maps to the sole cash sleeve when configured, otherwise remains unallocated. There are no holding overrides, nested sleeves, or sub-sleeve assignments. Trades use the exact, context-independent arithmetic midpoint `(bid + ask) / 2`, falling back to `last` when bid/ask is unavailable, with no synthetic spread haircut and `$0` order fee.

A ticker may occur in at most one sleeve’s replacement list. Reject repeated or cross-sleeve assignments on PUT even if the ticker is not currently held; priority only orders candidates within a sleeve. Reject a save if any current noncash holding remains unresolved after applying both tiers. Invalid saves leave the entire saved policy untouched.

Removed schema: `policy_security_override`; revision/activation lifecycle fields; sleeve hierarchy, destination and enable flags; replacement `sub_sleeve_key` and `enabled`; and `ordinary_income_deduction_limit_usd`, `carryforward_loss_discount_factor`, `st_gain_limit_usd`, `lt_gain_limit_usd`, `max_batch_turnover_pct`, `max_sector_drift_pp`.

**Run-owned policy provenance:** Every saved optimizer run freezes the complete policy settings, sleeves, and ordered approved lists as part of its immutable input bundle (along with account/lot balances, quotes, risk/exposure metadata identity, wash-relevant transactions, solver settings and input checksums). The snapshot is owned by the run and must remain readable and unchanged after singleton policy edits; never reconstruct historical context by querying the current policy.
**Implementation boundaries:** `security_exposure` is populated from the Vanguard JSON and iShares CSV look-through adapters (plus deterministic automated-test fixtures); it is not a synthetic factor model. `order_record`/`order_fill` arrive in the last execution phase. Avoid historical `position_snapshot`, `tax_lot_snapshot`, `quote_snapshot`, `wash_sale_assessment`, `corporate_action` and `external_tax_event` subsystems. E*TRADE's adjusted basis/quantities are authoritative; material unexplained changes are surfaced as reconciliation errors, not silently manufactured corporate actions.

### 4.3 Integrity, units and lifecycle

- FKs, unique broker IDs, nonnegative available quantities, positive prices, `CHECK` constraints for enum-like states, and meaningful indexes on `(account_id, security_id)`, `(security_id, transaction_time)`, `(run_id, rank)`, and `(account_id, broker_lot_id)`.
- `security.asset_type` is constrained to `EQUITY`, `ETF`, or `UNCLASSIFIED`. SQLite migration temporarily disables FK enforcement for the table rebuild, preserves referenced rows, then re-enables it and verifies `PRAGMA foreign_key_check`.
- Persist monetary totals in **integer minor units** where valid and adjusted per-share basis/quantities as lossless canonical decimal strings or consistently scaled integers. SQLite `NUMERIC` affinity can store floating point: do **not** assume a SQLAlchemy `Numeric` declaration guarantees exact decimals. Use Python `Decimal` for monetary values and exact rational arithmetic for nonterminating lot-basis allocations and related tax comparisons; `float64` only in solver matrices and independently validate rounded trades.
- E*TRADE `PositionLot.totalCost` is authoritative for the lot's remaining quantity. Retain it in the existing nullable `current_tax_lot.broker_total_cost_usd` field and frozen optimizer input; no schema migration or API shape change is required. Legacy rows/frozen bundles that omit total cost continue to use `adjusted_unit_basis_usd`.
- Compute exact per-share basis as a rational `totalCost / remainingQty`; full-sale basis is exactly `totalCost`, and partial-sale basis is exactly `totalCost * shares_sold / remainingQty`. Use exact rational realized P/L, tax and constraint comparisons through screening and independent validation. Decimal reports preserve terminating values; nonterminating basis/P&L/tax outputs are rounded to 12 decimal places using half-even, with unit-basis `quality_flags` and recommendation warnings identifying rounded reporting. Never use a rounded report for feasibility.
- A complete sync publishes current positions/lots/quotes and the rest of the composite account state as one generation; no partial publication is supported. Positions, lots, balances, history, quotes, and coverage share this generation.
- Full-sync capture and publication remain distinct from long-lived SQLite write transactions, while publication uses the serialized immediate transaction. Failed fetch, validation, or publication retains prior complete financial rows; no cache-revision baseline or second publication seam exists.
- Never hold SQLite writes during broker HTTP calls or optimizer execution.
- `GET /api/v1/lots` embeds a read-only compatibility status reconciled against persisted current positions/lots. Exact quantity coverage is separate from composite-sync completeness; optimizer input still requires both a complete sync and exact current-generation lot coverage. `lot_cache_state` remains inert for schema compatibility.
- The saved singleton policy has no draft, activation, or revision lifecycle. A PUT validates and atomically replaces the complete policy and children; sleeve targets must sum exactly to 100%, with no epsilon, hidden cash, normalization or asset-class constants. Each run preserves its own frozen policy provenance.
- A saved run's frozen input includes account/lot balances, quotes, complete policy snapshot, risk/exposure metadata identity, wash-relevant transactions, solver settings and input checksums. Old runs are read-only; submitted orders always require fresh validation against current state.
Legacy optimizer fingerprints remain compatible only when the complete saved pre-total-cost bundle and its internal fingerprint authenticate, and its fingerprint matches a reconstructed legacy bundle whose source checksum was captured from unmodified inputs before request batch overrides. Source generation, policy revision, trade date and all other current input/identity gates must still match; for every lot, the current authoritative total may be absent or must be finite, nonnegative, and exactly equal to the valid finite, nonnegative legacy unit basis multiplied by positive finite remaining shares. A compatible run is re-solved using current exact inputs; otherwise it is stale.
- Use `PRAGMA journal_mode=WAL`, `foreign_keys=ON`, `busy_timeout=5000` and SQLite's online backup API on local storage. No database exploration tool is an application deliverable.

## 5. E*TRADE adapter, OAuth 1.0a flow, and ETF look-through providers

**Single-account scope:** The backend manages one configured E*TRADE brokerage account (`ETRADE_ACCOUNT_ID_KEY` in `.env`), or durably binds the eligible account selected by a successful complete sync. If `list_accounts` returns multiple accounts, only the configured account is synced and traded.

The broker's `accountName` is a display-only nickname. An absent, blank, or non-text nickname displays as “E*TRADE account”; it does not affect account binding or the requirements for identity and account type.

1. `POST /api/v1/auth/etrade/start`: Backend requests a temporary OAuth 1.0a token from E*TRADE (`GET /oauth/request_token` with `oauth_callback="oob"`), holds the request token secret in backend memory only (never in SQLite or logs), and returns an authorization URL containing only the consumer identifier and temporary request token `{authorize_url: "https://us.etrade.com/e/t/etws/authorize?key=...&token=..."}`.
2. User opens `authorize_url` in their browser, logs in, approves access, and copies the 5–6 character `oauth_verifier` code displayed by E*TRADE.
3. `POST /api/v1/auth/etrade/verify`: Accepts `{verifier}`, exchanges it via `GET /oauth/access_token`, and stores the active access token/secret in backend memory only; the consumer secret, request-token secret and access credentials are never logged or stored in SQLite. Shutdown discards OAuth state, so a restart requires new authorization. OAuth authentication does not establish a durable account binding; first binding occurs only when a successful complete sync atomically publishes the account.
4. **Renewal & expiry:** E*TRADE access tokens go inactive after **2 hours** of idle time (automatically call `GET /oauth/renew_access_token` before sync/preview when idle $>90$ minutes) and hard-expire at **midnight US Eastern** daily. `GET /api/v1/auth/etrade/status` reports live authentication and expiry status.


**Transaction wash-history window:** Each explicit snapshot computes one inclusive `America/New_York` date range from its injected reader clock: today minus 30 calendar days through today, sent as the transaction request's fixed `startDate`/`endDate` bounds. Recompute on every explicit sync; require strict coverage of the requested range and never infer coverage from returned-row extrema or broaden the window.

**Read:** OAuth 1.0a; managed account portfolio, balances/available cash, transaction history and quotes. Page portfolio results until complete, then request every position's lots from the fixed `/accounts/{accountIdKey}/portfolio/{positionId}` detail path and decode only canonical `PositionLotsResponse.PositionLot` records. `lotsRequired=true` has no effect and does not establish inline lot coverage; never treat inline-looking portfolio fields as lots. Start detail requests sequentially at least 0.5 seconds apart using a monotonic clock. Classify `Product.securityType = EQ` without a subtype as equity and `securitySubType = ETF` as ETF. Retain otherwise complete positions with absent or unsupported classification as `UNCLASSIFIED`; do not infer ETF identity from `productId.typeCode` or other identifiers. Preserve exact position/lot identities, quantities, basis and broker-reported market value, including that value in account totals but not cash or ETF/direct-index exposure. Keep unclassified holdings unassigned even when a policy candidate or completion-ETF label would otherwise match. Block new optimizer runs, re-solves and authoritative current-input validation before solving while a current unclassified noncash holding exists; saved runs remain readable as frozen historical data. A failure in any required source read or validation still preserves the previous generation. Transaction classification and coverage semantics remain unchanged. Validate identities, timestamps and exact cost basis; preserve exact broker lot IDs. Keep consumer secrets, request-token secrets, access credentials and verifiers out of browser code, Git and logs; only the consumer identifier and temporary request token appear in the E*TRADE authorization URL. Use `.env` (gitignored) for consumer credentials and keep token material in backend memory only.

**Lot-basis/reporting precision:** `PositionLot.totalCost` is validated as a finite, nonnegative total for remaining shares and persists with the existing atomic sync generation. A nonterminating `totalCost / remainingQty` is converted to a deterministic 12-place half-even unit-basis display and marked `lot_unit_basis_approximate`; the exact total remains authoritative. Sync validation completes before publication, so malformed totals retain the previous generation.

**Unified sync publication:** `POST /api/v1/portfolio/sync` is the only portfolio publication seam. It fetches canonical position details and lots before writes, validates exact quantity and provenance, and atomically publishes a complete coherent generation. `GET /api/v1/lots` is read-only and embeds compatibility status reconciled from persisted positions, lots, account, and `SyncState`; incomplete syncs do not publish provenance. `lot_cache_state` is retained unchanged but inert. No second lot-cache routes or partial publication lifecycle exist.

**ETF Look-Through Market Data (`services/market_data.py`):**
To evaluate US sleeve overlap (e.g., ~450 direct-indexed stocks + `VB`/`VXF` completion vs. `VTI`/`ITOT` benchmark) and ETF constituent/sector exposures without live network calls during optimization, `services/market_data.py` fetches and caches constituent holdings in `security_exposure`:
- **Vanguard ETFs (`VTI`, `VB`, `VXF`, `VIG`, `VEA`, `VWO`, `VTEB` — updated quarterly):**
  Fetch JSON from `https://advisors.vanguard.com/investments/products/api/funds/{FUND_ID}/holdings/latest` using the configured Vanguard `FUND_ID`. Read the `latestEffectiveDate` object key and parse constituent identifiers and reported `percentOfFunds` from its `equity` and `fixedIncome` arrays for look-through exposure (`provider='vanguard'`). The equity `sector` field holds industry labels; keep these separate from policy sectors. No size field was observed. Do not infer unavailable classifications or weights, renormalize partial coverage, or add overlapping reserve and alternate presentation sections to constituent totals. See decision R1 for the observed contract and scope.
- **iShares ETFs (`ITOT`, `DGRO`, `IEMG`, `MUB`):**
  Fetch ITOT CSV from `https://www.ishares.com/us/products/239724/ishares-core-s-p-total-u-s-stock-market-etf/latest-holdings.csv`. Locate the dated holdings table after the preamble. For ITOT, divide each positive equity `Market Value` by the total positive equity `Market Value` in the file; do not use the rounded `Weight (%)` column. This is the equity-sleeve benchmark, not whole-fund NAV exposure. Exclude cash and all other non-equity positions, but keep unmatched or unclassified eligible equities in the denominator and report their coverage gaps without rescaling mapped exposures. Use `provider='ishares'` for typed exposure rows. See S1 for the observed contract and validation; DGRO, IEMG and MUB remain unverified and must not inherit ITOT's methodology by default.
- **Local CSV fallback & caching:** Support local CSV import/seed fixtures for ETFs without public unauthenticated endpoints (e.g., Schwab `SCHD`, `SCHF`). Cached look-through weights remain valid for up to 95 days unless manually refreshed.

**Exposure cache API (M006-EXPOSURE-CACHE-01):** `POST /api/v1/market-data/exposures/refresh` has no request body and refreshes only the immutable, backend-configured source batch; `GET /api/v1/market-data/exposures/cache` returns that same per-ticker status list from SQLite and never fetches. Neither route accepts a provider URL or filesystem path. Both use the existing local-write middleware and correlation/error envelope. Each status includes ticker, freshness, configured/current provider, source `as_of_date`, independent `cached_at` and `last_attempted_at`, sanitized last-attempt status/code/summary, publication revision, and dimension coverage (`covered_weight` as an exact decimal string, completeness and observed/scope counts). Unconfigured GET returns `[]`; unconfigured refresh returns sanitized HTTP 503. Refresh source failures preserve successful rows and return sanitized errors. Sources, one caller-owned optional HTTP client shared by Vanguard and iShares, and an optional UTC clock are injected through `create_app`; ITOT opt-in creates a transport only for batches without Vanguard, so it does not supply transport for mixed remote batches; default app construction creates no provider clients and performs no fetch. Ordinary reads and optimizer remain SQLite-only.


**Standard local startup opt-in (T1):** Set exactly `PORTFOLIO_ENABLE_ITOT_REFRESH=1` when launching `app.main:app` to configure only canonical ITOT with a credential-free client (10-second timeout; redirects disabled). The client is app-owned and closed with the app lifespan. Construction and startup perform no network request; cache GET remains SQLite-only and only an explicit bodyless refresh POST accesses iShares. Standard startup without the flag remains unconfigured; the flag does not affect broker sync, optimizer or trading.
**Write (final delivery phase):** A user reviews a small batch of ranked groups. Before **each** exact order, refresh relevant cash, quote, security and lots; build a broker preview and show account, side, ticker, whole-share count, order terms and exact sell lot IDs. Obtain **one discrete, contemporaneous, affirmative approval per order**, tied to an order fingerprint and preview; submit only that order with idempotency/retry protection, then reconcile fills and actual lot attribution. Never auto-route a full selected group or continue unattended after partial fills. Recompute dependent trades against refreshed state. Confirm production behavior and E*TRADE account permissions/terms before enabling write mode.

Required adapter methods: `list_accounts`, `fetch_portfolio_with_lots`, `fetch_transactions`, `fetch_balances`, `get_quotes`, then `preview_order`, `submit_approved_order`, `get_order_status`. `FakeBroker` implements the same read and deterministic order-test contract. Live writes fail closed behind a feature flag.

References: https://apisb.etrade.com/docs/api/account/api-portfolio-v1.html ; https://apisb.etrade.com/docs/api/order/api-order-v1.html ; https://developer.etrade.com/support/terms-of-use .

## 6. Tax-aware joint optimizer

### 6.1 Input state and candidate generation

Load current **available** tax-lot quantities, adjusted basis and acquisition date, single-account cash, prices with source/as-of, a valid saved policy with resolved holdings and approved ETF candidates, tax and batch settings, cached look-through and benchmark data, and wash-sale history and restrictions. Exclude pending/reserved shares, stale data and ineligible candidates. Without a saved policy, do not run the optimizer.

Generate four candidate types: individual-stock loss harvests, gain-aware stock and small-lot cleanup exits into VTI/ITOT, allowed ETF pair/triplet swaps, and sleeve-drift / `0%`-target sleeve exit trades. **Do not apply a minimum notional filter to lot/stock sells:** small legacy lots (e.g., historical DRIP lots) and small positions are desirable cleanup candidates that reduce lot and position count when consolidated into replacement ETF buys. Apply `min_tlh_loss_pct` (unrealized loss % of lot market value) and `min_tlh_loss_usd` (unrealized loss USD) to TLH screening without blocking tax-efficient DI→ETF small-lot cleanup (within `gain_budget_usd`) or out-of-band sleeve rebalancing. `gain_budget_usd` solely governs appreciated-gain sales (`0` = block positive-gain lots; `> 0` = cap; `null` = uncapped). Replacement ETF buys are always the default policy; ETF harvesting and `0%`-target sleeve exits are governed by sleeve targets and approved ETF candidates without special-case policy flags. Brokerage data determines current values; configured sleeves/tickers are _illustrative defaults_, never hard-coded. Propose **no trades** if no valid basket improves the configured objective over the no-trade baseline.
Candidate loss/gain signs and TLH-dollar/percent thresholds are tested against exact lot-basis ratios, not the rounded unit-basis display. Tax-benefit, objective and group-priority comparisons use exact rational values before display conversion; rounded score reports never drive candidate selection or ranking. The convex solver may receive deterministic decimal coefficients for nonterminating ratios, but the independent owner validator recomputes exact realized results and compares gain/tax limits exactly before publication.

### 6.2 Decisions, exact IRS tax netting, and drift slack accounting

Decision variables: `s_l` = shares sold from lot `l` (`0 <= s_l <= available_l`), `b_i` = shares bought of allowed security `i` (`b_i >= 0`). No short positions. For each security, `q'_i = q_i - sum_{l in lots(i)} s_l + b_i`.

For lot `l` with remaining quantity `q_l`, authoritative total basis `B_l` when present, allocated shares `s_l`, and quote-derived price `p_i`, realized P/L is `s_l * p_i - B_l * s_l / q_l`; a full sale uses `B_l` exactly. Legacy lots without `B_l` retain `s_l * (p_i - adjusted_unit_basis_l)`. The ratio and realized result remain exact rational values through candidate screening, wash classification, tax netting and owner validation. Solver coefficients and nonterminating API/persistence reports use deterministic decimal approximations; reports use 12-place half-even rounding, while terminating amounts remain exact. ST/LT is determined by acquisition versus trade date.

#### Exact IRS ST/LT Netting and Retained TLH Valuation Equations (`domain/tax.py` & `optimizer/model.py`)

Let pre-trade baseline net ST and LT positions (in `Decimal` USD, where negative values represent net losses) be:
$$S_0 = \text{ytd\_realized\_st\_usd} - \text{st\_loss\_carryforward\_usd}, \qquad L_0 = \text{ytd\_realized\_lt\_usd} - \text{lt\_loss\_carryforward\_usd}$$

Let the proposed basket's realized ST and LT P/L be $\Delta S = \sum_{l \in \text{ST}} g_l$ and $\Delta L = \sum_{l \in \text{LT}} g_l$, giving post-trade positions:
$$S_1 = S_0 + \Delta S, \qquad L_1 = L_0 + \Delta L$$

With marginal rates $\tau_{\text{st}} \ge \tau_{\text{lt}} \ge 0$ and carryforward valuation rate $\tau_{\text{cf}} = 0.50 \times \tau_{\text{lt}}$ (fixed internal discount), define the piecewise-linear tax valuation function (not globally convex) $T(S, L)$:

1. **Both buckets net positive ($S \ge 0$ and $L \ge 0$):**
   $$T(S, L) = \tau_{\text{st}} S + \tau_{\text{lt}} L$$
2. **Opposite-sign buckets with net overall gain ($S + L \ge 0$, IRC §1222 cross-netting):**
   $$T(S, L) = \begin{cases} \tau_{\text{st}}(S + L) & \text{if } S > 0 \text{ and } L < 0 \text{ (LT loss offsets ST gain)} \\ \tau_{\text{lt}}(S + L) & \text{if } L > 0 \text{ and } S < 0 \text{ (ST loss offsets LT gain)} \end{cases}$$
3. **Net overall capital loss ($S + L < 0$, let net capital loss $N = -(S + L) > 0$):**
   $$N_{\text{ord}} = \min\big(N, \, 3000\big)$$
   The model uses a fixed $3,000 ordinary-income deduction limit (IRC §1211(b)); it is not a configurable policy field.
   $$N_{\text{cf}} = \max\Big(0, \, \min\big(N, \, \text{target\_retained\_net\_loss\_usd}\big) - N_{\text{ord}}\Big)$$
   $$T(S, L) = -\big(\tau_{\text{st}} N_{\text{ord}} + \tau_{\text{cf}} N_{\text{cf}}\big)$$
   *(Any net capital loss beyond `target_retained_net_loss_usd` receives $0$ marginal tax credit in the objective, preventing unnecessary harvesting churn once the user's configured TLH target—such as `$3,000` for IRC §1211(b) or a custom carryforward buffer—is achieved.)*
4. **Incremental Tax Cost and Benefit of the Proposed Basket:**
   $$\text{IncrementalTaxCost} = T(S_1, L_1) - T(S_0, L_0), \qquad \text{EstimatedTaxBenefitUSD} = -\text{IncrementalTaxCost} = T(S_0, L_0) - T(S_1, L_1)$$

If either `short_term_tax_rate` or `long_term_tax_rate` is `null`, report realized ST/LT dollar gains and losses ($\Delta S, \Delta L$) and apply gain-budget caps, but return `estimated_tax_benefit_usd = null` (`status = "tax_profile_incomplete"`).

**Approved solver formulation:** Enumerate the bounded affine regions of the exact $T(S,L)$ above, including ST/LT sign, cross-netting, ordinary-deduction and retained-loss breakpoints. For each feasible region, impose its linear region constraints and affine tax expression in a convex small-batch subproblem; solve with CVXPY/OSQP (CLARABEL fallback) under one shared deadline. Compare independently `Decimal`-validated rounded baskets using the same configured objective, including the no-trade baseline. Do not replace the function with a globally convex approximation. Test region coverage, boundaries and agreement with the direct `Decimal` function. Rounding may cross a region boundary: recompute exact tax and all constraints afterward. Report incomplete region search/timeouts and do not claim global integer optimality; use HiGHS only for a compatible bounded discrete repair formulation. Benchmark the full enumeration, not just one subproblem.

#### Per-Sleeve Drift Bands (Non-Worsening Hard Bounds + Soft Slack)

For each policy sleeve $s$ with target weight $w_s^*$, drift band $\pm \delta_s$, and pre-trade weight $w_s^{\text{cur}}$:
- **Hard non-worsening bound:** Post-trade weight $w_s^{\text{post}}$ must satisfy:
  $$w_s^{\text{post}} \in \Big[\min\big(w_s^{\text{cur}}, \, w_s^* - \delta_s\big), \; \max\big(w_s^{\text{cur}}, \, w_s^* + \delta_s\big)\Big]$$
  This prevents the solver from ever pushing an in-band sleeve outside its band or worsening an already out-of-band sleeve, while guaranteeing feasibility when starting out-of-band under tight tax/batch budgets.
- **Soft band-violation slack $\xi_s \ge 0$:**
  $$\xi_s \ge |w_s^{\text{post}} - w_s^*| - \delta_s$$
  penalized heavily in the objective ($\lambda_{\text{band}} \sum_s \xi_s + \lambda_{\text{alloc}} \sum_s (w_s^{\text{post}} - w_s^*)^2$).

Enforce hard bounds for available lot shares, wash-sale replacements, single-account settled funding, allowed ETFs, the configured gain budget and estimated tax-cost cap, and batch count limits.

Conceptual objective (using the 4 non-null configured weights `objective_band_weight`, `objective_allocation_weight`, `objective_tax_weight`, and `objective_cleanup_weight` with consistently scaled terms):

`min λband × band_violation_slack + λalloc × drift_penalty + λtax × incremental_tax_cost − λcleanup × justified_ETF_consolidation_and_lot_cleanup_reward`

The ETF consolidation and lot/position cleanup reward is modest and cannot override legal, tax, cash or exposure constraints. Report estimated incremental realized ST/LT and cash effects independently of any aggregate score.

### 6.3 Risk and exposure computation

- Top-level sleeve targets apply to **total managed-account portfolio value**. Within the US sleeve, the ETF target is `us_etf_target_pct`; the direct-indexing target is exactly `100 - us_etf_target_pct`. Compute post-trade values from the full economic portfolio including cash, not just traded shares.
- Current and proposed US ETF shares use the value of approved ETFs assigned to the US sleeve divided by total US sleeve value for the respective state. Report the mix as unavailable when the US sleeve has no value.
- US sleeve benchmark is a **VTI/ITOT-style total US market**; legacy individual large-cap stocks and VB/VXF completion are modeled together using cached Vanguard/iShares look-through holdings (`security_exposure`). Do not assume VB/VXF has no overlap; model actual look-through/exposure data.
- Economic sector/country/factor exposures may overlap strategic sleeves (e.g., US dividend-growth ETF exposure). Calculate separately from exclusive policy sleeve assignments; never double-count for target totals.
- Prefer security-/factor-level covariance and ETF look-through or sector/cap/style bands, **not a 2,500-lot covariance matrix**. Map lots to security-level risk exposures. Track source, freshness, coverage and confidence.
- Where benchmark/factor inputs are unreliable, use explicit observable drift/sector constraints and **omit** a numerical tracking-error figure rather than invent precision.

### 6.4 Two-pass small-batch solve, integerization and ranking

To prevent the first optimizer run from proposing >1,000 lot sales across ~450 direct-indexed stocks, the optimizer uses a **Two-Pass Screen-Then-Solve-Batch** architecture:

1. **Pass 1 — Full-Portfolio Screening & Candidate Ranking (`< 0.5s`):**
   Vectorized pre-screen of all ~2,500 lots and eligible ETF substitutions. Run a fast continuous relaxation or marginal-utility ranking to score candidate security/lot sells by net tax savings, drift repair, and lot/position cleanup value (rewarding full-position exits and small legacy/DRIP lot cleanup).
2. **Pass 2 — Exact Joint Solve on Top-$K$ Batch (`< 2.5s`):**
   Select the top candidate securities/lots up to `max_sell_tickers_per_batch` (default `10`), `max_sell_lots_per_batch` (default `20`), and `max_total_orders_per_batch` (default `12`). Lock all unselected securities at zero trade ($s_l = 0$) and solve the sparse continuous CVXPY/OSQP model jointly with the replacement ETF buy variables (`VTI`/`ITOT`, sleeve ETFs) so the small batch is self-funding and exposure-balanced.
3. **Whole-Share Integerization & Multi-Lot Order Consolidation (`< 1.5s`):**
   Convert to whole-share buys and specific-lot sells; use a small HiGHS discrete subproblem if needed on the $K$-ticker batch. When multiple lots of the **same ticker** are sold in the batch, consolidate them into a **single `SELL` `recommendation_leg`** with `selected_lots` listing each exact `broker_lot_id` and share count so the user only previews/approves one order per sold ticker.
4. **Independent `Decimal` Validation:**
   Independently revalidate the whole rounded batch with exact rational lot-basis allocations and exact gain/tax-limit comparisons, `Decimal` accounting for terminating amounts and deterministic reports, exact IRS ST/LT netting, 30-day wash checks, lot availability, single-account cash and exposure constraints; refuse/repair invalid output rather than present infeasible orders.


**Shared accounting extension point:** `app.domain.portfolio_accounting.evaluate_portfolio(inputs: FinancialInputs, proposed_legs: Sequence[ConsolidatedLeg] = ())` computes current state and proposed effects from frozen inputs and canonical consolidated legs, including exact lot allocations, funding dependencies, cash, sleeve totals, transitions, and lot/position effects. It accepts no solver totals. The `/api/v1/portfolio` route and optimizer initial/subset accounting use this same calculation; deterministic candidate generation is separate from the service that builds legs, validates subsets, persists runs, and presents responses.

For Phase 2, the bounded worker receives an immutable input snapshot and a deadline, performs screening/Pass 2 plus whole-share rounding, and returns candidate canonical legs with solver metadata—not trusted account totals and not database writes. The request owner must re-evaluate those rounded legs from the original frozen `FinancialInputs` with this independent Decimal core, recheck every applicable hard constraint, reject stale/late/infeasible results, and only then persist. A subset change must re-solve Pass 2 and re-round only the selected sell-lot subset before the same independent validation; it is not a UI-only filter or blanket approval. Keep wash, market-look-through risk, solver execution, and broker-order capability outside this accounting core; none is claimed as implemented here.
5. **Coherent Priority Ranking:**
   Store **priority-ranked coherent groups** plus linked buy/sell legs, explanations, expected tax benefits and exposure/lot/position-count deltas. Rank economic importance separately from execution dependency order.
6. **Subset Selection & Fast Batch Re-Solve (`POST /api/v1/optimizer/runs/{id}/selection`):**
   When the user toggles trade groups or individual sell lots within the batch (or picks Top $N$ groups), re-run Pass 2 + rounding on only the selected sell lots to automatically resize the consolidated replacement ETF buy leg(s) and recompute exact cash, tax, and exposure effects. Disallow unchecking a replacement BUY leg independently of its funding SELL legs.

### 6.5 Performance targets and timeout budget

| Phase                                           | Target p95 with validated, cached input |
| ----------------------------------------------- | --------------------------------------: |
| Pass 1 candidate screening / wash checks        |                                   < 1 s |
| Pass 2 continuous solve                         |                                   < 3 s |
| Whole-share repair, Decimal validation, ranking |                                   < 2 s |
| Complete recommendation computation (`TIMEOUT`) |                                 < 10 s |

Enforce `SOLVER_TIMEOUT_SECONDS = 10.0` with a monotonic end-to-end computation deadline shared by screening, all tax-region subproblems, repair and independent validation. Reserve time for repair, validation and returning the result; record persistence and response overhead separately. Run computation outside the FastAPI event loop in a bounded, supervised worker process; pass remaining time to each solver's native time limit. Timing out an await, cancelling a future, `asyncio.to_thread`, or using `ProcessPoolExecutor` alone does not stop running computation. Terminate/reap an overrun worker and reclaim its capacity; bound concurrent jobs and reject excess work rather than accumulate an unbounded queue. Workers receive immutable inputs and return results only: the request owner alone may publish a run, and must reject late/stale results after a terminal timeout. If discrete HiGHS repair hits its sub-timeout, attempt greedy whole-share repair only within the remaining deadline, independently validated in `Decimal`, with warning `"used_greedy_rounding_fallback"`. If no fully validated result is ready by the deadline, return a persisted `timeout` outcome; never publish an unvalidated basket. Test forced hangs, repeated timeouts, worker cleanup, bounded concurrency and absence of late publication. Benchmark on synthetic ~460-security, 2,500-lot portfolios and actual risk dimensions. Record candidate and constraint count, memory, construction/solve/repair timing, solution feasibility, region-search completeness and integer gaps/timeouts. Broker/network sync is measured separately. Do not claim these targets were achieved until tested.

## 7. Wash-sale rules — single-account scope (DRIP disabled)

1. Track **each security** within the **single managed E*TRADE brokerage account** using stable IDs, current holdings (`current_tax_lot`), and retained E*TRADE transaction history (`broker_transaction`). Assume DRIP is disabled on the managed account and no relevant outside/spouse account trading occurs.
2. Honor E*TRADE's (GainsKeeper) reported adjusted cost basis and tacked acquisition dates on open lots as authoritative for historical wash sales.
3. By configured policy assumption, different approved ETF replacement members are **not substantially identical to one another**. The app does not classify equivalence or build a general identity graph. Same-security repurchases **are** checked; candidate approval never exempts the original ticker.
4. **30-calendar-day lookback rule (aligned to E*TRADE):** For a proposed loss sale of security $X$, inspect BUYs of security $X$ in the managed account in the **prior 30 calendar days** (`trade_date - 30 days`) and all proposed basket buys. If any BUY of $X$ occurred in the prior 30 calendar days, **block all loss sales of $X$** unless 100% of shares of $X$ acquired in the prior 30 days are also sold in full in the same trade group (leaving no retained replacement shares onto which a wash disallowance can attach). Incomplete required E*TRADE history blocks relevant harvesting.
5. **30-calendar-day forward restriction:** Record and show a **next-30-calendar-days do-not-buy** restriction (`loss_sale_date` through `loss_sale_date + 30 calendar days`, eligible on day `+31`) for securities with actual executed loss sales (or loss sales in the active proposed basket). Future optimization excludes incompatible buy candidates until expiry. Evaluate the entire proposed basket, including sequencing and reinvestment purchases; do not rely solely on a UI warning.
6. Wash-sale assessments are computed functions with verdict/reasons persisted in recommendation/run details; **no** `wash_sale_assessment`, `external_tax_event`, or general substantial-identity graph table.

## 8. Backend API contracts (JSON over localhost)

Use `/api/v1` for application routes and the error envelope `{code, message, details, correlation_id}`. Policy has exactly two routes: GET and PUT `/api/v1/policy`.
For both successful responses, the server sends a strong quoted `ETag` containing the saved policy’s canonical `save_token`; GET omits it when no policy is saved. The ETag is also exposed through configured local CORS. This header does not change the JSON representation or add conditional-request semantics.

**Complete policy representation:** An object with required keys `settings` and `sleeves` (an array). All listed keys are required, even when their value is JSON `null`. Internal database IDs and lifecycle metadata are not on the wire.

| Object | Required keys | JSON type |
|---|---|---|
| Settings | `short_term_tax_rate`, `long_term_tax_rate`, `gain_budget_usd`, `max_incremental_tax_cost_usd` | Exact decimal string or `null` |
| Settings | `st_loss_carryforward_usd`, `lt_loss_carryforward_usd`, `ytd_realized_st_usd`, `ytd_realized_lt_usd`, `target_retained_net_loss_usd`, `min_tlh_loss_pct`, `min_tlh_loss_usd`, `objective_band_weight`, `objective_allocation_weight`, `objective_tax_weight`, `objective_cleanup_weight`, `us_etf_target_pct` | Exact decimal string |
| Settings | `max_sell_tickers_per_batch`, `max_sell_lots_per_batch`, `max_total_orders_per_batch` | Integer |
| Each sleeve | `sleeve_key`, `name` | String |
| Each sleeve | `sort_order` | Integer |
| Each sleeve | `target_pct`, `drift_band_pp` | Exact decimal string |
| Each sleeve | `is_direct_index_container`, `is_cash_sleeve` | Boolean |
| Each sleeve | `etfs` | Ordered array of ticker strings |

Units, defaults and constraints follow §4. GET returns `200` with `policy` (the complete saved representation or `null`) and `defaults` (the complete backend-owned unsaved representation). GET never creates a policy row. PUT accepts the complete representation as its body and returns `200` with `policy` containing the saved representation. Reject ambiguous ETF assignments, VB/VXF list entries and unresolved current noncash holdings. Every validation failure returns `422` with `details: {errors: [...]}`; each error requires string keys `code`, `message`, `section`, and `field` and may include string keys `sleeve_key` and `ticker`. Validation failure performs zero writes.

A valid PUT may establish missing `security` rows for validated replacement ETF tickers, including on the first save against an empty database. Insert those rows and the policy, sleeves, and ETF assignments in the same transaction; do not change existing security classifications or publish any of these rows if the transaction fails. GET does not create security rows.

Example complete policy `P` (illustrative, not an auto-seed):

```json
{
  "settings": {
    "short_term_tax_rate": null, "long_term_tax_rate": null,
    "st_loss_carryforward_usd": "0", "lt_loss_carryforward_usd": "0",
    "ytd_realized_st_usd": "0", "ytd_realized_lt_usd": "0",
    "target_retained_net_loss_usd": "3000.00", "gain_budget_usd": "0",
    "max_incremental_tax_cost_usd": null,
    "max_sell_tickers_per_batch": 10, "max_sell_lots_per_batch": 20,
    "max_total_orders_per_batch": 12, "min_tlh_loss_pct": "3.0",
    "min_tlh_loss_usd": "100.00", "objective_band_weight": "1.0",
    "objective_allocation_weight": "1.0", "objective_tax_weight": "1.0",
    "objective_cleanup_weight": "1.0", "us_etf_target_pct": "100"
  },
  "sleeves": [{
    "sleeve_key": "us", "name": "US equities", "sort_order": 0,
    "target_pct": "100", "drift_band_pp": "3.0",
    "is_direct_index_container": true, "is_cash_sleeve": false,
    "etfs": ["ITOT", "VTI"]
  }]
}
```

With `P` as the defaults, the first GET returns `{"policy": null, "defaults": P}`; a successful PUT with body `P` returns `{"policy": P}`. Here `P` stands for the JSON object above, not a string. Example PUT 422:

```json
{
  "code": "policy_validation_failed",
  "message": "Policy validation failed",
  "details": {"errors": [{
    "code": "reserved_replacement_ticker",
    "message": "VB is reserved for direct indexing",
    "section": "allowed_securities", "field": "etfs",
    "sleeve_key": "us", "ticker": "VB"
  }]},
  "correlation_id": "example-request"
}
```

Retire the user-facing DEMO path and `demo_policy.json` startup seed. Public response DTOs no longer expose `demo: bool`; optimizer-run request and response DTOs have no `mode` field, including `recommendations_only`. All runs use the two-pass optimizer. Deterministic test injection is not a product mode.

Stable endpoints:

| Endpoint                                                       | Contract                                                                                                                       |
| -------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| `GET /health` | API and schema readiness |
| `GET /api/v1/auth/etrade/status` | In-memory E*TRADE OAuth session and expiry/renewal status; `account_id_key` is always null because authentication is not durable account binding |
| `POST /api/v1/auth/etrade/start`                               | Request OAuth 1.0a temporary token (`oauth_callback="oob"`) and return `authorize_url`                                         |
| `POST /api/v1/auth/etrade/verify` | Exchange user-supplied `oauth_verifier` code for an in-memory access token; does not create a durable account binding |
| `POST /api/v1/portfolio/sync` | Initiate read-only single-account sync and publish one complete atomic generation or return a structured error; may carry forward cached look-through coverage and preserves independently managed exposure rows (does not imply a fresh look-through fetch) |
| `GET /api/v1/portfolio` | Current positions, managed account cash, resolved sleeve totals, sync timestamps/coverage, and optional US transition. |
| `GET /api/v1/lots`                                             | Account-wide search/filter/sort before pagination; exact broker identifiers, resolved sleeve, cleanup flags and nullable source generation and additive cache metadata |
| `GET /api/v1/policy` | `200`: saved policy (or `null`) and unsaved backend defaults; no writes |
| `PUT /api/v1/policy`                                           | Accepts the complete policy representation (all settings and sleeves with ordered ETF lists; no lifecycle metadata); validate and atomically replace singleton policy and children, then return `200` `{ "policy": <saved complete policy> }`. Invalid input returns structured `422` and leaves saved state untouched |
| `POST /api/v1/optimizer/runs`                                  | Execute 2-pass small-batch optimization via the supervised worker process (`10.0s` timeout), returning HTTP `201 Created` with `OptimizerRecommendationsResponse` (including run summary, frozen display context, groups and consolidated legs) |
| `GET /api/v1/optimizer/runs/{id}/recommendations`              | Authoritative persisted run read: summary metrics, provenance, frozen context, priority-ordered recommendation groups and consolidated BUY/SELL legs (with exact `selected_lots`), dependencies and explanations |
| `POST /api/v1/optimizer/runs/{id}/selection`                   | Proposed group/sell-lot subset; re-solve Pass 2 replacement ETF buy quantities and revalidate against current data             |
| `POST /api/v1/optimizer/runs/{run_id}/lot-review-intent`       | Atomically validate and apply the complete generation-bound desired lot-ID set to a current run; return authoritative recommendations, never order approval |
| `GET /api/v1/optimizer/runs/{id}/export`                       | CSV or JSON via `format` query; recommendations include run, policy, prices/as-of, exact lot IDs and warnings                  |
| `GET /api/v1/wash-sales`                                       | Single-account E*TRADE-derived purchase restrictions and next eligible dates                                                   |
| `GET /api/v1/activity`                                         | Filterable sync, policy, run, approval and reconciliation history                                                              |
| `POST /api/v1/orders/{leg_id}/preview`                         | Last phase: fresh exact-order preview (including multi-lot attribution) without submission                                     |
| `POST /api/v1/orders/{leg_id}/submit`                          | Last phase: separately approved **exact** order; guarded against duplicates                                                    |
When no applicable policy or US sleeve exists, `us_transition` is explicitly `null`, not omitted. Otherwise it retains `sleeve_key` and `label`; `current` and required nullable `proposed_basket` share exactly these six state fields from `backend/app/schemas.py`: `us_sleeve_value_usd`, `us_sleeve_whole_portfolio_pct`, `etf_value_usd`, `etf_pct`, `direct_index_value_usd`, and `direct_index_pct`. Targets are `us_sleeve_whole_portfolio_pct`, `etf_pct`, and `direct_index_pct`. Within-US percentages are null when US value is zero; all financial numeric fields serialize as decimal strings. `proposed_basket` is null when there are no legs. Current positive-share DI holdings yield `direct_equity_count` and sorted unique `completion_etf_tickers`; optimizer effects use the same shape. `PositionResponse` has no `sub_sleeve_key`; ready portfolio has no `active_policy_revision_id`. Lot fields and immutable run policy tokens remain unchanged. This is internal local schema authority under d-0020/d-0012, not an external contract.
`GET /api/v1/lots` accepts optional `ticker`, `term` (`ST` or `LT`), `fractional`, `search`, `sort_by`, `sort_direction`, `offset`, and `limit`. Search is a case-insensitive substring match across ticker and broker lot ID, combined with the other filters before pagination. Sort is account-wide; ties use ticker and broker lot ID ascending, with null values last. Sort fields are `ticker`, `broker_lot_id`, `acquired_date`, `remaining_shares`, `available_shares`, `adjusted_unit_basis_usd`, `adjusted_total_basis_usd`, `current_price_usd`, `unrealized_pl_usd`, `unrealized_pl_pct`, `term`, `sleeve_key`. Offset is nonnegative, limit is 1–500 (default 100), and each page reports a nullable `source_generation`.
E*TRADE's `adjusted_total_basis_usd` and unrealized dollar P/L use authoritative `totalCost`; when the per-share ratio is nonterminating, `adjusted_unit_basis_usd` is a 12-place half-even report with `quality_flags=["lot_unit_basis_approximate"]`. Selected-lot review and CSV exports label approximate unit basis independently of realized P/L rounding; a selected basket whose realized lot P/L report is nonterminating also includes `nonterminating_lot_realized_pl_reported_to_12_decimal_places`. Persisted selected-owner wash assessments, not rounded realized-P/L rows, drive proposed restrictions; only legacy runs without saved assessments use reported P/L as a fallback. Numeric DTO fields remain decimal strings.

Every `GET /api/v1/lots` response includes the existing compatibility `cache` DTO, including filtered-empty results. It reports exact persisted quantity coverage separately from full-sync completeness. The top-level `source_generation` reports the current generation only for a complete sync; otherwise it is null. Embedded cache `source_generation` and published provenance are stricter: they are null unless a bound account and a complete positive sync with timestamps exist. Freshness is unknown without provenance, current only when persisted rows exactly reconcile to the current generation, otherwise stale. `cache_revision` is retired and always null. Stale or incomplete lots remain browseable but are not actionable; quantity matching alone does not establish fresh basis or availability. Ordinary reads/restarts and quote-only updates do not fetch lots. No background polling or retry occurs. No standalone lot-cache endpoint or partial publication path exists.

`POST /api/v1/optimizer/runs/{run_id}/lot-review-intent` accepts `{source_generation, broker_lot_ids}`, where `broker_lot_ids` is the complete desired sell-lot set, not a delta; an explicitly submitted empty array clears it. Validate the source generation and every exact current broker lot ID against the run's candidate/trade context, then re-solve and independently revalidate the complete set atomically. Reject stale, unsupported, missing/ambiguous-candidate, or infeasible requests without changing the previously confirmed basket. Success returns the full authoritative recommendations response. This intent is neither order approval nor submission and never implicitly starts a run.

**Candidate-support boundary:** An implementation may temporarily support only a subset of recommendation candidates. This implementation boundary does not narrow the general generation-bound, backend-validated lot-intent and trade-selection contract above; supported candidate sets must preserve that contract.


The recommendations endpoint is the authoritative read surface for saved runs and returns the actual `OptimizerRecommendationsResponse` DTO, including summary metrics, solver provenance, batch settings, warnings, frozen display context, groups and consolidated legs. The run-creation POST and successful selection/lot-intent POSTs return this same response shape; the optional `proposed_trade_date` request field is unchanged. Frozen display context comes only from that run's immutable policy snapshot; missing context is explicitly unavailable and is never filled from the current policy.

**Synchronous Run Execution & Timeout Fallback (`POST /api/v1/optimizer/runs`):**
`POST /api/v1/optimizer/runs` runs the solver in the bounded, supervised worker process defined in §6.5 with `SOLVER_TIMEOUT_SECONDS = 10.0` so the FastAPI event loop never blocks, and returns HTTP `201 Created` directly with `OptimizerRecommendationsResponse` (no frontend polling required for standard solves). If discrete repair reaches its sub-timeout, attempt greedy rounding only within the remaining overall deadline and validate in `Decimal`. If the overall deadline expires without a fully validated basket, persist and return `status = "timeout"`; inspect the saved run through the recommendations endpoint. Return `"infeasible"` only when the bounded model's infeasibility has been established, not when region search was merely interrupted; include structured diagnostics.
Illustrative run POST (with optional per-run batch overrides):

```json
{
  "max_sell_tickers_per_batch": 10,
  "max_sell_lots_per_batch": 20,
  "max_total_orders_per_batch": 12
}
```

Illustrative run summary (tax benefit is nullable when inputs are incomplete):

```json
{
  "run_id": "run-41",
  "status": "complete",
  "source_generation": 35,
  "estimated_realized_st_usd": "-1300.00",
  "estimated_realized_lt_usd": "850.00",
  "estimated_tax_benefit_usd": null,
  "estimated_tax_benefit_status": "tax_profile_incomplete",
  "lots_sold_count": 6,
  "positions_exited_count": 4,
  "orders_count": 5,
  "constraints_satisfied": true,
  "warnings": []
}
```

## 9. Frontend design contract

- Recreate the HTML reference in Vue 3 using shadcn-vue components and Tailwind CSS; desktop-first, tablet-aware, keyboard-accessible.
- `components/` owns reusable transition displays, editors and dialogs. `stores/` owns API-loaded state, unsaved policy edits, run selection, and loading/error states. `services/api.ts` is the typed transport; do not reimplement financial math in Vue.
- All six screens: Overview, Recommendations, Tax Lots, Allocation Policy (including **Tax & Batch Settings**), Wash Sales, Activity.
- **3-State US Transition Widget (`USAllocationTransition.vue`):** Must display all **three** states—**Current**, **Proposed Basket (Post-Selected-Trades)**, and **Configured Policy Target**—clearly labeling whether each percentage is total-portfolio or within-US-sleeve.
- **Allocation Policy (`PolicyPage.vue`):** Four KPIs (Total Sleeves, Default Drift Band, Gain Budget, Batch Cap) above two responsive columns: flat allocation targets and US ETF/DI transition on the left; ordered Allowed ETF Replacement Sets and Validation & Implementation Notes on the right. Tax & Batch Settings spans both columns with 12 fields and one collapsed **Advanced Optimizer Settings** drawer with six fields. Edit locally in reactive state; a single **Save Policy** submits the complete representation to PUT. Use backend defaults for the unsaved first-use editor, exact decimal conversion for tax-rate percentages, and inline field/sleeve errors from PUT on invalid input. Keep gradual-target and individual manual approval notes; do not add unbacked rule toggles or a Run What-If action.
- **Recommendations & Subset Selection (`RecommendationsPage.vue`):** Explicit Run Optimizer with a default date; priority-ranked open cards, with sleeve pills as display-only filters. Group or exact-SELL-lot selection, including batch select-all/clear across all sleeves, requests a backend re-solve; auto-sized BUY legs display inline and cannot be toggled independently. Keep the confirmed canonical summary at the bottom; review dependencies/details and CSV/JSON in a modal. Overview displays allocation effects; Activity reopens runs read-only. No approval/order capability. Preserve no-orphan, no-trade, infeasible, stale-data, and incomplete-tax states without fabricated figures.
- **Tax Lots (`TaxLotsPage.vue`):** Keep search, filters, sorting and pagination server-driven. Stage and explicitly submit the complete generation-bound lot-ID set for backend validation and re-solving. Show pending intent separately from the confirmed basket and order approval. Source/policy changes invalidate stale intent; require explicit application of an empty set to clear the basket. Never implicitly create a run, merge a delta, or approve an order.
- Demo values in the HTML reference are illustrative and must never be used as live investment results. Order review explicitly requires individual exact-order approval in the final phase.

## 10. Local security, persistence and operations

- Bind backend to `127.0.0.1`, restrict CORS to the local frontend dev origin; use session/origin checks for state-changing endpoints. Local-only is **not** permission to skip order authorization.
- Protect SQLite with OS user file permissions and disk encryption where available. SQLite is not encrypted by default. Keep DB, `.env`, credentials, tokens, account exports, sensitive logs and backups out of Git; `.env.example` contains placeholders only. Optionally use OS keyring.
- Replace the 15 pre-alpha migration scripts with a single fresh `backend/migrations/versions/0001_initial_schema.py` (decision U2). First match the then-current ORM in t-0138; subsequent simplification tasks edit the baseline in place to reach §4. Verify `alembic upgrade head` on a fresh SQLite database and ORM parity; this pre-alpha reset does not upgrade an old database in place. Keep WAL, FK enforcement, short writes, busy timeout, online backups, restore verification and integrity checks.
- Log structured request/job IDs, solver version, input fingerprint and reasons for rejected trades without logging tokens or raw account identifiers. Handle broker timeouts/rate limits and local process failures without partially publishing state.
- Optimizer runs are tied to their frozen policy snapshot and source generation; recheck quotes, lot availability, cash and restrictions before every approval/submit. Browser does not store secrets or call broker APIs directly.

## 11. Testing and acceptance

**Unit:** Exact 100% top-level allocation validation, explicit cash and two-tier holding resolution (including reserved VB/VXF), decimal US ETF/DI complements, tax/profile and batch settings validation, exact ST/LT netting with fixed deduction and discount constants, market-value pricing, lot-adjusted basis, wash checks and funding.

**Optimizer:** Deterministic and randomized ~460-security/2,500-lot fixtures; 2-pass small-batch enforcement (`max_sell_tickers_per_batch`, `max_sell_lots_per_batch`, `max_total_orders_per_batch`), small-lot / legacy DRIP lot cleanup without artificial sell-notional blocks, non-worsening drift slack when starting out of band, multi-lot same-ticker order consolidation, no oversells, shorts, cash deficits, invalid wash-sale rebuys, missing lot IDs or broken dependencies. Compare proposed full-basket accounting and risk deltas against independently computed `Decimal` output. Perturb lot ordering and solver conditions; test infeasible/timeout/no-trade cases and subset re-solve.

**Integration:** Deterministic fake-broker pagination and OAuth tests, provider look-through parsing/caching, incomplete pages, atomic generation sync, fresh-baseline install/readiness, empty policy reads without writes, atomic valid and invalid saves, restart persistence, immutable saved run inputs, and individually approved order behavior against fakes.

**UI:** Six routes; flat sleeve and ordered ETF editing, exact-100% Save Policy validation and structured errors, three-state US transition, Tax & Batch Settings and reload persistence; trade-group tables and sleeve filters, CSV/JSON exports, subset re-solve, saved-run reopening, no-trade states and keyboard-accessible per-order dialogs.

**Performance:** Capture p50/p95, memory, solver configuration, dimensions, candidate counts and optimality gap on development hardware within the `10.0s` budget. Never report a speed threshold as measured without a benchmark.

## 12. Sequenced delivery (5 phases, subagent-ready)

1. **Phase 1 — Foundation and offline test coverage:**
   - **Phase 1A (Backend & API Contract):** Typed SQLite/SQLAlchemy schema and Alembic baseline, exact policy validation, generated TypeScript API contract, and deterministic single-account broker fixtures for automated tests only. No user-facing DEMO mode or packaged policy auto-seed. Unavailable capabilities return explicit disabled/unavailable results.
   - **Phase 1B (Frontend Vite App):** Existing standalone Vite scaffold with shadcn-vue; Pinia stores, typed `services/api.ts`, all six pages (including 3-state US transition, full sleeve CRUD, and Tax & Batch Settings) and `vitest` tests wired to the Phase 1A backend.
2. **Phase 2 — Real 2-pass small-batch optimizer:** E*TRADE-independent exact IRS tax netting ($T(S, L)$), single-account 30-day wash-sale logic, cached Vanguard/iShares look-through exposure engine, 2-pass small-batch CVXPY/OSQP solve with non-worsening drift slack, multi-lot order consolidation, whole-share repair, independent `Decimal` validation, subset re-solve, and ~460-security/2,500-lot `< 10s` benchmark.
3. **Phase 3 — E\*TRADE read integration & live look-through sync:** OAuth 1.0a `oob` flow (`/api/v1/auth/etrade/*`), single-account paginated holdings/lot/transaction sync, Vanguard JSON and iShares CSV look-through sync, cash reconciliation, market-data freshness and incomplete-data safeguards. Overnight acceptance uses deterministic broker/HTTP fixtures; interactive OAuth and real-account acceptance are deferred and do not block later offline phases. Do not connect to E*TRADE overnight.
4. **Phase 4 — Security and reliability hardening:** Migration/restart/backup tests, exceptional-state UI, reconciliation diagnostics, stable API contracts and automated end-to-end QA (including browser flows, keyboard behavior, error states and desktop/tablet layouts). No manual QA is a mandatory overnight gate. Human visual/usability review is a deferred follow-up, not a substitute for automated functional coverage; real OAuth/account validation and live-write release approval remain separate deferred gates.
5. **Phase 5 — Manually approved E\*TRADE order writes (last):** Exact preview and discrete affirmative approval for every order; protected broker submission, fills and lot reconciliation, safe stopping/re-solving after subsets; implement and test the complete workflow against `FakeBroker` and fake HTTP transport overnight, including broker payload construction, with no E*TRADE connection and live writes disabled. Confirm actual broker capabilities, current terms and permissions and obtain explicit live-write release approval later.

No separate multi-year projection subsystem, multi-account routing, external-tax event imports, or broker automation without individual user approval.

## 13. References

- SQLite: https://www.sqlite.org/whentouse.html ; WAL: https://www.sqlite.org/wal.html
- Vite: https://vite.dev/guide/ ; shadcn-vue: https://www.shadcn-vue.com/docs/introduction.html
- uv: https://docs.astral.sh/uv/guides/projects/
- CVXPY: https://www.cvxpy.org/ ; OSQP: https://osqp.org/
- Vanguard Holdings API pattern: `https://advisors.vanguard.com/investments/products/api/funds/{FUND_ID}/holdings/latest`
- iShares ITOT Holdings CSV: https://www.ishares.com/us/products/239724/ishares-core-s-p-total-u-s-stock-market-etf/latest-holdings.csv
- PyPortfolioOpt postprocessing (considered, not core): https://pyportfolioopt.readthedocs.io/en/latest/Postprocessing.html
- E*TRADE broker and order docs, terms: links in §5
