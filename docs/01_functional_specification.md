# Portfolio Optimizer — Functional Specification

**Scope:** Local, single-user, single-account decision-support app for one managed E\*TRADE brokerage account.
**UI reference:** `docs/portfolio_tax_optimizer_reference.html` (visual/layout reference only; illustrative numbers never override this spec).

## 1. Purpose and boundaries

On demand, analyze the current portfolio in a **single managed E\*TRADE brokerage account** and recommend a **priority-ranked, small-batch basket of specific tax-lot SELLs and 0.01-share-increment BUYs** that jointly:

1. Maintain configurable strategic allocations and risk/exposure bounds.
2. Harvest economically worthwhile stock and ETF losses. The retained-loss target limits discounted carryforward credit, not which losses may be realized; there is no separate reward for qualifying losses.
3. Permit appreciated-lot sales, including legacy-lot and full-position cleanup, only within both configured limits. Losses can reduce modeled incremental tax cost but do not create gain-budget capacity.
4. Progressively transition US direct indexing into configured US ETFs (e.g., VTI/ITOT) in manageable trade batches without bulk forced liquidation.
5. Explain tax, cash, exposure, lot-count, and position-count effects and why each trade group is prioritized.

**No orders execute automatically.** There is no user-facing DEMO mode or policy auto-seeding. A valid run can return **no beneficial trades** or a documented infeasible result. Multi-account aggregation, multi-year projections, unattended trading, tax-return preparation, outside-account imports, public hosting, and multi-user administration are out of scope.

## 2. Configurable allocation and tax policy

Allocation Policy is a single complete configuration saved atomically with **Save Policy**. There are no drafts, revisions, activation workflow, holding overrides, or manual holding reassignment. Backend defaults remain unsaved on first use; a failed save preserves the prior saved policy. Saved optimizer runs freeze an immutable snapshot of the policy used.

### 2.1 Sleeves, US transition, and holding resolution

- **Sleeves:** Flat, editable, reorderable, and removable. Each defines a key, name, order, target percentage (0–100 exact decimal), drift band, and an ordered list of distinct replacement ETF tickers (with wash-sale warnings when restricted). All sleeve targets, including explicit cash, must sum to **exact 100%**.
- **ETF buy preference:** Within each sleeve, the saved candidate order chooses the BUY ticker after wash-sale exclusions; the optimizer chooses its quantity. Use at most one BUY ticker per sleeve per basket. Do not fall through to a lower-ranked candidate for tradability, score, cash, missing marks, or share-increment rounding.
- **US ETF vs. direct indexing:** The US sleeve defines an ETF target percentage (0–100, default 100) **within the US sleeve**; the direct-indexing target is its complement (`100 - US ETF target`). Display current holdings, proposed-basket exposure, and policy target separately, labeling whether each percentage is whole-portfolio or within-US. Measure transition progress as approved US-sleeve ETF value divided by total US-sleeve value (unavailable if the US sleeve has no value). Transition is gradual and never forces liquidation to reach target.
- **Holding resolution:**
  1. Match classified holdings against configured sleeve ETF replacement lists first (each ticker belongs to at most one sleeve).
  2. Otherwise, map classified individual US equities and reserved completion ETFs (`VB`, `VXF`) to the US direct-indexing container. Reject `VB` and `VXF` as replacement-list entries.
  3. Cash resolves explicitly to the cash sleeve when configured.
  4. An unclassified broker holding always stays unassigned (never matched by a candidate list or completion-ETF label). Its market value is included in account totals but excluded from cash and ETF/direct-index exposure. Surface unresolved noncash holdings as blocking errors.

### 2.2 Tax, batch, and optimizer settings

- **Tax & Batch Settings (12 fields):** ST and LT tax rates (exact decimal fractions; missing rates make estimated dollar tax benefit unavailable), ST/LT loss carryforwards, YTD realized ST/LT P/L, target retained net loss, gain budget (`0` blocks appreciated sales; positive caps them; blank is uncapped), max incremental tax cost, max sell tickers per batch, max sell lots per batch, and max total orders per batch.
- **Advanced Optimizer Settings (collapsed by default, 6 fields):** minimum TLH loss % and USD thresholds, plus four objective weights (band violation, allocation drift, tax cost, and cleanup/consolidation).
- **Fixed model assumptions (not editable):** $3,000 annual ordinary-income loss deduction limit and 0.50 carryforward discount factor. No other tunables (e.g., sector or turnover caps) are exposed.

