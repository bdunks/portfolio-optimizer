# Portfolio Optimizer — Functional Specification

**Scope:** Local, single-user, single-account decision-support app for one managed E\*TRADE brokerage account.
**Visual design:** [App-wide conventions and layouts](design/README.md).
**UI reference:** `docs/portfolio_tax_optimizer_reference.html` (visual/layout reference only; illustrative numbers never override this spec).

**Recommendations:** Start with [how the optimizer chooses trades](optimizer/README.md). The [optimizer financial rules](optimizer/functional_specification.md) are part of this specification. Planning never sends orders. See §5 for the separately authorized manual execution workflow.

## 1. Purpose and boundaries

On demand, recommend a ranked, manageable basket of tax-lot SELLs and BUYs in 0.001-share increments for **one managed account and one proposed trade date**.

1. Use available cash to maintain strategic allocations without forcing appreciated ETF sales.
2. Harvest economically useful losses. Preserve protection even when a gain has zero modeled incremental tax.
3. Retire US direct-indexing (DI) stocks tax-efficiently, monitoring concentration against IVV and respecting independent gain and tax ceilings.
4. Explain why each trade is permitted and how tax, cash, allocation, exposure, orders and lots change.

**No orders execute automatically.** There is no user-facing DEMO mode or policy auto-seeding. A valid run can return **no beneficial trades** or a documented infeasible result. Multi-account aggregation, multi-year projections, unattended trading, tax-return preparation, outside-account imports, public hosting, and multi-user administration are out of scope.

## 2. Configurable allocation and tax policy

Allocation Policy is a single complete configuration saved atomically with **Save Policy**. There are no drafts, revisions, activation workflow, holding overrides, or manual holding reassignment. Backend defaults remain unsaved on first use; a failed save preserves the prior saved policy. Saved optimizer runs freeze an immutable snapshot of the policy used.

### 2.1 Sleeves, US transition, and holding resolution

