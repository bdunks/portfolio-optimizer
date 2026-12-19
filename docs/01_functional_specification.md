# Portfolio Optimizer — Functional Specification

**Scope:** Local, single-user, single-account decision-support app for one managed E\*TRADE brokerage account.
**UI reference:** `docs/portfolio_tax_optimizer_reference.html` (visual/layout reference only; illustrative numbers never override this spec).

> **Approved target:** [Cash-first rebalancing and DI exit](optimizer_transition_proposal.md), Backlog `m-020`, `d-0067`–`d-0071`, `d-0075`, `d-0077`–`d-0082`. No production deadline increase or broker writes are authorized.

## 1. Purpose and boundaries

On demand, recommend a ranked, manageable basket of exact tax-lot SELLs and BUYs in 0.01-share increments for **one managed account and one proposed trade date**.

1. Use available cash to maintain strategic allocations without forcing appreciated ETF sales.
2. Harvest economically useful losses. Preserve protection even when a gain has zero modeled incremental tax.
3. Retire US direct-indexing (DI) stocks tax-efficiently, monitoring concentration against IVV and respecting independent gain and tax ceilings.
4. Explain why each trade is permitted and how tax, cash, allocation, exposure, orders and lots change.

**No orders execute automatically.** There is no user-facing DEMO mode or policy auto-seeding. A valid run can return **no beneficial trades** or a documented infeasible result. Multi-account aggregation, multi-year projections, unattended trading, tax-return preparation, outside-account imports, public hosting, and multi-user administration are out of scope.

## 2. Configurable allocation and tax policy

Allocation Policy is a single complete configuration saved atomically with **Save Policy**. There are no drafts, revisions, activation workflow, holding overrides, or manual holding reassignment. Backend defaults remain unsaved on first use; a failed save preserves the prior saved policy. Saved optimizer runs freeze an immutable snapshot of the policy used.

### 2.1 Sleeves, US transition, and holding resolution

- **Sleeves:** Flat, editable, reorderable, and removable. Each defines a key, name, order, target percentage (0–100 exact decimal), drift band, and an ordered list of distinct replacement ETF tickers (with wash-sale warnings when restricted). All sleeve targets, including explicit cash, must sum to **exact 100%**.
- **ETF buy preference:** Within each sleeve, the saved candidate order chooses the BUY ticker after wash-sale exclusions; the optimizer chooses its quantity. Use at most one BUY ticker per sleeve per basket. Do not fall through to a lower-ranked candidate for tradability, score, cash, missing marks, or share-increment rounding.
- **Exit goal (`d-0075`):** Eventually hold zero individual equities. Every directly held stock is in scope, including underweights and verified off-index holdings. ETFs are outside this goal. Each recommendation may cover full or partial tax lots, or defer. There is no configurable residual stock target.
- **Stock exit:** Report direct-stock dollars retired at frozen prices, their fraction of opening direct-stock value, remaining dollars and names fully exited. No opening stocks means already exited. Cash inflows, fund swaps and ETF appreciation earn no exit credit. Show approved ETF share and completion holdings separately as composition, not progress.
- **Full-exit policy (`d-0080`, `d-0081`):** Off until explicitly saved. Favor trimming overweights alongside tax cost. A transition BUY such as VTI or ITOT follows the normal sleeve and rank rules; there is no compulsory purchase.
- **Direct-stock concentration (`d-0081`):** Compare the remaining individual stocks to IVV, not the US sleeve to a total-market fund. All direct stocks count, even unmatched names. Keep share classes separate. Exclude cash and every ETF, including VB, VXF and any new purchases. Show signed ticker and sector gaps before/after, the direct-stock denominator, unknown-sector dollars and the benchmark holdings date. A completed exit has no remaining weights.
- **Warn, don't block:** Warn if an absolute gap widens beyond 1 percentage point per ticker or 2 per sector. An existing breach that improves or stays level needs no warning. For example, +1.5 to +1.3 is an improvement; +0.8 to +1.1 triggers a warning. No active-share constraint, size requirement or additional settings.
- **Holding resolution:**
  1. Match classified holdings against configured sleeve ETF replacement lists first (each ticker belongs to at most one sleeve).
  2. Otherwise, map classified individual US equities and reserved completion ETFs (`VB`, `VXF`) to the US container. Keep stock and completion roles distinct. Reject `VB` and `VXF` as replacement-list entries.
  3. Cash resolves explicitly to the cash sleeve when configured.
  4. An unclassified broker holding always stays unassigned (never matched by a candidate list or completion-ETF label). Its market value is included in account totals but excluded from cash and ETF/direct-index exposure. Surface unresolved noncash holdings as blocking errors.

