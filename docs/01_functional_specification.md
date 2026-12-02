# Portfolio Optimizer — Functional Specification

**Version:** 1.3 · **Date:** 2026-11-05 · **Scope:** local, single-user, single-account application  
**UI reference:** `docs/portfolio_tax_optimizer_reference.html` (design and interaction reference; example figures only).

## 1. Purpose and boundaries

On demand, use the current portfolio in a **single managed E*TRADE brokerage account** to recommend a **priority-ranked, small-batch basket of specific tax-lot SELLs and whole-share BUYs**. Jointly:

1. Maintain configurable strategic allocations and appropriate risk/exposure constraints within the managed account.
2. Harvest economically worthwhile individual-security and ETF losses up to a configurable retained tax-loss target.
3. Permit appreciated-lot sales when losses offset gains or configured gain/tax budgets allow them, including shedding small legacy lots (e.g., prior DRIP lots) and full positions to simplify holdings.
4. Prefer progressive replacement of US direct indexing with VTI/ITOT in **manageable, configurable trade batches** without tax-inefficient or bulk forced liquidation.
5. Show tax, cash, exposure, lot-count and stock-count effects and why each recommendation is prioritized.

**No orders execute automatically.** A valid run can return **no beneficial trades** or a documented infeasible result. Multi-account aggregation, multi-year projections, unattended trading, tax-return preparation, outside-account data imports, public hosting and multiuser administration are out of scope.

## 2. Configurable allocation and tax policy

Allocation Policy is one complete policy saved atomically with **Save Policy**. A saved policy is replaced as a whole; there are no drafts, revisions, activation, manual override, holding reassignment, or policy auto-seeding. Defaults are supplied by the backend, remain unsaved on first use, and do not overwrite saved state. A failed validation or save preserves the prior saved policy. Runs retain an immutable snapshot of the policy used.

Sleeves are flat, editable, reorderable, and removable. Each has a stable key, name, order, target, drift band, and ordered replacement ETF list. Targets are exact decimal percentage points from 0 through 100 and all sleeve targets, including explicit cash, must sum to exactly 100%. The US sleeve has `us_etf_target_pct` from 0–100 (default 100); its direct-indexing target is the complement, `100 - us_etf_target_pct`. Show current holdings, proposed-basket exposure, and policy target separately; transition is gradual and must not force liquidation to reach target.

Resolve classified holdings first by configured ETF membership in ordered candidate lists. When no candidate matches, classified individual US equities and `VB`/`VXF` fall back to DI. An `UNCLASSIFIED` holding always remains unassigned—even if a policy candidate or completion-ETF label would otherwise match—and its reported value is included in account totals but not treated as cash or ETF/direct-index exposure. Reject `VB` and `VXF` as replacement-list entries because they are reserved for DI. Surface unresolved noncash holdings as errors; do not provide override or reassignment controls. Cash resolution remains explicit and separate.

Tax & Batch Settings contain exactly these 12 fields: `short_term_tax_rate`, `long_term_tax_rate`, `st_loss_carryforward_usd`, `lt_loss_carryforward_usd`, `ytd_realized_st_usd`, `ytd_realized_lt_usd`, `target_retained_net_loss_usd`, `gain_budget_usd`, `max_incremental_tax_cost_usd`, `max_sell_tickers_per_batch`, `max_sell_lots_per_batch`, and `max_total_orders_per_batch`. A collapsed Advanced Optimizer Settings group contains exactly six fields: `min_tlh_loss_pct`, `min_tlh_loss_usd`, and four `objective_*_weight` parameters. No other policy tunables, including sector or turnover caps, are exposed. Rates are exact decimal fractions; money uses USD decimals; counts are integers. Missing tax rates make estimated dollar tax benefit unavailable. The $3,000 ordinary deduction limit and 0.50 carryforward discount are fixed model assumptions, not editable settings. Tax netting and wash-sale semantics remain unchanged.

### 2.1 US allocation

The US ETF target and DI complement are percentages **within the US sleeve**; the US sleeve’s strategic target is a percentage of the whole portfolio. Measure transition progress as the value of approved ETFs assigned to the US sleeve divided by total US sleeve value. If that sleeve has no value, show the mix as unavailable. Label the denominator in current, proposed-basket, and configured target views.

