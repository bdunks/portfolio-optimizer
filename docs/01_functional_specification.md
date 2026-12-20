# Portfolio Optimizer — Functional Specification

**Scope:** Local, single-user, single-account decision-support app for one managed E\*TRADE brokerage account.
**UI reference:** `docs/portfolio_tax_optimizer_reference.html` (visual/layout reference only; illustrative numbers never override this spec).

> **Approved target, not deployment status:** [Cash-first rebalancing and DI exit](optimizer_transition_proposal.md), Backlog `m-020`. Apply `d-0084`–`d-0089` to the earlier `d-0067`–`d-0071`, `d-0075`, `d-0077`–`d-0082` design. Recording an external fill is not an order instruction. Broker writes remain disabled.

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
- **Gross gains allowed** and **Maximum added tax** side by side. Enforce each per basket and across the active transition (§4.2). Blank removes that ceiling; zero is binding. Sum positive realized gains per lot without offsets. A $100 gain and $100 loss consume $100 of gain allowance even if the modeled tax change is $0. A zero tax ceiling does not block a permitted DI gain with nonpositive incremental cost.
- After confirming full exit and reviewing both ceilings, there is no separate gain switch (`d-0077`). A basket with $500 gross gains and $75 incremental tax passes unused $600/$100 ceilings, but still needs worthwhile additional progress and all other checks.
- **Retained-loss target** limits discounted carryforward credit, not harvesting or realized losses. Keep the fixed $3,000 ordinary deduction limit and 0.50 discount factor.
- **What counts as a harvest?** Group the minimum loss percentage and dollars per lot. Both enabled tests must pass; zero disables that test. These do not set a minimum size for a DI transition sale.
- Stock-exit intent, protected holdings, IVV comparison and warning thresholds. Replace the four user-tuned objective weights with the priorities in §2.3. Do not turn a saved ETF target into a liquidation instruction.
- This is a new application: no legacy ETF-target workflow, compatibility mode or conversion is needed (`d-0078`). Without explicit full-exit intent, defer DI recommendations.

**Review size (`d-0084`):** Overview and Recommendations share exactly two choices. **20 orders** (default) means at most 20 consolidated orders including both BUYs and SELLs. **Full portfolio** allows as many orders as the eligible book supports. Neither has a separate SELL-ticker or lot-count limit. No custom size or time setting. Full portfolio is not a full sync, permission to liquidate, or a requirement to spend the budget. Both choices use the same financial rules and explicit stock-exit intent. Show the chosen mode, actual order count and underlying lot count.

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
| **Recommendations** | Choose mode, plan or replan explicitly, compare results (§4.1), review ranked groups and record completed external trades (§4.2). Sleeve pills filter display only. Group selection triggers a backend re-solve. No manual lot selection for optimization or independent BUY toggles. Show auto-sized BUYs, confirmed totals, dependencies, details and CSV/JSON export. No order approval or placement. |
| **Tax Lots** | Server-driven account-wide search, filter, sort, security → lot grouping, and pagination showing broker lot ID, acquired date, remaining shares, total and per-share adjusted basis (flagged when approximate), quote-backed price and unrealized dollar/% P/L when available, or a visibly flagged same-generation position-value price/P&L estimate for quote-free E*TRADE syncs; ST/LT, cleanup, sleeve, and restriction flags. Lots are read-only for optimizer selection; the page may indicate which lots are included in the loaded recommendation run. |
| **Allocation Policy** | Flat editable sleeves, explicit cash, ranked ETF lists with wash warnings, transition goal, concentration warnings and Tax & transition settings (§2). One atomic Save Policy with inline validation errors. |
| **Wash Sales** | Managed-account acquisition/loss history, active and proposed security-specific restrictions, conflicting transactions, affected lots, and do-not-buy-through dates. |
| **Activity** | Audit syncs, saves, runs, selections and local recording with timestamps and errors. Reopen current-format saved runs read-only with frozen assumptions. Delete all activity permanently clears all events and saved runs/baskets regardless of filters or page. The confirmation states that transition progress, fill and reconciliation records, budgets, broker/wash history, current data, sync status and policy remain. |

### 4.1 Trade groups, batching, and review

Groups explain why the basket uses cash, harvests an ETF loss, exits a retired fund at a loss or retires individual stocks. Show the source of funds, any net transfer out of US equities, deferred sales, remaining drift and cash needed to restore bands. Explain required dependencies separately from economic priority.

**Review size is not search breadth.** Count a shared BUY once, not once per group. Solve and validate a self-contained funded basket. A broader opportunity is informational. Never take the first N legs of a larger result or treat a plan as a queue of future trades.

On a fresh run compare the best permitted basket with cash-only and loss-first alternatives. Include a funded no-gain alternative grouping eligible loss/flat stock lots by ticker, prioritizing marked dollars and keeping room for necessary purchases. Compare gains against the strongest validated no-gain result, not just the solver's own baseline (`d-0086`). Report extra DI dollars retired, gross gains, modeled tax change, loss offsets, alignment and orders/lots. Unavailable is not zero.