### 2.2 Tax, transition and review settings

**Save in Allocation Policy** (`d-0071`):

- ST/LT tax rates (exact fractions), loss carryforwards and YTD realized ST/LT P/L. Missing rates mean unavailable tax estimates, not zero tax.
- **Gross gains allowed per basket** and **Maximum added tax** side by side. Blank removes that ceiling; zero is binding. Sum positive realized gains per lot without offsets. A $100 gain and $100 loss consume $100 of gain allowance even if the modeled tax change is $0. A zero tax ceiling does not block a permitted DI gain with nonpositive incremental cost.
- After confirming full exit and reviewing both ceilings, there is no separate gain switch (`d-0077`). A basket with $500 gross gains and $75 incremental tax passes $600/$100 ceilings, but still needs worthwhile additional progress and all other checks.
- **Retained-loss target** limits discounted carryforward credit, not harvesting or realized losses. Keep the fixed $3,000 ordinary deduction limit and 0.50 discount factor.
- **What counts as a harvest?** Group the minimum loss percentage and dollars per lot. Both enabled tests must pass; zero disables that test. These do not set a minimum size for a DI transition sale.
- Stock-exit intent, protected holdings, IVV comparison and warning thresholds. Replace the four user-tuned objective weights with the priorities in §2.3. Do not turn a saved ETF target into a liquidation instruction.
- This is a new application: no legacy ETF-target workflow, compatibility mode or conversion is needed (`d-0078`). Without explicit full-exit intent, defer DI recommendations.

**Choose on Recommendations:** maximum consolidated orders to review (BUYs **and** SELLs), with an optional tighter lot limit. Retire the separate sell-ticker control. Keep existing binding ticker, lot and order limits visible and effective until an explicit migration; per-run overrides may only tighten them. Preserve saved assumptions and do not hide still-operative settings.

### 2.3 Ordinary sale permissions and choice of basket

A drift band directs allocation of money, **not permission to sell**. Apply these rules to each actual lot, including required wash clearances, on fresh solves and re-solves (`d-0067`–`d-0069`).

| Holding | Ordinary action |
| --- | --- |
| Strategic ETF, gain or flat | Hold even outside its band, at zero target, or when another ETF is preferred. Never offset a prohibited lot against a loss in the same order. |
| Strategic ETF, loss | Require material loss on the actual sale, verified marginal modeled tax value and §3 wash/replacement rules. A zero-target sleeve may exit at a qualifying loss without buying back. |
| Completion fund (including VB/VXF) | Hold at any gain or loss. Include its real exposure. A future exceptional reallocation would need separate authority; no ordinary override. |
| Individual DI stock | Require explicit full exit. Prefer losses and flat lots. Permit gains for worthwhile additional stock retirement within both ceilings. IVV guides selection, not eligibility. |

If a required clearance violates a protection, skip the entire harvest. Compare modeled tax with and without a harvest, keeping other sales fixed. A loss that offsets a DI gain can be valuable even at zero final tax change. Skip an ETF sale that has no demonstrated tax benefit. A tax comparison alone is not a feasible alternative basket.

For a fresh run:

1. Compare no trade and deployment of spendable cash alone. Count dividends and deposits already in balances once; never forecast receipts.
2. Compare a loss-first basket (no gains) and a joint gain-enabled basket. Fund required ETF replacements first. **Pool DI proceeds** with other available cash; do not earmark them for the US sleeve. Respect cash policy and ordered settled funding.
3. Repair breached sleeves with available funds before fine-tuning underweights. Within all protections prefer meaningful additional direct-stock retirement. For comparable progress favor lower tax, lower gross gains, better alignment and fewer orders/lots. Unused budget is not a reason to sell.
   Gains must retire at least $1,000 more individual equity than loss-first, or retire the final positive balance (`d-0079`, `d-0080`). $999 extra is insufficient unless it completes the exit. Neither exception overrides the tax or gain limits. If loss-first cannot be compared, do not recommend a gain.
4. **Default to the best permitted basket found**, including gains when justified. Show the difference from loss-first. If required comparisons were cut short, say so. A group re-solve must honor the chosen groups, not restart an unrestricted search.

## 3. Wash-sale and cost-basis semantics

