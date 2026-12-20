# Portfolio Optimizer — Technical Specification

`docs/01_functional_specification.md` defines financial and user-facing behavior; this document defines architecture, persistence, external integrations, tax/solver math, and API/runtime contracts.

> **Approved design, not implementation status:** [Cash-first rebalancing and DI exit](optimizer_transition_proposal.md) (`m-020`). Apply `d-0084`–`d-0089` over earlier search and control clauses; retain the Phase B corrections `d-0081`, `d-0082`. Broker writes remain disabled.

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

Architecture is a **modular monolith** managing one configured E\*TRADE account—no microservices, message queues, Docker, PostgreSQL, or React. Solves run off the FastAPI event loop in a supervised, cancellable process with bounded concurrency. §6.4 defines completion and publication without an elapsed-time limit.

## 2. Module boundaries

| Area | Path | Responsibility |
| --- | --- | --- |
| Backend API & DTOs | `backend/app/routers/`, `backend/app/schemas.py` | FastAPI route handlers, request/response Pydantic DTOs, error envelopes |
| Backend app wiring | `backend/app/main.py`, `backend/app/dependencies.py` | Lifespan, Alembic startup upgrade, local-write/CORS middleware, runtime DI |
| Finance core | `backend/app/domain/` | Pure Python/Decimal/rational allocation, IRS tax netting, wash rules, exposure, portfolio accounting (callable without FastAPI) |
| Optimizer | `backend/app/optimizer/` | Candidate search and sizing (`core.py`), independent validator (`validation.py`), supervised worker runtime (`runtime.py`) |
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
policy + wash history + transition fills ──> supervised optimizer
                                        │
                      independent exact rational/Decimal validation
                                        │
                      immutable run snapshot + ranked groups (SQLite)
                                        │
                      FastAPI DTOs ──> Vue/Pinia UI (subset re-solve / export)