### 2.2 Tax, batching, and optimizer settings

Present the 12 Tax & Batch fields and six retained optimizer fields described above. Keep advanced settings collapsed by default. Do not expose removed tunables.

### 2.3 Approved ETF sets

Each sleeve has a compact editor for its ordered replacement ETF candidates: add, remove, and reorder entries. Lists replace atomically and contain distinct eligible tickers; reject `VB` and `VXF`. Display a wash-sale warning when a candidate is restricted; existing wash-sale and portfolio constraints determine eligibility.

## 3. Wash-sale scope (single managed account, DRIP disabled)

- All holdings, lots, cash and wash-sale tracking are scoped strictly to the **single managed E*TRADE brokerage account**. DRIP is assumed disabled on the managed account.
- Honor E*TRADE-reported (GainsKeeper) adjusted cost basis and tacked acquisition dates on all existing open tax lots as authoritative.
- For each open E*TRADE lot, `PositionLot.totalCost` is the authoritative total basis for its remaining shares: a full sale realizes that exact total basis and a partial sale allocates it pro rata to shares sold. Exact ratios govern candidate eligibility, wash-sale classification, tax calculations and independent basket validation. If a per-share ratio or realized amount does not terminate as a decimal, report it using deterministic 12-place half-even rounding; flag approximate unit basis as `lot_unit_basis_approximate` and surface `nonterminating_lot_realized_pl_reported_to_12_decimal_places` in recommendation warnings. Approximate reports never decide feasibility.
- **30-calendar-day lookback rule (aligned to E*TRADE):** Before proposing a **loss** sale of security $X$, inspect acquisitions (BUYs) of security $X$ in the managed account during the preceding **30 calendar days** (`trade_date - 30 days`) and in the proposed basket. If any acquisition of $X$ occurred in the prior 30 calendar days, **block all loss sales of $X$** unless 100% of shares of $X$ acquired in the prior 30 days are also sold in full in the same trade group (leaving no retained replacement lot onto which disallowed basis would attach).
- **30-calendar-day forward restriction:** After an executed loss sale of security $X$ (or when a loss sale of $X$ is included in the proposed basket), enforce and display a **30-calendar-day no-buy restriction** (`loss_sale_date` through `loss_sale_date + 30 calendar days`, eligible on day `+31`) for security $X$. Show the trigger trade and next eligible purchase date; revalidate the full basket before any order.
- Treat distinct approved replacement tickers as not substantially identical only under the user’s configured modeling assumption. Inclusion in a replacement list is not a wash-sale safe harbor. No general similarity classifier or identity graph is required.
- Assume no relevant substantially identical transactions in other or spouse accounts **outside the managed E*TRADE account**. No multi-account or outside-account import workflow is required. **Incomplete required E*TRADE history** for the managed account blocks affected recommendations, never silently passes them.

## 4. Application screens

| Screen | Required behavior |
|---|---|
| **Overview** | Compact header sync popover with as-of, status and coverage; KPIs for estimated tax benefit, realized ST/LT, position/lot count and gradual US transition progress (no Risk tracking KPI); current, proposed-basket, and target allocations; Run Optimizer / Review Trades; one-line ETF look-through footer with coverage/source date and manual click-only refresh. Look-through refresh never runs on sync or page load; saved recommendations and targets remain unchanged, and a new optimizer run uses refreshed cache data. US transition is flat; show no proposal until a selected basket exists. |
| **Recommendations** | Explicit Run Optimizer with default date; priority-ranked open cards with sleeve pills as display-only filters. Group and exact-lot selection, including batch select-all/clear, request backend re-solves. BUY legs are auto-sized inline and cannot be toggled independently. Show a confirmed canonical summary at the bottom; review dependencies/details and CSV/JSON in a modal. Overview shows allocation effects; Activity can reopen runs read-only. No approval or order capability. |
| **Tax Lots** | Server-driven account-wide search/filter/sort/group and pagination for security → lot rows; show broker lot ID, acquired date, remaining/available shares, authoritative total basis, adjusted per-share basis (flagged when approximate), price, unrealized dollar/% P/L, ST/LT, cleanup, sleeve and restriction flags. Explicitly submit the complete desired lot-ID set against the observed generation; only an explicitly applied empty set clears it. Never merge deltas or create runs implicitly. Keep intent, confirmed selection and approval distinct. |
| **Allocation Policy** | Flat editable/reorderable/removable sleeves, explicit cash, ordered replacement candidates and the US ETF/DI complement; exact 100% validation; 12 Tax & Batch fields and six advanced fields. Compact add/remove/reorder ETF editor with wash-sale warnings. Single atomic Save Policy; invalid save preserves saved state. No drafts, activation, override, reassignment, or extra tunables. |
| **Wash Sales** | Managed-account E*TRADE acquisition/loss history and current security-specific restrictions, conflicting transactions, affected lots and do-not-buy-through dates in a filterable list/calendar. |
| **Activity** | Reopen past optimizer runs and see frozen assumptions; policy change, sync, recommendation selection, approval, order/fill and reconciliation events with timestamps and errors. |