- **Single-account scope (DRIP disabled):** All holdings, lots, cash, and wash-sale checks are scoped strictly to the single managed E\*TRADE account. Assume DRIP is disabled and no substantially identical trading occurs in outside/spouse accounts.
- **E*TRADE planning price:** Use the accepted last-trade quote when computing held value, proceeds and unrealized gains/losses for new recommendations. A price-only refresh does not change authoritative basis, holding dates, wash history, or synced shares.
- **Authoritative broker basis:** Honor E\*TRADE (GainsKeeper) adjusted cost basis, remaining-share total cost, and tacked acquisition dates as authoritative. Full lot sales realize exact total basis; partial sales allocate basis pro rata by exact ratio. Exact ratios govern eligibility, wash classification, tax netting, and validation; nonterminating displayed values are flagged as approximate and never decide feasibility.
- **30-calendar-day lookback:** Before proposing a loss sale of security $X$, inspect acquisitions (BUYs) of $X$ in the prior 30 calendar days (`trade_date - 30 days`) and in the proposed basket. Block loss sales of $X$ unless 100% of shares of $X$ acquired in the prior 30 days are also sold in full in the same trade group.
- **30-calendar-day forward restriction:** After an executed or proposed loss sale of $X$, enforce and display a do-not-buy restriction for $X$ from `loss_sale_date` through `loss_sale_date + 30 calendar days` (eligible on day `+31`), showing the trigger trade and next eligible date.
- **Replacement ETF assumption:** Distinct approved replacement tickers are treated as not substantially identical solely under the user's configured policy assumption—not as a tax safe harbor. No general similarity classifier is required.
- **ETF harvest replacement:** For a nonzero target, require a positive, funded purchase of the highest-ranked wash-eligible saved alternative, excluding the harvested fund. Restore the sold notional within BUY rounding; a token BUY is insufficient. No orphaned swap. A qualifying loss-only exit from a zero-target sleeve needs no buyback. Use the next rank only for an actual proposed or executed loss restriction; resume the preferred ticker when eligible without selling the retained fund just because rank changed.
- **Incomplete wash history during planning:** When a successfully published snapshot covers only part or none of the required dates, check all available evidence. A date gap alone does not exclude an otherwise eligible loss SELL or BUY. Recommend normally and flag each affected recommended trade group for manual verification. A review flag is neither wash clearance nor a reason to skip a preferred ETF. Known conflicts and independent blockers still take precedence.

## 4. Application screens

Wide desktop is primary, with usable tablet layouts, keyboard navigation, and clear empty/error states. All displayed values come from the backend API.

| Screen | Required behavior |
| --- | --- |
| **Overview** | Show portfolio as-of and held quote freshness separately; Sync Portfolio and Refresh Prices are separate actions. Include tax benefit, ST/LT results, counts, direct-stock progress, ETF composition, current/proposed/target allocations, Run Optimizer with visible shared defaults and Review Trades. Show exposure coverage and source dates with manual refresh only. |
| **Recommendations** | Set review limits (§2.2), explicitly run, compare results (§4.1), and review ranked open group cards. Sleeve pills filter display only. Group selection (including select-all/clear) triggers a backend re-solve. No manual lot selection or independent BUY toggles. Show auto-sized BUYs, confirmed totals, dependencies, details and CSV/JSON export. No order approval or placement. |
| **Tax Lots** | Server-driven account-wide search, filter, sort, security → lot grouping, and pagination showing broker lot ID, acquired date, remaining shares, total and per-share adjusted basis (flagged when approximate), quote-backed price and unrealized dollar/% P/L when available, or a visibly flagged same-generation position-value price/P&L estimate for quote-free E*TRADE syncs; ST/LT, cleanup, sleeve, and restriction flags. Lots are read-only for optimizer selection; the page may indicate which lots are included in the loaded recommendation run. |
| **Allocation Policy** | Flat editable sleeves, explicit cash, ranked ETF lists with wash warnings, transition goal, concentration warnings and Tax & transition settings (§2). One atomic Save Policy with inline validation errors. |
| **Wash Sales** | Managed-account acquisition/loss history, active and proposed security-specific restrictions, conflicting transactions, affected lots, and do-not-buy-through dates. |
| **Activity** | Audit log of syncs, policy saves, optimizer runs, and basket selections with timestamps and errors; reopen saved runs read-only with their frozen assumptions. Delete all activity permanently clears every Activity event and saved optimizer run/basket regardless of filters or page. An accessible confirmation explains the scope; broker transactions/wash history, synced account/portfolio/current pricing, sync status, and policy remain. |

### 4.1 Trade groups, batching, and review

Groups explain why the basket uses cash, harvests an ETF loss, exits a retired fund at a loss or retires individual stocks. Show the source of funds, any net transfer out of US equities, deferred sales, remaining drift and cash needed to restore bands. Explain required dependencies separately from economic priority.