```

Only the backend holds E\*TRADE credentials and talks to E\*TRADE. Validate untrusted broker payloads (types, pagination, timestamps, IDs, quantities, cost bases, duplicates) before publishing. Selecting groups, recording external fills or running the optimizer never submits an order.

## 4. Relational persistence model

### 4.1 Principles

- Maintain **one latest complete broker state** for the single managed account, replaced atomically per successful sync generation—no time-series quote/position/lot snapshots on every sync.
- Preserve broker transactions for wash checks, the transition and fill records (§4.5), and immutable saved planning inputs (policy, mode, balances, effective lots, quote provenance, exposures, wash history, transition reference, fill revision and checksums). Activity reset deletes every `activity_event` and `optimizer_run` in one transaction; cascades remove dependent saved baskets, groups and legs. It creates no audit event. It must not erase live financial facts, budgets, local fills, reconciliation state, broker data or policy.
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
| Transition and external fills (§4.5) | Account-scoped financial records independent of Activity and the lifetime of a recommendation. Exact local attribution, correction and reconciliation evidence, not broker orders. |
| *Planned (deferred)* | `order_record` and `order_fill` tables will be added when manual order placement is implemented |

### 4.3 Authoritative lot basis & precision

- E\*TRADE `PositionLot.totalCost` (`current_tax_lot.broker_total_cost_usd`) is authoritative for a lot's remaining shares. Full sales realize `totalCost` exactly; partial sales allocate `totalCost * shares_sold / remainingQty` using exact rational arithmetic. Legacy rows without `broker_total_cost_usd` fall back to `adjusted_unit_basis_usd`.
- Exact rational values govern candidate screening, wash classification, IRS tax netting, and independent validation. Nonterminating per-share basis and realized P/L reports use deterministic 12-place half-even conversion and emit `lot_unit_basis_approximate` / `nonterminating_lot_realized_pl_reported_to_12_decimal_places`; position-derived price/P&L uses the same report conversion. `position_value_mark_estimated` marks every same-generation holding-derived price, including terminating marks. Rounded reports never decide feasibility.

### 4.4 Policy defaults & holding resolution

- **Defaults:** tax rates `null`; carryforwards and YTD realized `0`; retained-loss target `3000.00`; gross-gain ceiling `0`; maximum incremental tax `null`; TLH thresholds 3.0 pp and $100.00. Keep the fixed $3,000 ordinary deduction and 0.50 carryforward discount. An omitted review mode means **20 orders**.
- **Prototype retirement (`d-0084`):** remove the three old sizing fields, four objective weights and obsolete ETF percentage control from storage, DTOs and clients. Do not translate an ETF percentage into exit consent. Preserve saved financial facts, intent and account data. Assume an empty prototype run history at upgrade. Do not wipe any database, build a legacy reader, convert old baskets or retain tests solely for rejected formats. Use Alembic and populated upgrade coverage; unexpected incompatible data must not be silently discarded. Retain current-format history and immutable financial provenance.
- **Full exit (`d-0080`):** `stock_exit` is `hold` until explicitly saved as `full`. The one starter policy freezes the IVV benchmark and advisory ticker/sector thresholds plus the extra retirement minimum with each run. Review the gain and tax caps alongside it. No separate tuning or gain switch.
- **Validation & saves:** `PUT /api/v1/policy` atomically validates and replaces the singleton policy and children. Targets must sum to exact `100` (no epsilon). Valid saves may insert missing `security` rows for validated replacement ETF tickers in the same transaction without altering existing security classifications. Reject cross-sleeve duplicates, `VB`/`VXF` in replacement lists, and unresolved noncash holdings; failed saves perform zero writes.
- **Pricing (d-0064):** Broker holdings use exact synced shares × accepted last-trade prices, not a fallback from persisted position value. New E*TRADE runs use effective shares (§4.5) and freeze the same accepted marks and provenance. Never reprice saved results. Other sources keep their existing mark derivation. Report broker UTC time/status and price publication separately from holdings and local adjustments. Incomplete valuations must be identified.

### 4.5 Transition and manual fill state (`d-0087`–`d-0089`)

- Keep one active transition for the managed account. Persist the opening financial reference, ceilings, tax inputs, progress baseline, lifecycle and revision across runs and restarts. Explicitly finishing and starting another renews only transition allowances, not account or YTD facts. Both review modes share the same state. No execution state is inferred from a plan, saved group selection, Activity, export or elapsed time.
- Store confirmed external executions independently of deletable recommendations. Retain sufficient exact evidence to reconstruct each outcome: stable identity, source, date, side, ticker, actual shares, fill prices, fees, exact sold-lot lineage, basis, term and any corrections or broker match. Attribute shared fees once. Confirm checked rows atomically and idempotently. Unfilled quantities produce no realized effects. Correcting an entry must reverse or replace its effects once, not layer another sale over it.
- Build the effective planning view from the published snapshot plus confirmed changes **not already reflected** in it. Never rewrite broker rows to simulate fills. Decrement actual sold quantities and allocate exact proportional basis (§4.3); apply BUY costs, balances, verified settled funds, YTD ST/LT and wash events. Distinguish local acquisitions from verified broker lots. Never fabricate a broker lot ID, imply settlement, treat a fill price as a refreshed mark or sell unverified quantities. Preserve the planning rules for ordered funding within a proposed basket.
- Reconcile upon a voluntary full sync, not price refresh. Match actual identities, side, quantities, date, proceeds/fees and lot attribution. Account for delayed history and partial matches. A matched trade ceases to adjust a balance already reflected by the broker but still consumes its transition allowance and contributes to YTD exactly once. Neither missing recent history nor a holdings change alone proves a match. Surface conflicts, protect affected amounts and dependencies, and support explicit resolution without a global age/sync gate. No silent coalescing or loss of confirmed financial facts.
- Freeze the effective state and revision with every run. Fill, correction, reconciliation or transition change invalidates affected current plans; recheck against concurrent changes before publication. Keep historical proposals and executed results distinguishable. No multi-year projection. Specify YTD reconciliation, correction and rollover cases before storage implementation; never count a realized result already included in the saved baseline again.

## 5. E\*TRADE adapter & ETF look-through providers

### 5.1 Single-account E\*TRADE OAuth 1.0a (`oob`)

- Configured via `ETRADE_CONSUMER_KEY`, `ETRADE_CONSUMER_SECRET`, and optional `ETRADE_ACCOUNT_ID_KEY` in process environment (e.g. `uvicorn --env-file .env`). App construction, startup, and local status GETs never contact E\*TRADE.
- `POST /api/v1/auth/etrade/start` fetches a temporary request token (`oauth_callback="oob"`) and returns `{authorize_url}`.
- `POST /api/v1/auth/etrade/verify` exchanges the user's `oauth_verifier` for an access token/secret held in backend process memory only (discarded on shutdown). Authentication does not create a durable account binding; first binding publishes atomically on the first complete sync.
- E\*TRADE tokens idle-timeout after 2 hours (auto-renew via `GET /oauth/renew_access_token` when idle > 90 min) and hard-expire at midnight US Eastern. `GET /api/v1/auth/etrade/status` reports live session state.
- E\*TRADE `accountName` is display-only (blank/absent falls back to `"E*TRADE account"`).

### 5.2 Read sync & publication (`POST /api/v1/portfolio/sync`)

- **Quote scope (`d-0064`):** use a short read session for the active policy and security records. The last-trade mark rule applies to held and eligible unheld symbols; store accepted quotes in `current_quote` without a bid/ask adjustment. Quote coverage describes held quotes, not constituent coverage (§5.3).
- Resolve the account, then fetch transaction history with `startDate` 30 calendar days before the current Eastern date and no `endDate`, then balances, paginated positions and exact per-position lots from `/accounts/{accountIdKey}/portfolio/{positionId}` (`PositionLotsResponse.PositionLot`, spaced ≥ 0.5s apart via monotonic clock; never rely on `lotsRequired=true`). After validating the snapshot, collect every published holding and eligible unheld configured tradable fund BUY candidate with a valid assignment. Fetch their quotes as the final broker read and publish them with the snapshot, or retain the prior complete data on failure. Overlapping transaction pages retain the last decoded row per ID; skip rows dated after the local history end date before computing coverage or date extrema and publishing. Retain per-page row-count, fixed-path marker, repeated-marker and termination checks. Ignore `totalCount` (query total or page total).
- Transaction history follows validated continuations without a fixed page limit. The portfolio pagination limit is unchanged.
- If a listed position's individual lot-detail request has a non-auth HTTP or transport failure, or returns no detail/empty lots, log the ticker and reason and omit that position and its lots from this sync. Continue with subsequent positions after the existing request retries and pacing. Authentication/session failures (including HTTP 401/403), portfolio/account-wide read failures, required-quote failures, malformed returned detail/lot rows, exact-basis failures, and position/lot reconciliation mismatches remain fail-closed and preserve the prior generation. Validate duplicate position IDs and tickers before attempting detail, so an unavailable duplicate still fails validation. Never reuse old lots or synthesize prices/basis for an omitted position.

- The successful endpoint response includes `omitted_tickers: string[]` (empty when none). Names remain response-only; Overview uses `lastSync` for the warning. Publish the validated filtered snapshot atomically with complete state and retry every listed holding on the next sync. No persisted omission flag or downstream gate (`d-0046`, `d-0082`).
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

Cache in `security_exposure` (current through 95 days inclusive) so optimization never makes network calls:

- **Vanguard (`provider='vanguard'`):** `https://advisors.vanguard.com/investments/products/api/funds/{FUND_ID}/holdings/latest`. Parse `latestEffectiveDate` and `percentOfFunds` from `equity` and `fixedIncome` arrays. Keep equity `sector` (industry labels) separate from policy sleeves; never renormalize partial coverage or include overlapping reserve sections.
- **iShares ITOT and IVV (`provider='ishares'`):** Pin each ticker to its own `latest-holdings.csv` URL (`239724` and `239726`, respectively). Compute weights from each positive equity `Market Value` divided by the sum of all positive equity market values, never the rounded `Weight (%)` column. Exclude non-equities. Keep ambiguous or unmatched equities in the denominator; emit unambiguous US security keys and separate provider sector totals. Do not rescale partial coverage or accept arbitrary fund URLs.
- **Local CSV fallback (`provider='manual_csv'`):** Supported for ETFs without public endpoints (e.g., `SCHD`, `SCHF`).
- **Default registration:** The standard app configures canonical credential-free ITOT and IVV refresh with an app-owned `httpx.Client` (10s timeout, redirects disabled). Refresh remains manual; startup, cache reads, and portfolio sync make no iShares requests. Injected exposure sources (including an explicitly empty source list), client, and clock remain authoritative; mixed-provider configurations retain their existing behavior.