The HTML mockup supplies layout guidance only. All live values come from the API; there is no user-facing DEMO mode or auto-seeding. Wide desktop is primary, with usable tablet layouts, keyboard navigation and meaningful empty/error states.

### 4.1 Recommendation detail, batching and review

Group by economic intent: individual-stock harvest plus ETF exposure, appreciated-lot / small-lot consolidation with tax offsets/budgets, ETF pair/triplet swap, or asset-class drift correction (including exiting a `0%`-target sleeve such as municipal bonds). Each optimizer run produces a **small, self-contained batch** respecting the configured batch limits (`max_sell_tickers_per_batch`, `max_sell_lots_per_batch`, `max_total_orders_per_batch`) rather than attempting to liquidate hundreds of direct-index lots at once.

- **Sell leg:** ticker, exact broker lot ID(s) and per-lot share breakdown (multiple lots of the same ticker sold in a batch may be consolidated into a single ticker SELL order with explicit multi-lot attribution), acquired date, available/proposed *whole* shares (or full legacy lot cleanup), adjusted basis, estimated price/as-of, ST/LT term and estimated realized P/L.
- **Buy leg:** ticker, whole shares, estimated price/notional, assigned policy sleeve and exposure role.
- **Group:** priority and rationale, net expected tax impact, gain budget usage, turnover, cash effects, current-vs-proposed sleeve drift, US tracking/factor impact, stock-position and tax-lot reduction, wash status and execution dependencies.

Explicitly run the optimizer (using its default date) to create priority-ranked open recommendation cards. Sleeve pills are display-only; group selection or exact SELL-lot selection, including batch select-all/clear across all sleeves, requests a backend re-solve. BUY legs are sized automatically and displayed inline; they cannot be independently toggled or orphaned from their SELL dependencies. Show only the confirmed canonical selection summary at the bottom. The review modal presents dependencies and details and offers CSV/JSON export with run, policy and as-of context. Overview displays allocation effects; Activity may reopen prior runs read-only. No recommendation action approves or places an order. Retain no-trade, infeasible, stale-data and incomplete-tax-profile states without fabricating figures; show concise priority rationale, not a spurious precision score. Ranking by importance is separate from dependency-aware execution order. No orphaned sell/replacement buy may be presented as executable.

## 5. Manual E*TRADE order placement (last phase)

- Running optimization, selecting a group or saving policy **cannot submit an order**. Orders are sent only after deliberate user action in the order-review workflow.
- Users review a small batch. Display planned **sequence**, linked sell/buy dependencies and exact pending order terms; keep a review queue without implicit authorization of future legs.
- **Each exact order** requires a fresh broker preview and a **separate discrete, contemporaneous affirmative authorization**, identifying the managed account, side, ticker, quantity, order terms and specific sell lot IDs. No unattended retry, blanket group approval or silent continuation.
- Recheck balances, quote age, available shares, lot IDs, wash rules and downstream dependencies immediately before submission. Reconcile fills, partial fills, rejects, cancellations and actual broker lot attribution; invalidate stale dependent recommendations and re-optimize as needed.
- Enable placement only when permitted by E*TRADE's applicable terms/account capabilities; recommendation/export-only remains fully functional.

## 6. Point-in-time workflow