- **Sleeves:** Flat, editable, reorderable, and removable. Each defines a key, name, order, target percentage (0–100 exact decimal), drift band, and an ordered list of distinct replacement ETF tickers (with wash-sale warnings when restricted). All sleeve targets, including explicit cash, must sum to **exact 100%**.
- **ETF preference:** Save an ordered list for each sleeve. The [funding rules](optimizer/functional_specification.md#where-does-cash-go) determine which candidate can be purchased.
- **Stock exit:** Hold individual stocks by default. An explicit **full exit** targets zero individual stocks over time. An ETF allocation target is never consent to sell. See [stock progress and IVV warnings](optimizer/functional_specification.md#how-is-progress-measured).
- **Holding resolution:**
  1. Match classified holdings against configured sleeve ETF replacement lists first (each ticker belongs to at most one sleeve).
  2. Otherwise, map classified individual US equities and reserved completion ETFs (`VB`, `VXF`) to the US container. Keep stock and completion roles distinct. Reject `VB` and `VXF` as replacement-list entries.
  3. Cash resolves explicitly to the cash sleeve when configured.
  4. An unclassified broker holding always stays unassigned (never matched by a candidate list or completion-ETF label). Its market value is included in account totals but excluded from cash and ETF/direct-index exposure. Surface unresolved noncash holdings as blocking errors.

### 2.2 Tax, transition and review settings

**Save in Allocation Policy**:

- ST/LT tax rates (exact fractions), loss carryforwards and YTD realized ST/LT P/L. Missing rates mean unavailable tax estimates, not zero tax.
- **Gross gains allowed** and **Maximum added tax** side by side. Enforce each per basket and across the active transition (§4.2). Blank removes that ceiling; zero is binding. Sum positive estimated gains per lot without offsets. A $100 gain and $100 loss consume $100 of gain allowance even if the modeled tax change is $0. A zero tax ceiling does not block a permitted DI gain with nonpositive incremental cost.
- **Retained-loss target** limits discounted carryforward credit, not harvesting or realized losses. Keep the fixed $3,000 ordinary deduction limit and 0.50 discount factor.
- **What counts as a harvest?** Group the minimum loss percentage and dollars per lot. Both enabled tests must pass; zero disables that test. These do not set a minimum size for a DI transition sale.
- Show the full-exit setting, protected holdings, IVV benchmark and warning thresholds alongside the two ceilings. No separate gain switch or user-tuned scoring weights.

**Review size:** Overview and Recommendations share exactly two choices. **20 orders** (default) means at most 20 consolidated orders including both BUYs and SELLs. **Full portfolio** allows as many orders as the eligible book supports. Neither has a separate SELL-ticker or lot-count limit. No custom size or time setting. Full portfolio is not a full sync, permission to liquidate, or a requirement to spend the budget. Both choices use the same financial rules and explicit stock-exit intent. Show the chosen mode, actual order count and underlying lot count.

### 2.3 Ordinary sale permissions and choice of basket

A drift band directs money, **not permission to sell**. Use cash to repair breaches, harvest only economically useful fund losses and require explicit consent for individual-stock exits.

The [optimizer financial specification](optimizer/functional_specification.md) defines lot protections, replacement funding, the additional stock retirement required for gains and how competing baskets are compared. These rules apply to fresh plans and group recalculations.

## 3. Wash-sale and cost-basis semantics

- **Single-account scope (DRIP disabled):** All holdings, lots, cash, and wash-sale checks are scoped strictly to the single managed E\*TRADE account. Assume DRIP is disabled and no substantially identical trading occurs in outside/spouse accounts.
- **E*TRADE planning price:** Use the accepted last-trade quote when computing held value, proceeds and unrealized gains/losses for new recommendations. A price-only refresh does not change authoritative basis, holding dates, wash history, or synced shares.
- **Authoritative broker basis:** Honor E\*TRADE (GainsKeeper) adjusted cost basis, remaining-share total cost, and tacked acquisition dates as authoritative. Full lot sales realize exact total basis; partial sales allocate basis pro rata by exact ratio. Exact ratios govern eligibility, wash classification, tax netting, and validation; nonterminating displayed values are flagged as approximate and never decide feasibility.
- **30-calendar-day lookback:** Before proposing a loss sale of security $X$, inspect acquisitions (BUYs) of $X$ in the prior 30 calendar days (`trade_date - 30 days`) and in the proposed basket. Block loss sales of $X$ unless 100% of shares of $X$ acquired in the prior 30 days are also sold in full in the same trade group.
- **30-calendar-day forward restriction:** After an executed or proposed loss sale of $X$, enforce and display a do-not-buy restriction for $X$ from `loss_sale_date` through `loss_sale_date + 30 calendar days` (eligible on day `+31`), showing the trigger trade and next eligible date.
- **Replacement ETF assumption:** Distinct approved replacement tickers are treated as not substantially identical solely under the user's configured policy assumption—not as a tax safe harbor. No general similarity classifier is required.
- **ETF harvest replacement:** Apply the [replacement and rank rules](optimizer/functional_specification.md#where-does-cash-go) after actual wash exclusions.
- **Incomplete wash history during planning:** When a successfully published snapshot covers only part or none of the required dates, check all available evidence. A date gap alone does not exclude an otherwise eligible loss SELL or BUY. Recommend normally and flag each affected recommended trade group for manual verification. A review flag is neither wash clearance nor a reason to skip a preferred ETF. Known conflicts and independent blockers still take precedence.

## 4. Application screens

Wide desktop is primary, with usable tablet layouts, keyboard navigation, and clear empty/error states. All displayed values come from the backend API.

| Screen | Required behavior |
| --- | --- |
| **Overview** | Show portfolio as-of and held quote freshness separately; Use one split button for Sync All, Prices, Transactions and Holdings. Show current allocation weights against targets, direct-stock progress, ETF composition, and exposure coverage with source dates and manual refresh only. Offer Run Optimizer with shared defaults and a compact confirmed-plan summary, separate from current holdings. **Review plan** and eligible **Adjust plan** link to the same Recommendations review and editor; Overview does not repeat the order list. |
| **Recommendations** | Choose mode, plan or replan explicitly, and compare results (§4.1). Show confirmed scope, outcome and material warnings before the inline consolidated orders and exact lot details. Explain auto-sized BUYs and funding dependencies. Search and sleeve filters only change display. **Adjust plan** stages local sale-group choices; only **Apply & recalculate** submits them for a backend re-solve. Keep reminders and provisional estimate confirmation separate (§4.2). No manual lot selection for optimization or independent BUY toggles. Only eligible rows in Proposed orders can start §5 review, including on reopened plans. |
| **Tax Lots** | Server-driven account-wide search, filter, sort, security → lot grouping, and pagination showing broker lot ID, acquired date, remaining shares, total and per-share adjusted basis (flagged when approximate), quote-backed price and unrealized dollar/% P/L when available, or a visibly flagged same-generation position-value price/P&L estimate for quote-free E*TRADE syncs; ST/LT, cleanup, sleeve, and restriction flags. Lots are read-only for optimizer selection; the page may indicate which lots are included in the loaded recommendation run. |
| **Allocation Policy** | Flat editable sleeves, explicit cash, ranked ETF lists with wash warnings, transition goal, concentration warnings and Tax & transition settings (§2). One atomic Save Policy with inline validation errors. |
| **Wash Sales** | Managed-account acquisition/loss history, active and proposed security-specific restrictions, conflicting transactions, affected lots, and do-not-buy-through dates. |
| **Activity** | Audit syncs, saves, runs, selections and transition actions with timestamps and errors. Reopen current-format saved runs in Recommendations with frozen assumptions; order preview is available only if still eligible (§5). Delete all activity permanently clears all events and saved runs/baskets regardless of filters or page. The confirmation states that transition progress and budgets, order receipts and reservations, broker/wash history, current data, sync status and policy remain. |
| **Debug Tools** | Inspect E*TRADE orders, lots, funding and transaction evidence on demand without refreshing the portfolio or placing trades. Show sanitized broker requests and responses for the latest check. Save exchanges for later only when the user starts a recording. |

**Current allocation.** Compare each sleeve in saved policy order: value, weight, target, signed current-minus-target gap (percentage points), inclusive policy range and whether it is above, within or below that range. Count actual breaches and summarize the largest dollar distances to the nearest breached boundary, not the gaps to target. The assessment uses exact values before display rounding; a nonzero sub-cent departure is still a breach. Keep priced unassigned holdings in the portfolio denominator but outside assigned sleeves, and identify omitted holdings separately (§6). When policy or prices are unavailable, or the total is not positive, do not report an in-range finding. A departure is neither a trade or deposit instruction nor a new planning restriction.

Show portfolio value, investable cash, settled buying power and the number and value of individual stocks where known. Cash and settled buying power are separate, not additive. Do not count completion funds as individual stocks or treat unresolved stock evidence as an empty book.

### 4.1 Trade groups, batching, and review

Groups explain why the basket uses cash, harvests an ETF loss, exits a retired fund at a loss or retires individual stocks. Show the source of funds, any net transfer out of US equities, deferred sales, remaining drift and cash needed to restore bands. Explain required dependencies separately from economic priority.

**Review size is not search breadth.** Count a shared BUY once, not once per group. Solve and validate a self-contained funded basket. A broader opportunity is informational. Never take the first N legs of a larger result or treat a plan as a queue of future trades.

Show the recommended basket alongside cash-only and loss-first alternatives. Report extra DI dollars retired, gross gains, modeled tax change, loss offsets, alignment and order and lot counts. Unavailable is not zero.

**Progress and cancellation:** show the stage and allow cancellation for either mode and for group changes. Finish the search work without an elapsed-time limit or countdown. Explain completed and skipped comparisons, inconclusive results and failures. Cancellation must stop work without applying a result. Never change a selection or financial permission just to get a basket.

**Operation ownership.** Permit one active optimization through validation and cleanup; do not queue requests. A start returns a tracking ID immediately. Closing a page or losing the connection does not cancel it; reconnect observes the same active or completed request without restarting it. Explicit Cancel stops native work and validation, and the prior confirmed basket stays intact. If publication already won the cancellation race, report completion instead. Restarted backend work is reported interrupted, not resumed. Repeated starts with the same identity cannot launch duplicate work. Keep confirmed group choices until an independently validated result is committed. Saved reads identify the confirmed basket revision. Explicit Activity cleanup also cancels/fences pending work and clears its planning-operation records, not financial facts.

**Local planning.** Overview and Recommendations enable new plans and current-plan recalculation when the backend is available and inputs are ready. Reopen a confirmed, supported saved plan from Recent plans or Activity and use the same **Adjust plan** editor. Choices stay in memory until **Apply & recalculate**. A successful apply from a saved plan creates a separate plan from its frozen inputs; it does not change the source plan. Clear every sale group to request a cash-only recalculation, which proposes BUYs only when supported by the frozen inputs. Newer runs and changes to current policy or transition revision do not by themselves block this local solve. Explicit broker preview and budget confirmation are separate actions with their normal eligibility checks (§§4.2, 5).

**Recent plans.** Browse a short list on demand without changing the displayed review. Show each saved run once, with its original saved time in ET when known, separately from selection activity and proposed trade date. Scope, order and sell-lot counts, and outcome come from the verified saved revision, not today's portfolio. Open explicitly to inspect or adjust the frozen revision. Include the original of a recent adjusted plan so both versions can be selected for comparison, even if the original is older than the recent list. If the result changed or was removed, explain how to refresh or find it in Activity. Activity remains the full audit and the only history-reset surface.

**Compare saved plans.** Compare two distinct saved runs without changing the review underneath. Identify each confirmed revision by saved time, scope and revision. Show its supported outcomes even when both scopes are the same, policies differ or a selection was adjusted. A missing, superseded or unverifiable revision contributes no figures; explain the issue and keep the other verified result visible.

- Lead with proposed individual-stock reduction, modeled tax change, realized gains/losses and trading effort. Include remaining stock, exits, consolidated orders and lots, funding and cash, relevant allowances, sleeve weights versus each plan’s own targets and bands, and material limitations. Identify changed assumptions by name and value when known, not by revision ID alone.
- Label the reference and direction (B minus A). Compare compatible measures from the two proposals, not the isolated effect of changing a policy. When starting portfolios differ or evidence is insufficient, retain supported per-plan figures and explain withheld differences. Unknown is not zero.
- Reserve scope-only interpretations for distinct fresh results across both scopes with matching verified frozen inputs and no contradictory evidence. Never infer a winner, subset, sequence or executable orders from the differences. Comparison does not change plans, trading permissions or provisional estimates.

**Adjusting the current plan.** Overview links to the same adjust control on Recommendations. Editing only stages a draft and does not change the confirmed plan. Cancel discards the draft; unchanged choices do not submit. Applying submits the complete sale-group choice once against its confirmed revision. Clearing all sales can still allow cash-funded purchases. Discard the draft if the confirmed run or revision changes or editing becomes unavailable.

Each confirmed basket includes:

- **Sell leg:** ticker, exact broker lot ID(s) with per-lot share breakdown (multiple lots of one ticker consolidate into one ticker SELL leg with explicit multi-lot attribution), acquired date, exact full or partial remaining-lot shares in 0.001-share increments (full exits preferred, not required), adjusted basis, estimated price/as-of, ST/LT term, and realized P/L.
- **Buy leg:** ticker, shares in 0.001 increments, estimated price/notional, policy sleeve, and exposure role.
- **Group:** priority and concise rationale (separate from execution dependency order), net tax impact, gain-budget usage, cash/drift/exposure effects, position and lot reduction, wash status, and execution dependencies.
- **Manual wash review:** On each affected group card and in basket review, identify the ticker, loss SELL lot(s) or BUY, proposed date, verified coverage and uncovered dates. Ask the user to check acquisitions for a loss SELL or executed loss sales for a BUY. Combine repeated notices without losing affected lots. Do not show these notices or rejected-candidate details as basket-header warnings. Preserve genuine run-wide warnings and meaningful no-trade explanations. Review is informational during planning; no new acknowledgment or selection gate is introduced.

For E*TRADE, value each published holding at exact last synced shares × the latest accepted last-trade quote. Do not use broker-reported position value to infer a price. The quote uses the actual E*TRADE timestamp and status, which may reflect delayed or prior-session trading; it is not an executable price. Neither age nor status blocks an otherwise usable quote. When a holding lacks a usable quote, show the affected symbols and Prices guidance rather than displaying an incomplete account total as complete.

New E*TRADE runs use the same held prices for valuation and held SELL/BUY estimates, and the latest cached eligible unheld candidate quotes from Sync All. Freeze all prices and provenance. Running the optimizer or viewing a plan makes no broker requests. Accepted changes to prices, portfolio or transition state invalidate affected planning results without repricing saved runs. For remaining orders after an in-app fill, recheck individual eligibility under §5.

Retain no-trade, infeasible, stale-data, and incomplete-tax-profile states honestly without fabricating figures. Never present an orphaned sell or replacement buy as executable.

### 4.2 Repeated planning and provisional budgets

**One transition.** Start explicitly from reviewed saved tax facts and ceilings. Lock YTD ST/LT, rates, carryforwards and deduction assumptions while active, including pauses. To change these or cross a tax year, explicitly finish and review/update actual YTD before starting again. Unlock on finish; never write estimates into saved YTD. Allocation targets and ETF preferences remain editable. Enforce the tighter opening/current ceilings and current per-basket protections. Only finish followed by a new start renews allowances. Pause/resume, mode changes, replanning, restart, sync and clearing Activity never do. Preserve broker and wash facts.

**Review and execute externally.** The optional trade checklist offers temporary, initially unchecked reminders per included SELL lot and consolidated BUY, separate from optimizer selection. Reminders survive filtering and lot expansion, but clear when ending the checklist, leaving the review, clearing Activity, changing the plan or revision, or losing checklist availability. They never record fills or change budgets, tax, cash, lots or wash facts. Replan in either mode from local data without requiring a refresh or sync. Show holdings and price timestamps separately without warning about age. Unchanged inputs may produce the same plan. Keep §7 safeguards.

**External-only plans (`d-0100`).** Review the frozen basket and explicitly confirm counting **its entire estimate once**, regardless of checkboxes, skipped or partial trades. Review the provisional budget projection first, then choose whether to count in a focused confirmation; dismissing it counts nothing. No portfolio sync is required for confirmation. Do not prompt for a sync before planning. Plan Next Batch is a separate explicit request. No automatic reads, solves, or matching of outside trades. Counted revisions cannot be traded through the app.

If an external-only estimate includes a lot used by an app SELL, the owner compares E*TRADE trade records before confirming and counts the estimate only if the external sale is separate. The app does not match the sales or add another confirmation or placement check.

**Plans traded in-app (§5, `d-0115`).** Replace whole-estimate confirmation for that revision with automatic accounting on a user-requested transaction-history refresh. Apply only verified SELL fills from the app’s orders in this transition. Count each filled portion once, not skipped trades or unfilled remainders. Keep other counted revisions. Never write fills into saved YTD or change frozen recommendations.

Show confirmed results, outstanding commitments and remaining provisional allowances separately. Reserve uncertain exposure without crediting unverified losses. If lot attribution, adjusted basis or fees are missing, explain how to recheck and block only actions that need the missing facts. Reflect actual overruns even when they exceed a planning limit.

**Budget review.** Distinguish synchronized holdings from counted estimates, verified app fills, proposed changes and combined effects. Estimates are not execution evidence. Show gross positive lot gains, ST/LT results, incremental and cumulative modeled tax, remaining limits, actual synced holdings and cash, proposed stock retirement, names, orders/lots, drift and IVV warnings. Never attribute holdings changes to a particular plan. Warn that skipped losses, execution differences and unrelated trades can overstate headroom. Provisional limits do not guarantee actual tax or gain outcomes.

## 5. Manual E\*TRADE orders

**Release boundary.** The owner authorized manual Place Order across the application for the one bound E\*TRADE account (`t-0314`). This enables the feature, not any order: every order still needs its own fresh matching broker preview and affirmative approval. No agent or automated test may operate the live account. See the [execution plan](transaction_execution_plan.md) and [interactive study](design/order-execution.html).

- **Preview one order (`d-0125`).** Start with **Preview with E*TRADE** on an eligible Recommendations → Proposed orders row. Combine the exact saved instruction and the broker estimate in one dialog. Show the managed account, side, ticker, exact quantity, terms, estimated proceeds (positive credit) or cost, commission and fees. Distinguish planned gain/loss from the broker estimate. For BUYs show frozen balances and funding dependencies. For SELLs show all lots at plan in acquisition-date order, with a selected-only filter, adjusted cost per share (six decimals; may differ from Price paid), shares available at plan, shares for sale, term and planned gain/loss. These are requested lots, not verified assignments. Keep broker IDs, plan timestamps, routine tax reminders, messages and disclosures in expandable details. Keep blockers visible. Planning, local inspection and budget actions never submit an order.
- **Reopen without replanning.** Show **Preview with E*TRADE** on each saved row in Recommendations with its exact revision and selected lots. A frozen transition budget and local login enable preview; opening balances and BUY dependencies are information, not restrictions. A newer run, different proposed date, policy edit or refresh does not invalidate the instruction. Reopening never restores approval or contacts the broker.
- **Preview then approve.** Require a fresh matching broker preview and a separate affirmative Place action for this ticket. Never silently change terms or quantity. The three-minute deadline is for submission, not execution. When it expires, replace Place with **Refresh preview** in the same dialog; keep the instruction and lot filter, and require fresh approval. No blanket approval, auto-renewal, unattended retry or automatic continuation.
- **Market · regular session · DAY (`d-0116`).** These are execution terms, not a restriction on when the owner can request a preview. Support after-hours requests without a local exchange calendar. Show E*TRADE’s session information and warnings, distinguish the proposed date from a broker-confirmed date, and disclose that the opening price may differ. Never guess a date or present a closing price as live. No extra cash buffer or price-movement threshold. Keep the frozen proposal; allow a new explicit preview without a solve if still valid.
- **Owner responsibility after planning (`d-0124`).** The owner checks current funding, settlement, positions, open orders, prices, fees, tax limits, holding periods and wash-sale effects. E*TRADE decides broker acceptance. The app does not refresh these inputs or reassess financial eligibility when reviewing, previewing or placing. Planning, estimate confirmation and verified-fill accounting retain their own rules.
- **Preserve the instruction.** Verify the bound account, login, saved revision, exact quantity and selected lots, terms, preview identity and three-minute validity. Reject conflicting allocations or explicit substitution, not omitted echoes or missing execution dates. Display broker messages and estimates. Never resize, refresh or re-preview automatically. Preserve the exclusion between counted estimates and app orders. Each subsequent order needs its own preview and approval, not a full sync or fill.
- **Follow up on the row or in Debug Tools.** Treat a matching broker order ID with a creation or next-session review notice as pending, even without lot details (`d-0128`). Verify final lot assignment after execution. **Check status** refreshes List Orders on demand. Distinguish open, partial, filled, cancelled, rejected and expired outcomes; preserve any fills. Direct cancellation to E*TRADE. On transaction refresh, link verified activity and show available wash details separately from pending attribution, fees and settlement. No need to wait for settlement to verify submission. If submission is uncertain, keep reservations, warn against resubmission and offer a targeted status check. Preserve receipts and recovery across restart and Activity deletion.
- **Delete an unplaced reservation (`d-0127`).** In Debug Tools → App order submissions, allow permanent deletion only after dispatch finishes and the preview expires, with no receipt, order observation or counted sale. Show the exact side, ticker, quantity and attempt time. Require the owner to confirm they verified non-placement at E*TRADE; a missing order is not proof. Remove the local submission and holds without recording a cleared state. Never cancel, retry, change realized gains or affect other attempts. A new order needs a fresh preview and approval.

## 6. Point-in-time workflow

Start from the latest usable local snapshot. Steps 1 and 2 are independent manual actions, not prerequisites to repeat before each plan.

After you connect E*TRADE, the backend can restore the completed login from the OS keyring across reloads. After two hours idle, the next requested broker operation renews access without a background sync. Sign in again at midnight US Eastern or if authorization fails. A restart does not restore a pending login or an order preview (`d-0123`).
Use one split button on Overview. Start with **Sync All**. Selecting an item runs it and makes it the next primary action in this browser. Planning uses the saved inputs without waiting for any sync or warning about different read times (d-0122). Financial validation still applies.

1. **Sync All:** Read the managed account’s 30-day transaction history, then balances, positions, and exact per-position lots. As the final broker read, fetch quotes for the newly validated holdings and eligible unheld BUY candidates. Keep the last decoded row per transaction ID and skip rows dated after the local history end date; skipped rows do not block sync or enter the snapshot. Use investable cash (`Computed.cashAvailableForInvestment`) and settled cash (`Computed.settledCashForInvestment`); if the balance has no broker as-of, label the snapshot using the response receipt time. Validate everything required before publishing atomically.
   If an individual position-lot detail read returns a non-auth HTTP/transport failure or no detail/lots, omit that holding and its lots from this refresh, continue reading the other positions, and warn in Overview that E*TRADE did not return tax lots and totals/analysis exclude the listed ticker(s). The next successful Sync All or Holdings read retries every listed holding and clears the warning when none are omitted; account-wide, authentication, malformed-lot, exact-basis, and reconciliation failures still preserve the prior complete snapshot.
   Start a backend-owned sync and show actual stages, including progress through individual holdings. Reloading Overview reconnects without starting another sync. An interrupted backend reports failure rather than retrying automatically (`d-0106`).
   Keep omitted tickers and their warning with the published portfolio through reloads, restarts, failed syncs and price refreshes. Replace the list only on successful Sync All or Holdings. This is not a certification of completeness or an optimizer restriction (`d-0107`, amending `d-0046` and `d-0082`).
   **Holdings** reads balances, positions and exact lots only, with the same validation and omission handling. Preserve applicable held and candidate prices and their original timestamps. A new holding may lack a price until Prices runs. **Transactions** reads only the same bounded transaction history and updates its coverage. Neither depends on a quote fetch.
2. **Prices** independently when only prices need updating: quote every distinct symbol in the published holdings without re-reading or updating shares, lots, cash, or transactions. Save usable held quotes together, preserve eligible unheld quotes, and keep the previous price and its broker timestamp for each held symbol that did not return a usable quote. Show the update count and affected symbols on Overview, identify totals and weights that include carried-forward prices, and withhold complete totals if any holding has no usable mark. A failed request that does not produce trustworthy per-symbol evidence publishes nothing. Sync All still requires complete quotes. Overview distinguishes the quote timestamps from the full-sync as-of; refreshing prices does not verify the older non-price data (d-0117).
3. **Create a run** only on explicit optimizer request. Validate saved policy, holding resolution, remaining lot quantities, wash history, cash, restrictions and required marks. The optimizer can use refreshed held prices without another portfolio sync. A held refresh failure warns on Overview and Recommendations but does not block planning or re-solves if a usable previous quote remains. Missing or unusable required marks still block and name affected symbols: Prices for held-only gaps, or Sync All if unheld candidate quotes are needed. Quote age alone still does not block planning. Saved results are not repriced. Other sources keep their existing price inputs.
4. **Optimize** across eligible choices, comparing the [permitted alternatives](optimizer/functional_specification.md#which-basket-is-recommended). Recommend a manageable self-contained batch under the effective limits, exact tax, drift, cash and wash constraints. Prefer exact full exits for otherwise comparable results. Round partial SELLs per lot to the nearest 0.001 share and omit zeros. Fund BUYs in 0.001-share increments. Repair and independently validate the actual rounded basket before ranking.
5. **Review** ranked groups without placing orders. Adjust recommendation group selection and re-solve replacement buys from frozen inputs without network access. Reopen saved results with their original review notices. On permitted re-solves, refresh notices for the resulting groups using frozen history and the proposed date. Activity can permanently clear all events and saved runs/baskets after confirmation.
6. **Replan or advance:** replan locally without a refresh, or review and count an external-only plan’s entire frozen estimate (§4.2). Never start the next plan automatically.
7. **Manual execution (when released):** follow §5. Neither a planning warning nor a local recording substitutes for broker verification. A user-requested transaction refresh updates verified in-app fill accounting (§4.2), not saved YTD.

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

Automated tests cover local financial semantics, exact policy validation, IRS netting, wash-sale logic, both optimizer modes, estimate confirmation without a new sync, shared allowances, subset re-solves, and UI workflows. **Real E\*TRADE OAuth, sync, market-data fetches, and future order flows must be tested by a human against a live account.**

## 8. External references

- E\*TRADE API & terms: https://developer.etrade.com/getting-started/developer-guides · https://developer.etrade.com/support/terms-of-use
- IRS Publication 550: https://www.irs.gov/publications/p550