**DI guidance (`d-0081`).** Read the frozen IVV publication: security weights by ticker, sector weights by provider label and listing sectors for unambiguous matches. Use weights from the same provider and effective date. Retain dates, coverage and revisions for currentness checks; never rescore saved results from a later publication. No dependence on the holdings of ITOT, completion funds or proposed BUYs. No additional classifications or size data required.

Keep existing source integrity checks. Warn on stale data using the existing cache window, but permit dated guidance. Missing or future IVV data means no comparison; a partial match means partial guidance. Neither case limits stock-sale eligibility. An input change during a solve still invalidates publication.

### 5.4 Broker order writes (deferred)

`POST /api/v1/orders/{leg_id}/preview` and `POST /api/v1/orders/{leg_id}/submit` currently fail closed with HTTP `503`. Future implementation requires fresh pre-order validation, exact per-order fingerprint + affirmative approval, idempotent submission, and fill/lot reconciliation.

## 6. Tax-aware joint optimizer

### 6.1 Candidate generation

Load the local effective state (§4.5), exact basis, cash, saved policy, cached exposures, wash evidence and accepted quotes. No broker calls or age check. Plan Next Batch is a new explicit run, not a continuation of a prior selection. Show holdings age and local changes without requiring a sync. Missing required marks still block with appropriate guidance: Refresh Prices for synced holdings, Sync Portfolio for unavailable unheld candidate quotes. Freeze and recheck the generation, price publication, policy, exposure and transition inputs. Refuse without a saved policy or with unclassified or unresolved current holdings.