The gain budget applies per basket to the sum of positive realized gains across individual sold lots, with no offset for realized losses, year-to-date losses, or carryforwards. A $0 gain budget prohibits all appreciated-lot sales. A $0 maximum incremental tax cost instead requires a nonpositive modeled tax change; it permits appreciated-lot sales if the separate gain budget and all other constraints also allow them.

## 3. Wash-sale and cost-basis semantics

- **Single-account scope (DRIP disabled):** All holdings, lots, cash, and wash-sale checks are scoped strictly to the single managed E\*TRADE account. Assume DRIP is disabled and no substantially identical trading occurs in outside/spouse accounts.
- **Authoritative broker basis:** Honor E\*TRADE (GainsKeeper) adjusted cost basis, remaining-share total cost, and tacked acquisition dates as authoritative. Full lot sales realize exact total basis; partial sales allocate basis pro rata by exact ratio. Exact ratios govern eligibility, wash classification, tax netting, and validation; nonterminating displayed values are flagged as approximate and never decide feasibility.
- **30-calendar-day lookback:** Before proposing a loss sale of security $X$, inspect acquisitions (BUYs) of $X$ in the prior 30 calendar days (`trade_date - 30 days`) and in the proposed basket. Block loss sales of $X$ unless 100% of shares of $X$ acquired in the prior 30 days are also sold in full in the same trade group.
- **30-calendar-day forward restriction:** After an executed or proposed loss sale of $X$, enforce and display a do-not-buy restriction for $X$ from `loss_sale_date` through `loss_sale_date + 30 calendar days` (eligible on day `+31`), showing the trigger trade and next eligible date.
- **Replacement ETF assumption:** Distinct approved replacement tickers are treated as not substantially identical solely under the user's configured policy assumption—not as a tax safe harbor. No general similarity classifier is required.
- **ETF TLH replacement and wash fallback:** An ETF TLH SELL requires a positive BUY of the highest-ranked wash-sale-eligible alternative from the whole saved sleeve list, excluding the harvested fund. No separate pair/trio configuration is needed; never publish an orphaned ETF harvest. Use the next eligible candidate in saved order while a proposed or executed loss sale blocks the preferred fund. Later BUYs resume the preferred fund when it is eligible again; do not sell a retained alternative just because the preference changes. Independent non-harvest SELL reasons remain eligible.
- **Incomplete wash history during planning:** When a successfully published snapshot covers only part or none of the required dates, check all available evidence. A date gap alone does not exclude an otherwise eligible loss SELL (including cleanup or rebalancing) or BUY. Recommend normally and flag each affected recommended trade group for manual verification. A review flag is neither wash clearance nor a reason to skip a preferred ETF. Known conflicts and independently blocking data defects still take precedence.

## 4. Application screens

Wide desktop is primary, with usable tablet layouts, keyboard navigation, and clear empty/error states. All displayed values come from the backend API.

| Screen | Required behavior |
| --- | --- |
| **Overview** | Header sync popover (as-of, status, coverage); headline KPIs (estimated tax benefit, realized ST/LT, position/lot counts, US transition progress); current, proposed-basket, and target allocations; Run Optimizer / Review Trades actions; compact ETF look-through footer with coverage/source date and manual click-only refresh for default canonical ITOT data (never auto-refreshed on startup, cache read, sync, or page load). |
| **Recommendations** | Explicit Run Optimizer; priority-ranked open trade-group cards with display-only sleeve filter pills. Recommendation group selection (including select-all/clear) triggers a backend re-solve only for runs with the current quantity-rule version; lots are optimizer-selected and cannot be manually picked. Pre-marker and older-version runs remain historical read/export only and require a fresh run before basket changes. Replacement BUY legs are auto-sized inline and cannot be toggled independently. Bottom bar shows confirmed canonical basket totals; review modal shows execution dependencies, details, and CSV/JSON export. No order approval or placement. |
| **Tax Lots** | Server-driven account-wide search, filter, sort, security → lot grouping, and pagination showing broker lot ID, acquired date, remaining shares, total and per-share adjusted basis (flagged when approximate), quote-backed price and unrealized dollar/% P/L when available, or a visibly flagged same-generation position-value price/P&L estimate for quote-free E*TRADE syncs; ST/LT, cleanup, sleeve, and restriction flags. Lots are read-only for optimizer selection; the page may indicate which lots are included in the loaded recommendation run.
| **Allocation Policy** | Flat editable/reorderable/removable sleeves, explicit cash, US ETF/DI target split, compact ETF candidate editor with wash-sale warnings, 12 Tax & Batch fields, collapsed 6-field Advanced Optimizer drawer, and single atomic Save Policy with inline validation errors. |
| **Wash Sales** | Managed-account acquisition/loss history, active and proposed security-specific restrictions, conflicting transactions, affected lots, and do-not-buy-through dates. |
| **Activity** | Audit log of sync, policy, optimizer run, selection, and (future) order/reconciliation events with timestamps and errors; reopen saved runs read-only with their frozen assumptions. |