**Progress and cancellation (`d-0085`):** show the stage and allow cancellation for either mode and for group changes. Finish the search work without an elapsed-time limit or countdown. Explain completed and skipped comparisons, inconclusive results and failures. Cancellation must stop work without applying a result. Never change a selection or financial permission just to get a basket.

**Operation ownership (`d-0090`).** Permit one active optimization through validation and cleanup; do not queue requests. A start returns a tracking ID immediately. Closing a page or losing the connection does not cancel it; reconnect observes the same active or completed request without restarting it. Explicit Cancel stops native work and validation, and the prior confirmed basket stays intact. If publication already won the cancellation race, report completion instead. Restarted backend work is reported interrupted, not resumed. Repeated starts with the same identity cannot launch duplicate work. Keep confirmed group choices until a completed, current, independently validated replacement is committed. Saved reads and exports identify the confirmed basket revision; never silently export a later selection. Explicit Activity cleanup also cancels/fences pending work and clears its planning-operation records, not financial facts.

**Phase C activation hold.** The owner authorized implementation and isolated synthetic verification only (`t-0257`, `d-0090`). Normal fresh/selection API starts and UI actions remain explicitly unavailable until coordinated Phase D prototype-control retirement and activation are separately authorized. Keep saved current-format reads/exports. Do not translate or silently ignore old settings; this is not an additional user mode.

Each confirmed basket includes:

- **Sell leg:** ticker, exact broker lot ID(s) with per-lot share breakdown (multiple lots of one ticker consolidate into one ticker SELL leg with explicit multi-lot attribution), acquired date, exact full or partial remaining-lot shares (full exits preferred, not required), adjusted basis, estimated price/as-of, ST/LT term, and realized P/L.
- **Buy leg:** ticker, shares in 0.01 increments, estimated price/notional, policy sleeve, and exposure role.
- **Group:** priority and concise rationale (separate from execution dependency order), net tax impact, gain-budget usage, cash/drift/exposure effects, position and lot reduction, wash status, and execution dependencies.
- **Manual wash review:** On each affected group card and in basket review, identify the ticker, loss SELL lot(s) or BUY, proposed date, verified coverage and uncovered dates. Ask the user to check acquisitions for a loss SELL or executed loss sales for a BUY. Combine repeated notices without losing affected lots. Do not show these notices or rejected-candidate details as basket-header warnings. Preserve genuine run-wide warnings and meaningful no-trade explanations. Review is informational during planning; no new acknowledgment, selection or export gate is introduced.

For E*TRADE, value each published holding at exact last synced shares × the latest accepted last-trade quote. Do not use broker-reported position value to infer a price. The quote uses the actual E*TRADE timestamp and status, which may reflect delayed or prior-session trading; it is not an executable price. Neither age nor status blocks an otherwise usable quote. When a holding lacks a usable quote, show the affected symbols and Refresh Prices guidance rather than displaying an incomplete account total as complete.

New E*TRADE runs use the same held prices for valuation and held SELL/BUY estimates, and the latest cached eligible unheld candidate quotes from Sync Portfolio. Apply confirmed changes to quantities and cash separately (§4.2). Freeze all prices and provenance. Run Optimizer and review make no broker requests. Accepted price changes, new fills and corrections invalidate affected proposals without repricing saved runs.

Retain no-trade, infeasible, stale-data, and incomplete-tax-profile states honestly without fabricating figures. Never present an orphaned sell or replacement buy as executable.

### 4.2 Repeated planning and external fills

**One transition (`d-0088`).** Start with the saved ceilings and an opening reference. Show filled to date, proposed next and totals if filled separately: direct stock retired and remaining, names exited, orders/lots, gross gains used and available, ST/LT results, modeled tax change and headroom, cash, drift and IVV warnings. Measure progress from actual stock sales, not deposits, price moves, ETF purchases or plans. Only explicitly finishing and starting a new transition renews the allowances. Pause/resume, changing mode, replanning, restarts, sync and clearing Activity do not. Starting over does not erase YTD or wash facts.

**Record completed trades (`d-0089`).** In review, separately from optimizer group selection, check each SELL lot actually traded and each completed consolidated BUY. Checking stages the **recommended shares**, not the whole available lot. Show the proposed price as an editable default, not a verified fill. Enter the actual price once per order when shared. **Adjust** supports partial shares, different fill prices, date and fees. Show changed cash, gains, tax and remaining allowances before one explicit local confirmation of the checked rows. Unchecked or merely proposed trades, cancelled remainders and rejects are not fills. Show unresolved outcomes and allow correction without counting the trade twice.

Apply confirmed actuals immediately for planning, labeled manual until reconciled. Keep the last broker snapshot distinct. Record valid facts even if execution exceeded a limit or changed a loss into a gain; warn, update allowances and reconsider affected recommendations, including BUY funding. Never imply that an unverified balance has settled or that an unmatched purchase has a verified broker lot ID. Later voluntary syncs must match each fill once, surface discrepancies and never silently double-count or discard it. Do not infer execution from a changed balance alone.