1. **Sync** the managed E*TRADE account's holdings, lots, cash and relevant recent transactions, plus prices and cached Vanguard/iShares ETF look-through exposure data. Validate pagination, freshness and completeness; preserve broker-reported basis adjustments.
2. **Validate** saved policy sums, holding-to-sleeve resolution, usable quotes, lot availability, target/ETF eligibility, required acquisition history, account cash and restrictions.
3. **Generate and rank candidates:** harvestable individual-stock and ETF lots (screened by `min_tlh_loss_pct` and `min_tlh_loss_usd`), small-lot / full-position cleanup candidates, acceptable-gain exits (governed by `gain_budget_usd`), replacement ETF buys, and sleeve-drift / `0%`-target sleeve exits.
4. **Optimize small batch jointly:** select the top candidate batch within configured batch limits (`max_sell_tickers_per_batch`, `max_sell_lots_per_batch`, `max_total_orders_per_batch`) and solve for exact lot-sale and replacement-buy quantities subject to IRS tax netting, retained TLH target, allocation with non-worsening drift slack, tracking/exposure, account cash, and wash-sale constraints.
5. **Integerize and independently validate:** whole-share sells/buys with explicit lots, exact `Decimal` tax netting and cash accounting, and hard risk constraints; return ranked explanatory groups or a no-trade/infeasible outcome.
6. **Review:** save run, inspect impact, select a group/lot subset (re-solving replacement buys as needed) and revalidate, without executing anything.
7. **Optional final-phase submission:** approve specific orders one at a time, reconcile results, sync and refresh remaining recommendations for the next batch.

## 7. Failure behavior and acceptance

| Condition | Required behavior |
|---|---|
| Invalid policy targets or unresolved holdings | Reject Save Policy with visible field errors; preserve the previously saved policy. Block affected recommendations for unresolved noncash holdings. |
| Unclassified broker holding | Retain an otherwise complete position with absent or unsupported classification as `UNCLASSIFIED`, preserving broker identity, shares, lots, exact basis and reported market value. Include the value in account totals, but not cash or ETF/direct-index exposure; do not infer eligibility from identifiers or policy labels. Block new optimizer runs and re-solves while one is current, keep saved runs read-only, and retain the previous generation if a required source read or validation fails. |
| Incomplete/malformed E*TRADE sync or stale/unknown quote | Do not publish partial state as complete; block affected candidates and report coverage and freshness. |
| Missing acquired date, available quantity, or adjusted basis | Block actionable lot sale; show source/data-quality reason. |
| Same-security wash conflict or missing required E*TRADE acquisition history | Block affected harvest and show conflicting transaction/restriction. |
| Lot-intent source generation changes or a requested set is rejected | Clear stale staged intent when generation changes; show rejection without changing backend-confirmed basket. |
| Deselecting sell lots/groups in a batch | Re-solve consolidated replacement ETF buy legs and reject incomplete/infeasible selected baskets. |
| Insufficient settled funds, shares, or hard risk limits | Repair/re-optimize or refuse; never suggest infeasible executable orders. |
| No attractive trades | Show **No beneficial trades identified**, with reason. |
| Stale preview, changed order terms or partial fill | Require new exact approval and revalidation before dependent submission. |

**Acceptance tests:** flat sleeves including explicit cash with exact 100% validation and atomic save preservation; US ETF/DI complement and current/proposed/target views with gradual non-forced transition; ordered candidates, DI fallback, and surfaced unresolved holdings; compact candidate editing and wash-sale warnings; exactly 12 Tax & Batch and six advanced settings; 460-security/2,500-lot fixture; small-batch constraints; exact IRS ST/LT netting; single-account wash restrictions; full-lot accounting, subset re-solve, valid whole shares/cash, no-trade result, exports, saved-run reopening, and per-order approval/partial-fill reconciliation. Deterministic fake broker fixtures are for automated tests only. Actual broker data overrides illustrative examples.

## 8. References

- HTML reference: `docs/portfolio_tax_optimizer_reference.html` — visual/interaction example only.
- E*TRADE API: https://developer.etrade.com/getting-started/developer-guides
- E*TRADE terms: https://developer.etrade.com/support/terms-of-use
- IRS Publication 550: https://www.irs.gov/publications/p550