### 4.1 Trade groups, batching, and review

Groups reflect economic intent: stock loss harvest + ETF replacement, appreciated/small-lot consolidation within tax/gain budgets, ETF pair/triplet swap, or sleeve-drift / `0%`-target sleeve exit. Each run produces a small, self-contained batch honoring the configured ticker, lot, and total-order caps:

- **Sell leg:** ticker, exact broker lot ID(s) with per-lot share breakdown (multiple lots of one ticker consolidate into one ticker SELL leg with explicit multi-lot attribution), acquired date, exact full or partial remaining-lot shares (full exits preferred, not required), adjusted basis, estimated price/as-of, ST/LT term, and realized P/L.
- **Buy leg:** ticker, shares in 0.01 increments, estimated price/notional, policy sleeve, and exposure role.
- **Group:** priority and concise rationale (separate from execution dependency order), net tax impact, gain-budget usage, cash/drift/exposure effects, position and lot reduction, wash status, and execution dependencies.
- **Manual wash review:** On each affected group card and in basket review, identify the ticker, loss SELL lot(s) or BUY, proposed date, verified coverage and uncovered dates. Ask the user to check acquisitions for a loss SELL or executed loss sales for a BUY. Combine repeated notices without losing affected lots. Do not show these notices or rejected-candidate details as basket-header warnings. Preserve genuine run-wide warnings and meaningful no-trade explanations. Review is informational during planning; no new acknowledgment, selection or export gate is introduced.


For new E*TRADE runs, held SELL and BUY tickers keep the exact same-generation position-value ratio `market_value_usd / shares`; an invalid held mark never falls back to a quote. During Sync Portfolio, fetch quotes only for eligible unheld configured tradable fund BUY candidates with a valid policy assignment. Require a valid broker timestamp and a positive last trade price. Quote status and age do not block sync or optimization or trigger a warning; both actions can run outside market hours and on weekends. Use the reported last trade as the candidate mark, not a bid/ask estimate. Any failed quote read or validation preserves the previous complete financial snapshot; any later missing required cached mark blocks the run and names affected tickers with a Sync Portfolio instruction.

For newly created, marker-authorized E*TRADE runs, freeze accepted cached marks and their persisted provenance for solving, exact validation, publication checks, and same-run review. Run Optimizer performs no broker access; it uses only saved CurrentQuote rows from the current generation and does not check quote age at run creation. Keep held SELL valuation on exact position ratios with no quote fallback, persist the new pricing provenance as `etrade_sync_candidate_quotes_v1`, and do not represent candidate quotes as held quote coverage. Pre-marker runs, including legacy no-mode and `etrade_candidate_quotes_v1` pricing modes, remain historical read/export only and cannot be re-solved; a fresh optimizer run is required before basket changes.

Retain no-trade, infeasible, stale-data, and incomplete-tax-profile states honestly without fabricating figures. Never present an orphaned sell or replacement buy as executable.

## 5. Manual E\*TRADE order placement (deferred / disabled)

Order preview and submission are currently disabled and will only be enabled when permitted by E\*TRADE terms/account capabilities and explicit owner authorization. When enabled:

- Optimizing, selecting recommendation groups, or saving policy never submits an order.
- Each individual order requires a fresh broker preview and a separate, contemporaneous affirmative authorization identifying account, side, ticker, exact BUY quantity in 0.01-share increments or exact SELL quantity, order terms, and exact sell lot IDs—no blanket group approval, unattended retry, or silent continuation.
- Immediately before submission, recheck balances, quote freshness, broker-verified current lot quantities and lot IDs (`remainingQty` is only the optimizer planning ceiling, not broker-verified executable quantity or an order-reservation check), wash rules, and dependencies. Reconcile fills, partial fills, rejects, cancellations, and broker lot attribution, invalidating stale dependent recommendations.

## 6. Point-in-time workflow