Broker-sourced E*TRADE positions and lots must match their frozen full-sync generation and must not be dated after its completion. Keep their original as-of distinct from local executions. A later quote timestamp does not imply later quantities.

**Eligibility is a hard per-lot rule (`d-0067`, `d-0068`).** Determine fund vs direct-stock role from frozen classification and assignment, not a candidate name or the legacy direct bucket alone. Apply before ranking and again to actual lot effects after repair, including group re-solves and mandatory wash clearances.

- Completion funds are held. Reject every other fund sale with exact realized P/L ≥ 0, irrespective of sleeve drift, zero target, rank change, cleanup reward, net order P/L or available budget. Reject the whole harvest when required clearance would sell a protected lot.
- An ETF loss must meet both enabled materiality tests: absolute selected loss ≥ `min_tlh_loss_usd` and 100 × loss / selected marked notional ≥ `min_tlh_loss_pct`. Zero disables that test. Full-lot potential may screen candidates but cannot qualify a smaller final sale. For each harvest compare §6.2 tax with and without its sale bundle holding all other sales fixed. Require strictly positive marginal tax value; missing rates or saturated credit alone cannot justify a swap. Do not add overlapping counterfactual savings as total tax benefit. Revalidate any alternative as a separate basket.
- The sole DI exit objective is zero directly held individual equities (`d-0075`). Candidate prioritization affects which lots to evaluate in a given batch, not the exit universe. Neither benchmark membership nor overweight status is a prerequisite. An eventual full exit permits partial recommendations and does not override hard constraints.
- DI stock sales require explicit full-exit intent, classified direct stocks and valid lot assignments. No minimum sale notional, TLH threshold or exposure gate. Apply both gain and tax ceilings to the whole basket.
- Once the owner confirms full exit and reviews both caps, there is no independent gain permission switch (`d-0077`). Preserve the two distinct inclusive ceilings and the worthwhile-progress requirement.

**BUY rank and replacement.** Use at most one BUY ticker per sleeve: first in saved rank after actual executed/proposed wash exclusions. Never fall through for marks, tradability, score, funding or rounding. No split, same-ticker round trip or orphan. In a nonzero-target sleeve aggregate harvested notional and require a positive replacement at that rank covering it to within one 0.01-share rounding step. Extra pooled purchases may share that BUY; never count its funding twice. A qualifying zero-target loss exit requires no replacement. If mandatory funding or rank fails, discard the swap. Apply §7 during screening and final validation; screened but unsold lots and review-only gaps do not trigger exclusions.

### 6.2 Exact IRS ST/LT tax netting (`domain/tax.py` & `optimizer/core.py`)

Decision variables: $s_l \in [0, \text{remaining}_l]$ (shares sold from lot $l$), $b_i \ge 0$ (shares bought of allowed security $i$), no short positions. Post-trade shares $q'_i = q_i - \sum_{l \in \text{lots}(i)} s_l + b_i$.

Realized lot P/L uses exact basis allocation: $g_l = s_l p_i - B_l (s_l / q_l)$ (exact $B_l$ on full sale; $s_l (p_i - \text{unit\_basis}_l)$ if legacy lot omits $B_l$).

Pre-trade baseline net ST/LT positions use the effective YTD values including confirmed results not already in the saved totals (§4.5). Negative means net loss:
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

**Region enumeration:** Because $T(S, L)$ is not globally convex, enumerate its affine regions (sign, cross-netting, deduction and retained-loss breakpoints). Solve feasible regions as convex CVXPY/OSQP subproblems with CLARABEL fallback. Rounding may cross regions; recompute exact tax and independently validate actual baskets under §6.3. No floating tolerance may relax a ceiling.