**Plan Next Batch (`d-0087`).** Start a new plan from the latest local data and confirmed changes, even when nothing traded. Show last portfolio sync, price freshness and manual changes separately. Warn inline that other activity since sync may be missing. No acknowledgment, automatic read, age gate or mandatory sync/price refresh. An unchanged book may produce the same plan. Missing inputs, known conflicts and changes during computation still require the protections in §7. No automatic continuation.

## 5. Manual E\*TRADE order placement (deferred / disabled)

Order preview and submission are currently disabled and will only be enabled when permitted by E\*TRADE terms/account capabilities and explicit owner authorization. When enabled:

- Optimizing, selecting recommendation groups, or saving policy never submits an order.
- Each individual order requires a fresh broker preview and a separate, contemporaneous affirmative authorization identifying account, side, ticker, exact BUY quantity in 0.01-share increments or exact SELL quantity, order terms, and exact sell lot IDs—no blanket group approval, unattended retry, or silent continuation.
- Immediately before submission, recheck balances, quote freshness, broker-verified current lot quantities and lot IDs (`remainingQty` is only the optimizer planning ceiling, not broker-verified executable quantity or an order-reservation check), wash rules, and dependencies. Reconcile fills, partial fills, rejects, cancellations, and broker lot attribution, invalidating stale dependent recommendations.

## 6. Point-in-time workflow

Start from the latest usable local snapshot. Steps 1 and 2 are independent manual actions, not prerequisites to repeat before each plan.

1. **Sync Portfolio:** Read the managed account’s 30-day transaction history, then balances, positions, and exact per-position lots. As the final broker read, fetch quotes for the newly validated holdings and eligible unheld BUY candidates. Keep the last decoded row per transaction ID and skip rows dated after the local history end date; skipped rows do not block sync or enter the snapshot. Use investable cash (`Computed.cashAvailableForInvestment`) and settled cash (`Computed.settledCashForInvestment`); if the balance has no broker as-of, label the snapshot using the response receipt time. Validate everything required before publishing atomically.
   If an individual position-lot detail read returns a non-auth HTTP/transport failure or no detail/lots, omit that holding and its lots from this refresh, continue reading the other positions, and warn in Overview that E*TRADE did not return tax lots and totals/analysis exclude the listed ticker(s). The next successful sync retries every listed holding and clears the warning when none are omitted; account-wide, authentication, malformed-lot, exact-basis, and reconciliation failures still preserve the prior complete snapshot.
   Keep omissions a sync-time warning only, without additional persisted scope flags or optimizer restrictions (`d-0046`, `d-0082`).
2. **Refresh Prices** independently when only prices need updating: quote every distinct symbol in the published holdings without re-reading or updating shares, lots, cash, or transactions. Preserve eligible unheld quotes. If any required quote fails, keep the prior good data (also applies to Sync Portfolio). Overview distinguishes the quote timestamps from the full-sync as-of; refreshing prices does not verify the older non-price data.
3. **Create a run** only on explicit optimizer request. Validate saved policy, holding resolution, remaining lot quantities, wash history, cash, restrictions and required marks. The optimizer can use refreshed held prices without another portfolio sync. Missing or unusable quotes block and name affected symbols: Refresh Prices for held-only gaps, or Sync Portfolio if unheld candidate quotes are needed. Other sources keep their existing price inputs.
4. **Optimize** across eligible choices, comparing the alternatives in §2.3. Recommend a manageable self-contained batch under the effective limits, exact tax, drift, cash and wash constraints. Permit full or partial remaining-lot quantities (prefer full exits for otherwise comparable results) and BUYs in 0.01-share increments. Independently validate the actual basket.
5. **Review** ranked groups and export CSV/JSON without placing orders. Adjust recommendation group selection and re-solve replacement buys from frozen inputs without network access. Reopen saved results with their original review notices. On permitted re-solves, refresh notices for the resulting groups using frozen history and the proposed date. Include affected-group notices in CSV and JSON exports. Activity can permanently clear all events and saved runs/baskets after confirmation.
6. **Record and replan:** if trades occurred externally, record actual fills (§4.2). Plan Next Batch is available without recording trades or refreshing first. Sync Portfolio and Refresh Prices remain separate optional actions.
7. **Broker submission (deferred):** §5 still requires fresh checks and individual approval. Neither a planning warning nor a local recording substitutes for broker verification.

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
| Incomplete search | Distinguish a validated eligible best-found result with omissions from no validated result. Do not claim infeasibility from incomplete work. |
| Cancelled, failed or superseded work | Do not publish; preserve the last confirmed basket, read-only when stale. |
| Conflicting or unknown execution details | Explain the discrepancy and affected funds, lots and dependencies. Do not recommend an action relying on an unverified amount. A dated snapshot alone is not a conflict. |

Automated tests cover local financial semantics, exact policy validation, IRS netting, wash-sale logic, both optimizer modes, external fill accounting, shared allowances, subset re-solves, and UI workflows. **Real E\*TRADE OAuth, sync, market-data fetches, and future order flows must be tested by a human against a live account.**

## 8. External references

- E\*TRADE API & terms: https://developer.etrade.com/getting-started/developer-guides · https://developer.etrade.com/support/terms-of-use
- IRS Publication 550: https://www.irs.gov/publications/p550