1. **Sync** the managed account’s 30-day transaction history, then balances, positions, and exact per-position lots; request eligible unheld candidate quotes without claiming held quote coverage; quote failure preserves the previous snapshot. Keep the last decoded row per transaction ID and skip rows dated after the local history end date; skipped rows do not block sync or enter the snapshot. Use investable cash (`Computed.cashAvailableForInvestment`) and settled cash (`Computed.settledCashForInvestment`); if the balance has no broker as-of, label the snapshot using the response receipt time. Validate completeness before atomic publication.
   If an individual position-lot detail read returns a non-auth HTTP/transport failure or no detail/lots, omit that holding and its lots from this refresh, continue reading the other positions, and warn in Overview that E*TRADE did not return tax lots and totals/analysis exclude the listed ticker(s). The next successful sync retries every listed holding and clears the warning when none are omitted; account-wide, authentication, malformed-lot, exact-basis, and reconciliation failures still preserve the prior complete snapshot.
2. **Validate** saved policy, holding resolution, same-generation held-position marks, remaining lot quantities, wash history, cash, and restrictions.
3. **Create a run** only on explicit optimizer request. For E*TRADE, use validated current-generation cached quotes for eligible unheld fund BUY candidates; Run Optimizer makes no broker requests and blocks with affected tickers plus a Sync Portfolio instruction when a required mark is unavailable. Other sources keep their existing price inputs.
4. **Optimize** a small batch jointly within batch caps, IRS tax netting, non-worsening drift bounds, cash, and wash-sale constraints; choose exact full or partial SELL quantities up to each lot's remaining shares (preferring full exits) and BUY quantities in 0.01-share increments, then independently validate in exact arithmetic.
5. **Review** ranked groups and export CSV/JSON without placing orders. For runs marked `lot_quantity_authority: "remainingQty"`, adjust recommendation group selection and re-solve replacement buys from frozen inputs without network access. Pre-marker runs and runs from older quantity-rule versions remain historical read/export only; create a fresh run before changing their baskets. Reopen saved results with their original review notices. On permitted re-solves, refresh notices for the resulting groups using the frozen history and proposed date. Include affected-group notices in CSV and JSON exports.
6. **Execute (when enabled)** individually approved orders one at a time, reconcile fills, re-sync, and run the next batch.

## 7. Failure behavior and verification

| Condition | Required behavior |
| --- | --- |
| Invalid policy or unresolved noncash holding | Reject Save Policy with inline field errors and preserve prior saved policy. Block affected recommendations. |
| Unclassified broker holding | Retain complete position/lot/value data in account totals (excluded from cash and ETF/DI exposure); block new runs and re-solves while current; keep historical runs readable. |
| Pre-marker optimizer run or run from an older quantity-rule version | Preserve its snapshot, fingerprint, and saved basket for history and export; reject basket changes/re-solving with a clear instruction to create a fresh run. |
| Account-wide/incomplete or malformed E*TRADE sync, including auth/session failure, malformed returned lots, or lot reconciliation mismatch | Do not publish; preserve the previous complete generation. |
| Individual E*TRADE lot detail unavailable (non-auth HTTP/transport failure or absent/empty detail) | Omit that holding and its lots for this complete sync only; warn with all omitted tickers, and state that totals/analysis exclude the holding(s). Retry all listed holdings on the next sync; no acknowledgment or downstream workflow warning is added. |
| Missing/unusable same-generation planning mark | Publish the complete sync generation, but block recommendations and report affected tickers. Positive nonterminating exact ratios are usable. |
| Missing lot basis, acquired date, or remaining quantity | Block actionable sale for that lot and report the data-quality reason. |
| Blocking wash conflict | Exclude the affected action and identify the triggering conflict or restriction. Preserve the same-group full-disposal exception in §3. |
| Verified history does not span the proposed trade’s wash window, with no other blocker | Keep the action eligible for planning and require a manual-verification notice on each affected recommended group, not a basket-level failure. |
| Deselecting recommendation groups | Re-solve consolidated replacement BUY legs; reject incomplete or infeasible selections. |
| Insufficient settled cash, shares, or hard constraint breach | Repair/re-optimize or refuse; never output infeasible orders. |
| No beneficial trades | Return **No beneficial trades identified** with explanation. |

Automated tests cover local financial semantics, exact policy validation, IRS netting, wash-sale logic, optimizer small-batch constraints, subset re-solves, and UI workflows. **Real E\*TRADE OAuth, sync, market-data fetches, and future order flows must be tested by a human against a live account.**

## 8. External references

- E\*TRADE API & terms: https://developer.etrade.com/getting-started/developer-guides · https://developer.etrade.com/support/terms-of-use
- IRS Publication 550: https://www.irs.gov/publications/p550