### 6.3 Drift bounds, objective, and exposure

For each sleeve $s$ with target $w_s^*$, drift band $\pm \delta_s$, and current weight $w_s^{\text{cur}}$ (over total economic portfolio including cash):

- **Hard non-worsening bound:** $w_s^{\text{post}} \in [\min(w_s^{\text{cur}}, w_s^* - \delta_s),\; \max(w_s^{\text{cur}}, w_s^* + \delta_s)]$.
- **Soft band slack:** $\xi_s \ge |w_s^{\text{post}} - w_s^*| - \delta_s$, $\xi_s \ge 0$.
- Hard drift bounds allow movement inside the band, but neither band slack nor distance to center grants sale eligibility. Remove the weighted sum of band slack, squared sleeve/ETF-mix errors, tax cost and generic cleanup from final ranking. Continuous solver approximations are candidate-generation tools only.
- Enforce effective remaining shares, exact cash and settled funding, wash exclusions, allowed ETFs, both financial ceilings and the selected review size on every proposed basket.
- Per basket, `gain_budget_usd` caps $\sum_l \max(0, g_l)$ across individual sold lots. Do not offset negative $g_l$, YTD losses, or carryforwards. A zero cap excludes every appreciated-lot sale; a positive cap is inclusive; `null` leaves this bound unset. Independently, `max_incremental_tax_cost_usd` caps $T(S_1,L_1)-T(S_0,L_0)$. A zero tax-cost cap allows appreciated-lot sales if that difference is nonpositive and the gain budget and other hard bounds allow them.
- **Shared transition limits (d-0088):** let $G_f$ be the sum of positive realized lot gains on confirmed fills since transition start, $G_b$ the same for this basket, $T_o$ the transition opening tax value and $T_c,T_p$ the current and proposed values under §6.2. For a configured opening gain cap $G$, require $G_b \le \max(0,G-G_f)$; an already exceeded gross limit leaves zero new gain allowance, not an excuse to ignore actual fills. For an opening tax ceiling $C$, require $T_p-T_o \le C$ as well as enforcing the current per-basket ceiling on $T_p-T_c$. Earlier tax savings cannot widen the per-basket limit. Enforce current policy protections in addition to the opening envelope. Report actual overages and unavailable values explicitly.
- Include actual ST/LT changes once against a consistent YTD baseline. For unchanged tax assumptions the successive tax deltas telescope to current minus opening tax. Do not sum estimates from independent runs, reset carryforwards or apply the deduction anew at each step. The strongest no-gain comparator and candidate must use the same effective holdings and remaining allowances.
- SELL legs use exact positive lot-attributed quantities up to each frozen remaining balance (full exits are preferred, not required); BUY quantities must be exact multiples of 0.01 shares.

#### Direct-stock progress and concentration (`d-0068`, `d-0081`)

At frozen marks, let `D0` and `D1` be the pre/post value of individual DI equities. Report `D0 − D1`, the fraction `(D0 − D1) / D0` when positive opening value exists, dollars remaining and complete name exits. Distinguish a known empty book from missing evidence. Neither completion funds nor cash enter the direct numerator. Show net movement into/out of the US sleeve separately.

With positive direct value `D` in the state being evaluated, compute signed gaps in percentage points:

```text
ticker gap[i] = 100 × (direct dollars[i] / D − published IVV weight[i])
sector gap[s] = 100 × (classified direct dollars[s] / D − published IVV sector weight[s])
```

Use distinct ticker keys from the union of the direct book and published IVV weights. An unmatched direct name has no weight in the observed reference; keep its dollars in `D`, disclose unknown sector value and label the comparison partial. Do not require a direct match for unheld constituents. No known sector data means no sector comparison. If `D = 0`, report completion instead of a gap. Funds and cash never enter these calculations.

Guide stock-lot ranking with marginal tax benefit per dollar and positive opening ticker and sector deviations where available. The owner rechecks actual rounded positions. For **each** ticker or sector warn only when `abs(post_gap) > max(abs(opening_gap), threshold)`, with frozen thresholds of 1 pp and 2 pp respectively. Report the largest signed gaps and summarize any warnings. Never add a concentration constraint to sizing or exact validation. No active-share test.

#### Funding and basket comparison (`d-0069`)

Respect account cash and each ordered prefix of settled buying power separately. Count a sale once and reserve mandatory replacement purchases before discretionary funding. Pool DI proceeds with other cash; no US earmark. Respect cash-sleeve bounds. Report remaining drift and the dollar shortfall to band at the stated denominator, not a promise that a deposit leaves the denominator unchanged.