**Review size is not search breadth.** Count consolidated SELL and BUY orders once each and show the underlying lot count. A broader opportunity is informational, not a list to execute in order. Solve and validate a self-contained batch at the requested limit. Never take the first N legs of a larger solution. After real portfolio changes, refresh and replan.

Show the best permitted basket found alongside cash-only and loss-first results where available. Report extra DI dollars retired, gross gains, modeled tax change, use of offsets, alignment change and orders/lots. A missing comparison is unavailable, not a zero. Explain whether search stopped because planned work finished, alternatives were skipped or time ran out. Offer longer search only if approved after measurement; it must show progress, allow cancellation and never alter permissions.

Each confirmed basket includes:

- **Sell leg:** ticker, exact broker lot ID(s) with per-lot share breakdown (multiple lots of one ticker consolidate into one ticker SELL leg with explicit multi-lot attribution), acquired date, exact full or partial remaining-lot shares (full exits preferred, not required), adjusted basis, estimated price/as-of, ST/LT term, and realized P/L.
- **Buy leg:** ticker, shares in 0.01 increments, estimated price/notional, policy sleeve, and exposure role.
- **Group:** priority and concise rationale (separate from execution dependency order), net tax impact, gain-budget usage, cash/drift/exposure effects, position and lot reduction, wash status, and execution dependencies.
- **Manual wash review:** On each affected group card and in basket review, identify the ticker, loss SELL lot(s) or BUY, proposed date, verified coverage and uncovered dates. Ask the user to check acquisitions for a loss SELL or executed loss sales for a BUY. Combine repeated notices without losing affected lots. Do not show these notices or rejected-candidate details as basket-header warnings. Preserve genuine run-wide warnings and meaningful no-trade explanations. Review is informational during planning; no new acknowledgment, selection or export gate is introduced.


For E*TRADE, value each published holding at exact last synced shares × the latest accepted last-trade quote. Do not use broker-reported position value to infer a price. The quote uses the actual E*TRADE timestamp and status, which may reflect delayed or prior-session trading; it is not an executable price. Neither age nor status blocks an otherwise usable quote. When a holding lacks a usable quote, show the affected symbols and Refresh Prices guidance rather than displaying an incomplete account total as complete.

New E*TRADE runs use the same held prices for valuation and held SELL/BUY estimates, and the latest cached eligible unheld candidate quotes from Sync Portfolio. Freeze all prices and their provenance for each run. Run Optimizer and review make no broker requests; a successful price refresh makes a previously current basket stale without repricing it. Saved runs retain their original prices.

Retain no-trade, infeasible, stale-data, and incomplete-tax-profile states honestly without fabricating figures. Never present an orphaned sell or replacement buy as executable.

## 5. Manual E\*TRADE order placement (deferred / disabled)

Order preview and submission are currently disabled and will only be enabled when permitted by E\*TRADE terms/account capabilities and explicit owner authorization. When enabled:

- Optimizing, selecting recommendation groups, or saving policy never submits an order.
- Each individual order requires a fresh broker preview and a separate, contemporaneous affirmative authorization identifying account, side, ticker, exact BUY quantity in 0.01-share increments or exact SELL quantity, order terms, and exact sell lot IDs—no blanket group approval, unattended retry, or silent continuation.
- Immediately before submission, recheck balances, quote freshness, broker-verified current lot quantities and lot IDs (`remainingQty` is only the optimizer planning ceiling, not broker-verified executable quantity or an order-reservation check), wash rules, and dependencies. Reconcile fills, partial fills, rejects, cancellations, and broker lot attribution, invalidating stale dependent recommendations.

## 6. Point-in-time workflow

1. **Sync Portfolio:** Read the managed account’s 30-day transaction history, then balances, positions, and exact per-position lots. As the final broker read, fetch quotes for the newly validated holdings and eligible unheld BUY candidates. Keep the last decoded row per transaction ID and skip rows dated after the local history end date; skipped rows do not block sync or enter the snapshot. Use investable cash (`Computed.cashAvailableForInvestment`) and settled cash (`Computed.settledCashForInvestment`); if the balance has no broker as-of, label the snapshot using the response receipt time. Validate everything required before publishing atomically.
   If an individual position-lot detail read returns a non-auth HTTP/transport failure or no detail/lots, omit that holding and its lots from this refresh, continue reading the other positions, and warn in Overview that E*TRADE did not return tax lots and totals/analysis exclude the listed ticker(s). The next successful sync retries every listed holding and clears the warning when none are omitted; account-wide, authentication, malformed-lot, exact-basis, and reconciliation failures still preserve the prior complete snapshot.
   Keep omissions a sync-time warning only, without additional persisted scope flags or optimizer restrictions (`d-0046`, `d-0082`).
