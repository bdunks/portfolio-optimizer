# Decisions and Acceptance Boundaries

Canonical decision record; [functional](01_functional_specification.md) and [technical](02_technical_specification.md) specifications retain precedence. See [AGENTS.md](../AGENTS.md) for escalation rules.

**Format for new/revised records:** stable ID, status (`Open`, `Provisional`, `Accepted`, `Superseded`), area, durable rules/boundaries, and spec/authority refs. Preserve existing IDs; when superseding, move obsolete detail to [Superseded & Historical](#superseded--historical) and link the replacement.

## Quick Index

| ID | Alias | Status | Area | Summary |
|---|---|---|---|---|
| [A](#a-tax-formulation) | — | Accepted | optimizer | Exact piecewise-linear $T(S,L)$ region enumeration; CVXPY/OSQP + CLARABEL; recompute tax after rounding. |
| [B](#superseded--historical) | — | Superseded | api | Phase 1 DEMO scope — superseded by `U3`. |
| [C](#c-computation-deadline-enforcement) | — | Accepted | optimizer | Shared monotonic 10s deadline; solver limits; kill/reap overruns; request-owner-only publish. |
| [D1](#d1-live-read-connection--order-safety-boundary) | `M006-LIVE-READ-01` | Accepted | broker / safety | Local read-only E*TRADE refresh authorized; **live broker writes/orders remain disabled**. |
| [E](#e-consolidated-recommendation-leg-api) | — | Accepted | api / optimizer | Run-level consolidated legs; one shared BUY per ticker with funding SELL dependencies. |
| [F](#f-proposed-trade-date-assumptions) | — | Accepted | optimizer | Default `America/New_York` calendar date; persisted on runs; never substitute today if null. |
| [Fractional](#fractional-legacy-cleanup) | — | Open | broker / optimizer | Preserve fractional remainders losslessly; flag as non-executable until broker support is verified. |
| [G](#superseded--historical) | — | Superseded | policy | Descendant transition sleeve — superseded by `U1`. |
| [H](#h-shared-accounting--pass-2-worker-boundary) | — | Accepted | optimizer | Pure `Decimal` `evaluate_portfolio` core; worker returns candidate only; request owner validates & publishes. |
| [I](#i-exact-lot-review-ownership-across-label-collisions) | — | Accepted | optimizer | Saved opportunities own exact broker-lot universes, not solver labels (`sale:AAPL`); lineage-based reconciliation. |
| [J](#j-persist-owner-validated-net-realized-results) | — | Accepted | optimizer | Persist `evaluate_portfolio` net realized ST/LT; never recompute gross gains or double-allocate SELL fees. |
| [K](#superseded--historical) | `M005-PERF-03` | Historical | perf | `t-0046` measurement-only checkpoint; synthetic tuning deferred. |
| [L / L1](#l--l1-oauth-lifecycle-credentials--stack) | `M006-OAUTH-01..02` | Accepted | auth | `requests-oauthlib` HMAC-SHA1 `oob`; memory-only tokens; 90m renew / 2h or ET-midnight expiry; `backend/.env`. |
| [M](#superseded--historical) | `TYPECHECK-01` | Historical | quality | Keep strict backend typing (incl. tests); reject non-finite `Decimal` exponents with `TypeError`. |
| [N–N4](#nn4-portfolio--lot-readcache-contract) | `M006-READ-01..04`, `M006-CACHE-01` | Accepted | broker / cache | Single-account binding; detail-only lots (0.5s pacing); `totalCost` authority; EQ+ETF classification; atomic lot cache. |
| [O / O2 / O3](#o--o2--o3-transaction-history--wash-coverage) | `M006-HISTORY-01..04` | Accepted | broker / wash | Marker pagination; UTC `transactionDate`; top-level normalized `transactionType`; positive `quantity`; `accountId` != `accountIdKey`. |
| [P / P1](#p--p1-balances--quotes-contract) | `M006-QUOTES-01`, `M006-BALANCE-TIME-01` | Accepted | broker | Distinct `cashBalance` / `settledCashForInvestment`; `asOfDate` = Unix ms; quotes = Unix s, 15m TTL, `REALTIME` only. |
| [Q](#q-complete-broker-generation-composition) | `M006-SYNC-01` | Accepted | broker / sync | Compose accepted readers into existing `sync_portfolio`; no HTTP in write tx; preserve `N4` race guards & exposure cache. |
| [R](#superseded--historical) | `M006-VANGUARD-01` | Superseded | market-data | Synthetic Vanguard envelope — superseded by `R1`. |
| [R1](#r1-observed-vanguard-holdings-contract) | `M006-VANGUARD-02` | Accepted | market-data | `equity`+`fixedIncome` only; exact `percentOfFunds`; blank != 0; separate industry vs policy sector; unambiguous US tickers. |
| [S](#superseded--historical) | `M006-ISHARES-01` | Superseded | market-data | Rounded `Weight (%)` — superseded by `S1`. |
| [S1](#s1-observed-ishares-itot-holdings-contract) | `M006-ISHARES-02` | Accepted | market-data | Normalize positive equity `Market Value` (ignore `Weight (%)`); exclude non-equities/zeros; unambiguous US tickers. |
| [T / T1](#t--t1-look-through-exposure-cache--overview-action) | `M006-EXPOSURE-CACHE-01`, `M006-EXPOSURE-UI-01` | Accepted | market-data / ui | Atomic SQLite exposure cache; 95-day TTL; broker sync never overwrites cached tickers; opt-in `PORTFOLIO_ENABLE_ITOT_REFRESH=1`. |
| [U](#u-surviving-policy-financial-semantics) | `M012-POLICY-01` | Partial | policy / optimizer | Midpoint pricing + `$0` fee; `gain_budget_usd` gating; TLH thresholds; 4 core weights. Structural/UI parts superseded by `U1`/`U2`. |
| [U1](#u1-singleton-policy-simplification) | `M012-POLICY-02` | Accepted | policy | Singleton `policy.id=1`; flat sleeves + `us_etf_target_pct`; ordered replacements; `VB`/`VXF` reserved for DI. |
| [U2](#u2-fresh-baseline-migration) | `M012-MIGRATION-01` | Accepted | persistence | Single fresh `0001_initial_schema.py` baseline replacing pre-alpha migration chain. |
| [U3](#u3-demo-retirement) | `M012-DEMO-01` | Accepted | product | Retire user-facing DEMO mode & `demo_policy.json` seeding; fake broker fixtures are test-only. |

---

## Active Decisions

### A. Tax formulation
- **ID:** `A` | **Status:** Accepted | **Area:** optimizer | **Spec:** Tech §6.2
- **Rule:** Preserve exact non-convex piecewise-linear $T(S, L)$. Enumerate bounded affine regions (sign/cross-netting and deduction/retained-loss breakpoints), solve each feasible convex subproblem with CVXPY/OSQP (CLARABEL fallback) under one shared deadline, and compare independently `Decimal`-validated rounded baskets against the same objective and no-trade baseline.
- **Boundary:** Rounding can cross regions—always recompute exact tax after rounding. Never claim global integer optimality or complete search after interruption. Benchmark the full search, not one region. Alternative MILP solver is deferred (`t-0057`).

### C. Computation deadline enforcement
- **ID:** `C` | **Status:** Accepted | **Area:** optimizer | **Spec:** Tech §§1, 6.5, 8
- **Rule:** Enforce a monotonic shared 10-second computation deadline with solver-native time limits, reserved repair/validation time, bounded worker processes/concurrency, overrun termination/reaping, and request-owner-only result publication.
- **Boundary:** `await` cancellation alone is insufficient; no worker may write results after timeout. Persistence/response overhead is measured separately.

### D1. Live read connection & order safety boundary
- **ID:** `D` / `D1` (`M006-LIVE-READ-01`) | **Status:** Accepted (DEMO clauses superseded by `U3`) | **Area:** broker / safety | **Spec:** Tech §5
- **Rule:** Local, read-only E*TRADE integration is owner-authorized: interactive OAuth, single managed account binding, and user-directed refresh via `POST /api/v1/portfolio/refresh` (one coherent refresh for portfolio, open-position details, and required broker-read inputs; no separate lot-refresh workflow). Preserve atomicity, coverage truth, and prior data on failure.
- **Safety boundary:** No broker order preview, approval, placement, or other broker write is authorized until separate explicit owner release authorization. No multi-account routing or unattended/background refresh. Keep credentials/tokens backend-only, bind `127.0.0.1`, and never commit credentials, account IDs, or live account payloads. Phase 5 order workflows run against deterministic fakes in automated tests only.

### E. Consolidated recommendation leg API
- **ID:** `E` | **Status:** Accepted | **Area:** api / optimizer
- **Rule:** Use a canonical run-level collection of consolidated legs with group references to leg IDs. Persist one replacement BUY per ticker with explicit dependencies on its funding SELLs; count and export each unique leg once (no duplicated nested BUY objects).
- **Boundary:** Subset recalculation resizes shared BUYs without orphaning dependencies. Group selection is never order approval.

### F. Proposed trade-date assumptions
- **ID:** `F` | **Status:** Accepted (DEMO clauses superseded by `U3`) | **Area:** optimizer
- **Rule:** Default to the current calendar date in `America/New_York` (do not advance weekends/holidays); caller-supplied date takes precedence.
- **Boundary:** Persist `proposed_trade_date` separately from account, quote, and run-creation timestamps. Reopening and subset re-solving use the stored date; if null/unrecoverable from immutable provenance, report unavailable rather than substituting today. Future preview/submission must revalidate the execution date.

### Fractional legacy cleanup
- **ID:** `Fractional` | **Status:** Open | **Area:** broker / optimizer
- **Rule:** Whole-share orders cover small-dollar and small whole-share lots (no minimum sell notional), but fractional remainders (e.g., 0.37-share DRIP lots) have no verified broker disposal/attribution support.
- **Boundary:** Preserve fractional quantities losslessly (never round up or truncate), flag unsupported fractional cleanup as non-executable, and do not block unrelated whole-share recommendations.

### H. Shared accounting & Pass 2 worker boundary
- **ID:** `H` | **Status:** Accepted | **Area:** optimizer
- **Rule:** Portfolio presentation and initial/subset optimizer effects share the pure `Decimal` `evaluate_portfolio` core (consumes frozen typed inputs and canonical legs—no web request, DB session, broker, or solver totals).
- **Boundary:** Bounded Pass 2 worker receives immutable inputs + deadline and returns a rounded candidate basket + solver metadata without writing DB results. Request owner independently validates rounded legs from source inputs, checks constraints/staleness/deadline, and alone publishes.

### I. Exact-lot review ownership across label collisions
- **ID:** `I` | **Status:** Accepted | **Area:** optimizer | **Spec:** Tech §8, Func §4.1
- **Rule:** Saved review opportunities own exact broker-lot restoration universes; solver labels (`sale:AAPL`) are not identities and never transfer ownership, rejections, notes, or public IDs across disjoint lot universes. Reconcile active components by actual lot lineage; give colliding disjoint labels distinct deterministic internal ownership keys. On splits, inherit the prior public ID at most once; retain omitted lots under one restorable opportunity.
- **Boundary:** Rejections exclude only their owned exact lot universe (restoring clears reason without selecting). Enforce currentness, source generation, exact lot intent, CAS, and full transactional rollback.

### J. Persist owner-validated net realized results
- **ID:** `J` | **Status:** Accepted | **Area:** optimizer | **Spec:** Tech §§4.2, 6.2
- **Rule:** Persist `evaluate_portfolio`'s fee-adjusted per-lot realized P/L and holding term, aggregated into SELL leg and group net ST/LT.
- **Boundary:** Never recompute gross price gains in persistence or double-allocate SELL fees. BUY fees affect cash/cost, not SELL realized P/L.

### L / L1. OAuth lifecycle, credentials & stack
- **ID:** `L` (`M006-OAUTH-01`) / `L1` (`M006-OAUTH-02`) | **Status:** Accepted | **Area:** auth | **Spec:** Tech §5
- **Stack:** Use `requests-oauthlib` / `OAuth1Session` with HMAC-SHA1 Authorization-header signing, `oob`, bounded timeouts, and disabled redirects (no custom signer or HTTPX/Authlib bridge). Inject fake transport/clock in tests; default app construction has no live OAuth transport.
- **Credentials & tokens:** Store `ETRADE_CONSUMER_KEY` and `ETRADE_CONSUMER_SECRET` in gitignored `backend/.env` (`backend/.env.example` placeholders only); never expose to frontend or inspect owner's `.env`. Keep request/access tokens in backend memory only (restart requires re-auth; no keyring).
- **Expiry:** Renew before authenticated reads when idle `> 90 min` and `< 2 hr`; reject at `>= 2 hr` or next `America/New_York` midnight. Status checks are not broker activity. Pending request tokens are one-use with short local TTL; serialize lifecycle mutations. Auth != account binding.

### N–N4. Portfolio & lot read/cache contract
- **ID:** `N` (`M006-READ-01`), `N1` (`M006-READ-02`), `N2` (`M006-READ-03`), `N3` (`M006-READ-04`), `N4` (`M006-CACHE-01`) | **Status:** Accepted | **Area:** broker / cache | **Spec:** Tech §§4.1–4.3, 5, 8; Func §3
- **Binding (`N`):** Resolve explicitly configured/bound `accountIdKey`, or require exactly one eligible brokerage account; never pick among ambiguous accounts or silently rebind. Durable first binding occurs only on atomic full-sync publication (`Q`). Fixed validated paths, bounded pagination, exact `Decimal` decoding, fail closed on missing/incomplete data.
- **Lot authority (`N1`):** Decode `PositionLotsResponse.PositionLot`: `positionLotId` (ID), `remainingQty`, `availableQty` (incl. `0`), `acquiredDate` (Unix ms → `America/New_York` calendar date). Broker `totalCost` is authoritative remaining cost; derive unit basis as `totalCost / remainingQty` (surface unrepresentable exact conversion; never substitute `price`/`totalCostForGainPct`/`adjPrice` or fabricate wash/transfer history). Optional `Product.productId` preserved when present, never fabricated.
- **Detail-only & pacing (`N2`):** Fetch lots exclusively from the position-detail path (no inline-lot decoding, no `lotsRequired=true` assumption, no PoC `data`/`empty` wrapper). Sequential detail fetches with monotonic `>= 0.5s` start-to-start spacing (2 req/s; no auto-retries). Normal reads and price updates use SQLite only.
- **Classification (`N3`):** Evidence-backed keys only (no undocumented aliases). `Product.securityType == "EQ"` + `securitySubType == "ETF"` → ETF; `securityType == "EQ"` without `securitySubType` → equity. Never classify from `productId.typeCode == "EQUITY"` (used for both).
- **Atomic cache seam (`N4`):** `POST /api/v1/portfolio/refresh` fetches portfolio + all open-position details, reconciles lot totals with position quantities (never overwrite conflicting position qty), and publishes atomically to normalized tables + singleton `LotCacheState`. `GET /api/v1/lots/cache` exposes revision/timestamps/coverage/sanitized errors. Portfolio/lot refresh is **not** a complete broker sync: it marks composite sync incomplete until full sync runs; optimizer rejects incomplete/mismatched lots. `LotCacheState.revision` counts successful explicit lot refreshes only; full sync captures it pre-HTTP and aborts on race; lot refresh checks full-sync generation + row fingerprint. No HTTP inside SQLite write transactions.

### O / O2 / O3. Transaction history & wash coverage
- **ID:** `O` (`M006-HISTORY-01`), `O2` (`M006-HISTORY-03`, supersedes `O1` except UTC date), `O3` (`M006-HISTORY-04`) | **Status:** Accepted | **Area:** broker / wash | **Spec:** Tech §5
- **Pagination & bounds (`O`):** Follow validated marker continuations on fixed account path (never arbitrary broker URLs; bounded pages, duplicate/loop detection). Neither `moreTransactions=false` nor `totalCount` proves exhaustion—require explicit consistent exhaustion evidence. Preserve requested `startDate`/`endDate` bounds separately from returned row extrema. Missing lot attribution/P&L stays unknown (never clear wash rules from order-net gains); transfers stay transfers (never invent BUY dates).
- **Dates, types & signs (`O1`/`O2`):** `transactionDate` encodes the **UTC calendar date** as trade date (do not shift UTC-midnight to prior Eastern day; keep posting/settlement dates separate). `transactionType` is top-level string only (lowercase + trim, retain original; no nested fallback). `amount` is signed cash flow; `brokerage.quantity` is **positive magnitude** for both buys and sells—recognize `Bought`/`Sold` by normalized type, not sign. DRIP emits separate `Dividend`/`Qualified Dividend` (+cash) and `Reinvestment` / `Dividend Reinvestment` (-cash) with distinct IDs; never double-count dividend as acquisition. Preserve unknown/unsupported types (options, shorts, reorg, etc.) with sanitized diagnostics and fail-closed wash coverage.
- **Account identity (`O3`):** `accountId` (plain/numeric) and `accountIdKey` (encoded) are distinct—never compare interchangeably or infer one from the other. Requests bind to `accountIdKey`; returned transaction rows validate `accountId` against the selected account's `accountId` (fail closed if missing).

### P / P1. Balances & quotes contract
- **ID:** `P` (`M006-QUOTES-01`), `P1` (`M006-BALANCE-TIME-01`) | **Status:** Accepted | **Area:** broker | **Spec:** Tech §§4–5
- **Balances (`P`, `P1`):** Map `Computed.cashBalance` → account cash and `Computed.settledCashForInvestment` → settled buying power (keep distinct; never substitute margin/sweep/withdrawal or invent reconciliation equations). Decode `BalanceResponse.asOfDate` as Unix epoch **milliseconds** (exact integer datetime; preserve raw integer separately from receipt time; never infer unit by magnitude).
- **Quotes (`P`):** Quote deduplicated union of held symbols + enabled policy replacement candidates in bounded batches (max 25/request). Configurable max quote age defaults to **15 minutes** (inclusive at boundary; future/missing/invalid rejected). Decode `dateTimeUTC` as Unix **seconds**. Only `REALTIME` maps to `good`; all other statuses stay non-actionable.

### Q. Complete broker generation composition
- **ID:** `Q` (`M006-SYNC-01`) | **Status:** Accepted | **Area:** broker / sync | **Spec:** Tech §§4–5, 8, 11
- **Rule:** Compose accepted E*TRADE readers via injected `ReadOnlyBroker` and publish through existing `sync_portfolio` into normalized tables (no second publication engine). Read prior binding and enabled candidates in a short closed session before HTTP.
- **Boundary:** Every section must resolve the same managed account; first durable binding happens only on successful publication. Reject incomplete history/quotes/lot reconciliation pre-publication; retain prior financial rows on failure; preserve `N4` race guards and independently cached exposure rows/dates.

### R1. Observed Vanguard holdings contract
- **ID:** `R1` (`M006-VANGUARD-02`, supersedes `R`) | **Status:** Accepted | **Area:** market-data | **Spec:** Tech §5, Func §6
- **Rule:** Parse `funds/{id}/holdings/latest` (`latestEffectiveDate` → `equity` and `fixedIncome` arrays only; exclude reserves/derivatives/alternate arrays). Fund identity comes from request config (absent on wire). Convert `percentOfFunds` to exact fractions; blank = unavailable (never `0`); never renormalize or infer residuals.
- **Boundary:** Keep Vanguard industry `sector` separate from policy sector; do not infer size. Emit `security` keys only for unambiguous US equity tickers; retain CUSIP/SEDOL (separate CUSIP exposure for bonds; shared CUSIP with distinct SEDOLs != duplicate; fail on duplicate listing identity).

### S1. Observed iShares ITOT holdings contract
- **ID:** `S1` (`M006-ISHARES-02`, supersedes `S` weighting/acceptance) | **Status:** Accepted | **Area:** market-data | **Spec:** Tech §5
- **Rule:** Compute equity-sleeve weights by dividing each valid positive equity's `Market Value` by the sum of all valid positive equity `Market Value`s (exact high-precision `Decimal`; ignore rounded `Weight (%)`). Exclude non-equities (signed cash is valid) and zero-valued equities with counts; fail on negative/missing/malformed equity `Market Value` or duplicate listing identity.
- **Boundary:** Preserve source sector labels without taxonomy translation; emit `security` only for unambiguous US equity tickers (distinct listings like dual `SOC` must not collide); never renormalize narrower published dimensions to hide gaps. Only ITOT is evidenced; other iShares fund URLs remain unverified.

### T / T1. Look-through exposure cache & Overview action
- **ID:** `T` (`M006-EXPOSURE-CACHE-01`), `T1` (`M006-EXPOSURE-UI-01`, DEMO clause superseded by `U3`) | **Status:** Accepted | **Area:** market-data / ui | **Spec:** Tech §5
- **Cache (`T`):** Stage configured sources (one per ticker: evidenced Vanguard, ITOT, or backend-configured local UTF-8 CSV `ticker,as_of_date,dimension,exposure_key,weight`) and publish atomically in SQLite, replacing all dimensions per refreshed ticker. Reject older/future data, redirects, non-200/partial HTTP, duplicate JSON keys in Vanguard, and missing BlackRock terminal footer in ITOT. Freshness is **95 days inclusive** from holdings `as_of_date` (not receipt time). Ordinary reads/optimizer use SQLite only; full broker sync never overwrites tickers with a successful cache publication.
- **API & UI (`T`, `T1`):** `POST /api/v1/market-data/exposures/refresh` (no request-selected URL/path) and `GET /api/v1/market-data/exposures/cache`. Overview places **Refresh ETF Look-Through** beside Allocation Targets (separate from broker sync). Local startup env `PORTFOLIO_ENABLE_ITOT_REFRESH=1` opts in only the canonical credential-free ITOT adapter (unconfigured by default).

### U. Surviving policy financial semantics
- **ID:** `U` (`M012-POLICY-01`) | **Status:** Partially Superseded (structural/API/UI parts superseded by `U1`/`U2`) | **Area:** policy / optimizer | **Spec:** Func §§2, 4; Tech §§6.1–6.3
- **Rule (surviving):**
  - **Market-value pricing:** Price SELL and BUY legs at quote midpoint `(bid + ask) / 2` (fallback `last`), with no synthetic spread haircut and `$0` order fee.
  - **Gain gating:** `gain_budget_usd` solely governs appreciated-gain sales (`0` blocks gains, `> 0` caps USD gain, `null` uncapped).
  - **TLH materiality:** `min_tlh_loss_pct` (default `3.0`, `0` disables) and `min_tlh_loss_usd` (default `100.00`, `0` disables) filter trivial loss lots without blocking DI→ETF small-lot cleanup or out-of-band rebalancing.
  - **Core weights:** 4 non-null `Decimal` objective weights (`band`, `allocation`, `tax`, `cleanup`), each `>= 0` with positive sum.

### U1. Singleton policy simplification
- **ID:** `U1` (`M012-POLICY-02`) | **Status:** Accepted | **Area:** policy | **Spec:** Func §§2, 4; Tech §§4, 8–9
- **Rule:** Singleton `policy.id = 1`, atomic complete saves, `GET` 200 with `null` policy + backend-owned unsaved defaults before first save, immutable run snapshots, flat sleeves with `us_etf_target_pct` (`0–100`, DI complement `100 - us_etf_target_pct`), and ordered replacement lists. `VB` and `VXF` are reserved for DI (conflicting entries are field errors).
- **Supersedes:** `G` (descendant transition sleeve) and `U`'s revisions/activation, separate `/policy/validate` & `/policy/defaults` endpoints, hierarchical sleeve roles, enabled flags, holding overrides, editable tax constants, separate ST/LT gain limits, batch turnover cap, sector drift cap, and old editor drawers.

### U2. Fresh baseline migration
- **ID:** `U2` (`M012-MIGRATION-01`) | **Status:** Accepted | **Area:** persistence | **Spec:** Tech §§4, 10
- **Rule:** Use one fresh `0001_initial_schema.py` baseline replacing the 15 pre-alpha migrations; approved tasks edit it in place. Supersedes `U`'s backward-safe migration requirement for this pre-alpha reset only.

### U3. DEMO retirement
- **ID:** `U3` (`M012-DEMO-01`) | **Status:** Accepted | **Area:** product | **Spec:** AGENTS.md, Func/Tech specs
- **Rule:** Retire user-facing no-credentials DEMO mode and `demo_policy.json` seeding. Deterministic fake broker fixtures remain solely for automated tests.
- **Supersedes:** Product DEMO requirements in `B`, `D1`, `F`, and `T1` (`D1`'s live-read authorization and live-write prohibition remain unchanged).

---

## Superseded & Historical

- **`B`** *(Superseded by `U3`)* — Phase 1 offline/DEMO endpoint scope and DEMO labeling.
- **`G`** *(Superseded by `U1`)* — Descendant `is_transition_destination` sleeve progress model; replaced by flat `us_etf_target_pct`.
- **`K` (`M005-PERF-03`)** *(Historical)* — `t-0046` measurement-only perf checkpoint; real-data optimization deferred. `A`/`C`/`H` remain mandatory.
- **`M` (`TYPECHECK-01`)** *(Historical)* — Strict backend typing repair (`mise run typecheck:backend`); keep strict checking including tests, and reject non-finite `Decimal` exponents with `TypeError`.
- **`O1` (`M006-HISTORY-02`)** *(Partially superseded by `O2`)* — Nested transaction-type/negative-SELL assumptions replaced by `O2`; surviving UTC `transactionDate` rule is retained in `O2`.
- **`R` (`M006-VANGUARD-01`)** *(Superseded by `R1`)* — Initial synthetic Vanguard wire envelope.
- **`S` (`M006-ISHARES-01`)** *(Superseded by `S1`)* — Rounded `Weight (%)` ITOT weighting; adapter boundaries carried into `S1`.