Compare independently validated outcomes on identical inputs, intent and effective limits. First repair breached sleeves with permitted funds, then favor meaningful direct-stock retirement within all protections. For comparable progress prefer lower incremental tax, lower gross gains, better alignment and fewer orders/lots. Direct discretionary cash toward underweights. Compare loss-first against joint gain/loss baskets; default to the best permitted result found. Show its incremental progress and economic cost relative to loss-first. Do not spend gains for cosmetic cleanup. Return no trade when nothing improves the permitted outcomes.

For `d-0079` and `d-0080`, require `retired_usd(gain-enabled) − retired_usd(loss-first) ≥ 1000` or a strictly positive difference finishing the exit, computed at exact frozen marks on comparable baskets. No per-lot floor. Without a validated loss-first baseline do not recommend gains. Both caps still apply.

### 6.4 Search, review and publication

**Baseline, not a completeness guarantee.** The existing worker uses a greedy SELL shortlist bounded by the batch caps, up to four harvest-depth variants, a tax-region loop and bounded repair. Closing every scheduled tax region does not recover an excluded lot, an omitted variant or an untried quantity. Record the comparison baseline, not a requirement to retain its omissions.

**Target search (`d-0070` as amended by `d-0084`–`d-0086`):**

1. Screen all eligible opportunities. **20 orders** constrains the final basket to at most 20 distinct consolidated legs including required BUYs. **Full portfolio** has no arbitrary order, ticker or lot count limit; do not encode it as a study fixture count. Neither mode overrides financial permissions. Re-optimize the requested scope; never publish a prefix.
2. On fresh runs keep no trade, cash-only, no-harvest, loss-first and joint choices with the existing tax-region solver. Add one independent funded alternative grouping eligible direct-stock loss/flat lots by ticker and prioritizing marked dollars. Allow for funding, rank, replacements and band repair. Consolidate per ticker, floor BUYs to the 0.01 grid, repair and independently evaluate actual quantities. Apply the gain hurdle against the strongest validated no-gain result for this input. No additional experimental variant sweep, solver replacement or automatic change of mode.
3. Independently recompute from frozen inputs and canonical legs using `evaluate_portfolio` and `app.optimizer.validation`, never worker totals. Recheck §§6.1–6.3 and §7 after rounding: permissions, marks, remaining shares, exact tax, both ceilings, drift, coverage, alignment, cash, caps, actual wash exclusions, rank and replacement notional. Derive affected-group notices from included actions only. No invalid or stale basket may displace a valid one.
4. Review uses the exact optimizer-owned lot set of selected groups. Distinguish fresh solve, fixed set and explicit empty SELL set. Recompute BUY quantities, dependency links, exposures, marginal tax and required clearances from the frozen inputs. No quote requests, independent BUY toggles, substituted sales or hidden fresh retries. Reject an incomplete or infeasible selection without changing the confirmed basket.
5. Finish the finite comparison work; do not loop until an optimum, retry indefinitely or stop by elapsed time. Report coverage, skipped choices, quantity limitations, stop reason and validation. If optional work is unavailable, retain only a still-eligible independently validated result with its required comparisons and explicitly report omissions. Missing loss-first evidence disqualifies gains. Distinguish that partial result from no improvement, inconclusive work, cancellation, failure and proven infeasibility. A repaired result is not an optimality certificate.

**Runtime and publication (d-0085).** No optimizer elapsed-time limit, validation reserve, application-imposed native time limit, client/request cutoff, time selector or elapsed-time tracking for either mode or re-solves. No substitute sentinel deadline. Keep the FastAPI owner responsive to stage progress and cancellation throughout search, native solve and validation. Enforce process isolation and bounded concurrency. Cancellation, failure, supersession and shutdown must stop and reap workers, release capacity and prevent later publication; cancelling only an await is insufficient. Keep the prior confirmed basket on failed selection. Recheck ownership, cancellation and input currentness atomically at publication. Workers never persist results. Unrelated broker, network and SQLite safety mechanisms remain in force.

**Native dependency clarification:** the owner explicitly permits the untouched OSQP 1.1.3 vendor default `time_limit=1e10` (`d-0085`, t-0258). Pass no application time-limit override or sentinel and retain the existing solver. This removes application-imposed cutoffs; it does not claim the native library is literally clock-unbounded. Effective cancellation/reaping remains required.

## 7. Wash-sale implementation (`domain/wash.py`, `services/wash_sales.py`)