2. **Refresh Prices** independently when only prices need updating: quote every distinct symbol in the published holdings without re-reading or updating shares, lots, cash, or transactions. Preserve eligible unheld quotes. If any required quote fails, keep the prior good data (also applies to Sync Portfolio). Overview distinguishes the quote timestamps from the full-sync as-of; refreshing prices does not verify the older non-price data.
3. **Create a run** only on explicit optimizer request. Validate saved policy, holding resolution, remaining lot quantities, wash history, cash, restrictions and required marks. The optimizer can use refreshed held prices without another portfolio sync. Missing or unusable quotes block and name affected symbols: Refresh Prices for held-only gaps, or Sync Portfolio if unheld candidate quotes are needed. Other sources keep their existing price inputs.
4. **Optimize** across eligible choices, comparing the alternatives in §2.3. Recommend a manageable self-contained batch under the effective limits, exact tax, drift, cash and wash constraints. Permit full or partial remaining-lot quantities (prefer full exits for otherwise comparable results) and BUYs in 0.01-share increments. Independently validate the actual basket.
5. **Review** ranked groups and export CSV/JSON without placing orders. Adjust recommendation group selection and re-solve replacement buys from frozen inputs without network access. Reopen saved results with their original review notices. On permitted re-solves, refresh notices for the resulting groups using frozen history and the proposed date. Include affected-group notices in CSV and JSON exports. Activity can permanently clear all events and saved runs/baskets after confirmation.
6. **Execute (when enabled)** individually approved orders one at a time, reconcile fills, re-sync, and run the next batch.

## 7. Failure behavior and verification

| Condition | Required behavior |
| --- | --- |
| Invalid policy or unresolved noncash holding | Reject Save Policy with inline field errors and preserve prior saved policy. Block affected recommendations. |
| Unclassified broker holding | Retain complete position/lot/value data in account totals (excluded from cash and ETF/DI exposure); block new runs and re-solves while current; keep saved runs readable. |
| Account-wide/incomplete or malformed E*TRADE sync, including auth/session failure, malformed returned lots, or lot reconciliation mismatch | Do not publish; preserve the previous complete generation. |
| Individual E*TRADE lot detail unavailable (non-auth HTTP/transport failure or absent/empty detail) | Omit that holding and its lots for this sync only; warn in Overview that totals and analysis exclude the listed holdings. Retry on the next full sync. No acknowledgment or optimizer restriction applies. |
| Missing/unusable same-generation planning mark | Publish the complete sync generation, but block recommendations and report affected tickers. Positive nonterminating exact ratios are usable. |
| Missing lot basis, acquired date, or remaining quantity | Block actionable sale for that lot and report the data-quality reason. |
| Blocking wash conflict | Exclude the affected action and identify the triggering conflict or restriction. Preserve the same-group full-disposal exception in §3. |
| Verified history does not span the proposed trade’s wash window, with no other blocker | Keep the action eligible for planning and require a manual-verification notice on each affected recommended group, not a basket-level failure. |
| Deselecting recommendation groups | Re-solve consolidated replacement BUY legs; reject incomplete or infeasible selections. |
| Insufficient settled cash, shares, or hard constraint breach | Repair/re-optimize or refuse; never output infeasible orders. |
| Missing, partial or stale IVV data | Give a short warning. Use available dated weights and known sectors without rescaling. When unavailable, use tax economics alone. No mandatory file, fund refresh or additional broker sync. |
| Drift cannot be repaired with permitted funds | Show the remaining gap and cash need; never relax protection to fund the repair. |
| No improvement in the completed comparisons | Return **No beneficial trades identified** with scope and reasons. Do not claim global optimality. |
| Search cut short | Distinguish a validated best-found basket from no validated result. Report skipped work and distinguish timeout from infeasibility. |

Automated tests cover local financial semantics, exact policy validation, IRS netting, wash-sale logic, optimizer small-batch constraints, subset re-solves, and UI workflows. **Real E\*TRADE OAuth, sync, market-data fetches, and future order flows must be tested by a human against a live account.**

## 8. External references

- E\*TRADE API & terms: https://developer.etrade.com/getting-started/developer-guides · https://developer.etrade.com/support/terms-of-use
- IRS Publication 550: https://www.irs.gov/publications/p550