Wash-sale verdicts use current lots, broker transactions, confirmed local executions not already included (§4.5), and the proposed basket. A manual entry supplies evidence of that fact only; it cannot certify unrelated history coverage:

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
| `POST /api/v1/optimizer/runs` | Accept a tracked local solve (`202`) with request UUID, mode and frozen inputs; contract and Phase C activation hold below. No sizing/time parameters. |
| `GET /api/v1/optimizer/runs/{run_id}/recommendations` | Authoritative read of persisted run metrics, frozen context, groups, and consolidated legs (`selected_lots`) |
| `POST /api/v1/optimizer/runs/{run_id}/selection` | Accept a tracked selection solve (`202`) with request UUID, explicit group IDs and expected basket revision; same activation hold. |
| `GET /api/v1/optimizer/runs/{run_id}/export` | Downloads `json` or `csv` (`format` query) with run, policy, as-of, exact lot IDs, and warnings |
| `GET /api/v1/wash-sales` | Managed-account wash history, active/proposed restrictions, and next eligible dates |
| `GET /api/v1/activity` | Filterable activity history for syncs, policy saves, and optimizer runs and basket selections |
| `DELETE /api/v1/activity` | Bodyless; rejects filters. Returns `204` after one transaction deletes every event and saved run/basket, not financial or reconciliation records (§4.1). |
| `POST /api/v1/orders/{leg_id}/preview` | Currently disabled (`503 order_workflow_unavailable`) |
| `POST /api/v1/orders/{leg_id}/submit` | Currently disabled (`503 order_workflow_unavailable`) |

**US transition reporting (`t-0232`).** The portfolio and frozen run `portfolio_effects` use the same `us_transition` shape. `stock_exit` reports `opening_usd`, `remaining_usd`, `retired_usd`, `retired_pct` of opening stocks, `already_exited` and `exited_tickers`. An empty opening book has no retirement percentage. Unresolved or unsaved exit evidence is unavailable, not an empty book. `net_out_of_us_usd` is opening minus proposed US value (negative for inflows). Each state reports `completion_etf_value_usd` separately; `etf_pct` measures approved funds within US, and legacy `direct_index_*` still includes completion funds. With no legs, `proposed_basket` is null. Show only current holdings before a run and label run changes as proposals. Never backfill older runs from the combined bucket or current holdings.

**Approved asynchronous optimizer contract (`d-0090`; implementation/activation status is separate).** The fresh and selection POST routes acknowledge accepted work with HTTP `202`, operation ID and status URL. Fresh requests require client UUID `request_id` and accept `mode: orders_20 | full_portfolio` (default `orders_20`) plus optional proposed date; reject numeric sizing/time controls. Selection requires `request_id`, expected `basket_revision` and an explicit unique `selected_group_ids` list. Omission is invalid; `[]` is no-SELL intent. Validate membership against the run, not an arbitrary 100-group ceiling. Use the frozen mode/date/inputs and require exact requested/emitted SELL-lot set equality; incomplete selections cannot publish. Preserve selected-scope loss-first/cash counterfactuals without substituting them for intent.

The client UUID is the operation ID. `GET /api/v1/optimizer/operations/{operation_id}` reads active or terminal state; `GET /api/v1/optimizer/operations/active` discovers the account's active operation; `POST /api/v1/optimizer/operations/{operation_id}/cancel` idempotently requests stopping. Reserve one operation slot through native work, independent validation and reaping, with no request queue. Deduplicate canonical kind/run/revision/body before busy/currentness checks; identical retries recover the original outcome, conflicting UUID reuse rejects. Pin source versions and effective date once at acceptance. The client remembers the UUID before sending and never automatically reposts unknown/deleted operations.

Backend-owned work survives browser disconnection; reconnect observes without restarting. Persist a small operation record for identity, source/date/selection context, status/stage and result/reason. On backend startup, unfinished work becomes interrupted failure, never an automatic resume. Ensure prior native children cannot outlive ownership or permit premature capacity reuse. Keep statuses and financial outcomes distinct: active/stopping, completed, cancelled, failed, superseded or stale; completed outcomes distinguish a validated result, eligible partial fresh result, no improvement, inconclusive and established infeasibility. No elapsed-time telemetry, countdown or ETA. Stages identify preparation, comparison, sizing/repair, independent validation, publication and stopping.

Commit successful operation status, basket, result run/revision and Activity event together after atomic ownership/cancellation/currentness checks. Cancel marks work non-publishable before termination/reap; a commit that already won reports completion. Preserve the prior confirmed basket on unsuccessful work. Explicit Activity reset fences active work and removes its operation/idempotency records with the planning history; cleanup cannot recreate deleted rows and capacity stays reserved through reap. Never hold a DB session/write transaction across the solve.

Persist mode, effective limits, actual counts, funding, permitted/deferred actions, coverage, comparisons, frozen provenance, stock/alignment metrics and stop/validation evidence. Reads and exports return `basket_revision`; result-specific reads/exports check the expected revision and return that confirmed basket or a conflict, never a silently newer selection. Read metadata and legs consistently; no historical revision archive. Normal fresh/selection API/UI starts remain unavailable through Phase C; use only isolated synthetic test composition until coordinated Phase D retirement/activation is separately authorized. Saved current-format reads/exports remain available. See [the agreed delivery contract](optimizer_phase_c_implementation_plan.md).

Provide local transition lifecycle, progress, checked-fill confirmation, corrections and reconciliation operations distinct from broker order APIs. Require idempotent changes against the expected state; distinguish stale recommendation data from a genuine externally executed fact needing reconciliation. Do not silently lose an execution or mark a recommendation filled on a retry. Agree specific transport, schema and persistence contracts before implementation; regenerate OpenAPI and client types on contract changes.

For optimizer creation, reads, selection and exports, persist group-level wash notices with leg, ticker, side, exact affected SELL lots, reason, proposed date, verified and uncovered intervals and instructions. Reopening uses frozen evidence. Only successful authorized re-solve replaces notices. Never interpret missing notices as clearance. The unfiltered Activity reset (§4.1) does not reset transition or fill records.

## 9. Frontend contract

- Six routes in `frontend/src/router/routes.ts`: `/` (Overview), `/recommendations`, `/lots`, `/policy`, `/wash-sales`, `/activity`.
- Built with Vue 3, shadcn-vue, and Tailwind CSS 4; Pinia stores manage API state, unsaved policy form edits, and run selection; `services/api.ts` is the sole typed HTTP layer.
- `ActivityPage.vue` uses an accessible destructive confirmation before full reset; success clears cached filtered/paginated events and active/saved review state, while failure preserves them and uses the standard API error alert.
- `USAllocationTransition.vue` distinguishes current vs proposed stock retirement from ETF composition. `AllocationReview.vue` shows the direct-stock IVV comparison, denominators, coverage and date. Never derive progress locally from the ETF share.
- `PolicyPage.vue` edits the complete singleton atomically with inline validation errors. Group tax facts, separate ceilings, loss-credit assumptions, harvest criteria and approved transition settings per functional §2.2. No solver weights or separate ticker tuning control in the target editor.
- Recommendations and Overview share **20 orders** and **Full portfolio**. Keep Sync Portfolio and Refresh Prices separate; warning-only freshness, stage progress and cancellation apply to both. Re-solve only optimizer group selections. Show effective assumptions, comparisons, funded purchases and proposed versus executed progress. Tax Lots stays read-only for selection.
- In review, separate completed-trade checkboxes from group selection. Prefill recommended lot/BUY quantities and editable order prices. Support adjustments and one explicit confirmation of actuals, then show updated financial effects, remaining limits and the explicit Plan Next Batch action. No broker authorization.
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
  - *Optimizer:* test the public outcomes in functional §§2–4 and 7, including protected mixed lots, mandatory clearance and replacement bundles, marginal tax value, cash-only and pooled funding, stock retirement vs dilution, advisory IVV gaps after rounding, partial and unavailable data, budget boundaries, canonical orders and rejected re-solves.
  - *Repeated planning:* verify both modes, independent comparison, exact checked/partial fills, actual-price corrections, repeated confirmations, remaining budgets, stale results, restart, clearing Activity, voluntary sync with late/ambiguous matches, and replanning without broker reads. Test stage progress, cancellation, worker cleanup and no publication after cancellation using deterministic controls, not elapsed-time assertions.
  - *Offline search research only:* follow [the quality protocol](optimizer_quality_protocol.md). Treat 60 s for 20 orders and 300 s for Full portfolio only as preferred development/stress references. Measure quality and performance separately from application tests. Keep synthetic scale and stress observations, coverage, failures, timing distributions and economic deltas; no product timeout, latency gate or optimality claim.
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
- iShares IVV Holdings CSV (human verification pending): https://www.ishares.com/us/products/239726/ishares-core-sp-500-etf/latest-holdings.csv
