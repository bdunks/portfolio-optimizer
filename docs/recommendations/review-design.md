# Recommendations: review a plan in place

**Design reference · m-022 / A1 · t-0266** — proposed experience, not a description of the shipped UI. The primary question is **“What would this plan change, and what do I need to check?”** A person should not have to open another report to find their first order.

Open [the six annotated studies](review-mockups.html) in a browser directly from disk. No server, build, data file or network connection is needed. If a Markdown viewer shows source, open the HTML file itself. The dark index, captions and margin notes are for reviewers, not the app. Expand the disclosures and try the reminder boxes; other controls are drawings. All dates, identifiers, securities and amounts are fictional. Excerpts are not a proposal to truncate real orders.

| Study | What to inspect | Delivery |
| --- | --- | --- |
| [01 · Current and saved plans](review-mockups.html#results) | What changes, limitations, export and the first orders. Open the next-plan choices on the saved example. | C1–C3, D3 |
| [02 · Exact lots and funding](review-mockups.html#orders) | One sell, three lots, two kinds of wash information, and a buy funded by 17 sales. | D1–D2 |
| [03 · Adjust plan](review-mockups.html#adjust) | Multiple groups, a shared purchase, a local change, recalculation and rejection. | E1 |
| [04 · Checklist and counting](review-mockups.html#checklist) | Temporary reminders, a separate estimate decision and the receipt. | F1–F2 |
| [05 · Narrow layouts](review-mockups.html#narrow) | Initial result and expanded lot as two moments in a single scrolling page. | D1–D4, H2 |
| [06 · Recent plans and comparison](review-mockups.html#compare) | Choose, open or compare two results. See the fallback for different inputs. | G1–G3 |

## Read the page from top to bottom

1. **Identify the plan.** Current, saved, stale or unverified; proposed date, scope and revision. Keep **Export** (CSV / JSON), **Recent plans** and **New plan** easy to find. A new scope is an input to a future request, never a filter on this result. On an eligible current plan expose **Adjust plan** once beside the orders.
2. **Explain the outcome in a sentence.** Use the returned reason and the most relevant measure. For example, “$7,810.00 in proposed stock sales, with no projected gains.” Then explain what funds the buys and how many positions would close. A cash-only, harvest-only or no-trade result needs its own reason, not a stock-exit headline with zeros.
3. **Summarize the trade-off.** Orders against the actual limit (or count only for Full portfolio), estimated net gain/loss, tax effect and cash after. Surface meaningful constraints and limitations before the order list. Do not equate a loss with tax savings. If the source is a *benefit*, retain that label and sign unless the tax-change direction is explicitly established.
4. **Offer evidence.** Default to closed disclosures for comparisons, funding/tax/allocation and assumptions. Keep material exceptions visible outside them. Do not repeat the entire summary in a footer or dialog.
5. **Review orders.** One row per confirmed consolidated order in returned sequence. Show counts by side and sell lots separately. Search by ticker, clear search and expand/collapse visible lots. Preserve full totals, show “3 of 19 orders” when filtered, and offer Clear when nothing matches. Search, expansion and sleeve filters never change selection, execution sequence or export contents.

### The page changes with the result

| State | Show | Do not imply |
| --- | --- | --- |
| No plan | **20 orders** by default or **Full portfolio**, readiness guidance, separate portfolio and price times, explicit start and Recent plans. | Changing a scope starts work, refreshes prices or increases permissions. |
| Running or stopping | Stage, appropriate Cancel action, and the previous confirmed revision labeled read-only if available. Reconnect to the same operation. | Countdown, automatic retry, queued work or a draft result. |
| Current | Verified result and applicable actions. Show only useful group/filter controls. | A validated proposal is a trade, a guarantee of optimality or an executable quote. |
| Saved or stale | Original estimates and times; state why this is not current. Keep eligible review and revision-pinned exports. Hide group editing. | A stale plan is repriced from current holdings. Eligibility to count a frozen estimate is checked separately. |
| Unverified or broken links | Explain what could not be verified and how to recover. Hide untrusted totals, order review, export and mutations. | A partial list is safe to use. |
| No improvement, inconclusive or infeasible | Distinct returned reason, meaningful evidence and appropriate next action. | An incomplete search proves no plan exists, or unavailable values are zero. |

## Where the current review goes

Source inventory: `frontend/src/pages/RecommendationsPage.vue` and `frontend/src/components/` (`TradeGroup.vue`, `ReviewTradesModal.vue`, `TransitionEstimateReview.vue` and their children). Use this as a cutover checklist, not a requirement to keep those component boundaries.

| Existing information or action | Destination and default visibility |
| --- | --- |
| Start controls, readiness, operation notice and resource freshness | **Visible** before a plan; **New plan** afterward. Active progress, stale evidence and actionable blockers stay visible. Distinguish local replan from Plan Next Batch. |
| Run outcome, basket scope, dialog state, selected summary and repeated footer | **Visible once** at the top. Say “19 orders · 17 sells · 92 sell lots · 2 buys”, never “94 selected”. Reinforce planning only, without repeating it per group. |
| API provenance, proposed date, quote time, frozen assumptions | **Plan assumptions and data times**: snapshot, prices, effective limits, tax assumptions, sleeves, targets and allowed securities. **Technical details**: original timestamps, run and policy IDs, revision, source generation and support codes. No raw settings dump. |
| Gross harvested losses, short/long results, signed net, tax benefit, gross gains and ceilings, retained loss and credit cap | Net and tax effect **visible**; breakdown, modeled tax before/after, matched losses and limits in **Funding, tax and allocation**. Separate gross positive gains from net losses. Surface material overages even when collapsed. |
| Allocation review, alternatives, protections and search coverage | **Why this plan?** Show no trade, cash only, strongest loss-first, funded no-gain and proposed when available. Preserve gross gains, tax, alignment, cash required, stocks sold, order/lot counts and the supported incremental comparison. Group equal measures only from exact evidence; keep each labeled outcome inspectable. |
| US transition and exposure review | **Funding, tax and allocation**: settled buying power, proceeds, purchases, before/after cash, deferred sales, drift by sleeve, stock dollars sold and remaining, exits, approved versus completion funds and transfers into/out of US equities. Include IVV holdings date, coverage and gaps for remaining direct stocks. Missing IVV is a limitation, not a sale veto. |
| Ranked groups, sleeve filters, rationale, cash effects and group selection | **Order context** and **Adjust plan**. State each common purpose once, with priority, economic impacts and linked orders inspectable. A single group needs no rank contest, one-option filter or bulk controls. Keep its inclusion choice accessible if editable. |
| Selected orders, lot cards, price and basis | **Order row → inline detail**. Preserve ticker, side, exact shares, price and as-of when supplied, notional, lot count, term, gain/loss, acquired date, broker lot ID and per-share adjusted basis. Mark approximate unit basis at the cell; explain once that broker total cost is authoritative. |
| Shared buys, reasons and dependencies | **Buy row**: sleeve/role, automatic sizing, funding source, number of required sales and settlement caution. **Expand** exact sequence/ticker list and group references. Only claim settled-cash funding when supported. |
| Wash status, selected group notes and warnings | **Visible at affected group and in review**, even with lot rows closed. Link to exact affected orders/lots. Keep the distinctions below. |
| Temporary reminders, frozen budget and transition estimate review | **Checklist** for applicable plans; **Review budget impact** for the separate provisional decision. Label original budget versus current headroom. Never infer eligibility from a checkbox. |
| Dialog footer, Close, CSV/JSON and export errors | **Export** at the top for the whole displayed revision, even when filtered. On conflict explain the change; never download a newer revision silently. Errors appear at the action. Overview and Activity enter this same review; no second report to close. |

### Say what needs attention

- **Blocking:** state the problem and the next safe action. Use “Couldn’t apply these changes. Revision 3 is unchanged” only when that is confirmed. If the outcome is unknown, check status instead of resubmitting.
- **Limited result:** “Plan validated. Search incomplete. Some alternatives weren’t tested.” Keep skipped checks, quantity limits and reasons available. Never display `scheduled_comparisons_incomplete` as the explanation. Unknown warnings need a visible fallback and the original diagnostic.
- **History gap:** specify security, side, proposed date, affected sell lots or buy, verified dates, uncovered dates and what to check: purchases for a loss sale, executed loss sales for a buy. A gap is neither clearance nor a new acknowledgment gate. Known conflicts still block. Keep rejected-candidate diagnostics out of the header.
- **Conditional restriction:** “If sold Apr 6, do not buy XYZ through May 6. Next eligible date: May 7.” Group only identical evidence for the same security and action, retaining every affected lot. Split different dates or subsets. Never present this as an executed restriction.

## Keep four decisions separate

| User action | What changes | What stays unchanged |
| --- | --- | --- |
| Adjust plan → Apply & recalculate | Stage group IDs locally; apply once against the confirmed revision. Replace orders, funding, notices and totals together on verified success. | Discard, cancellation and failure do not publish a replacement. No independent buy, lot picking or broker request. |
| Check a reminder | One initially unchecked reminder per included sell lot and consolidated buy, keyed by stable identity. Preserve through filtering/expansion; clear on review exit, reset or new revision. | No fills, writes, selection, export, budget or tax changes. |
| Review budget impact → Confirm counting the whole estimate | After a valid preview, explicitly count the entire eligible frozen estimate once, even for skipped, partial or unchecked trades. | No actual YTD edits, execution verification, forced sync, allowance reset or automatic next plan. |
| Choose two saved plans | Read and compare existing results without replacing the active review. **Open** is a separate choice. | No solve, merged basket, order queue, combined export or budget effect. |

**Adjustments.** Distinguish selected group IDs from visible rows and display labels. Keep omitted groups restorable. Label all-group actions across filters. Explicitly clearing all sells may still allow cash-funded buys. Mark staged changes, disable unchanged or duplicate submissions, invalidate stale drafts, and preserve the prior confirmed review while working. For shared purchases, show the order once and link every contributing group. Priority explains economic importance, not execution order.

**Counting.** Keep synced holdings, cash, omitted holdings and saved actual tax facts separate from counted, proposed and combined estimates. Show per-plan and effective shared limits, gross positive gains, short/long results, incremental versus cumulative modeled tax and remaining room from the preview. Show overages and the risk of overstated room before confirmation. Preserve existing policy, transition, tax-year, revision and idempotency checks. On uncertain confirmation re-read status, not the write. Show the receipt and a separate Plan Next Batch action. Recommend manual **Sync Portfolio** after outside trades; **Refresh Prices** alone does not refresh lots, cash or history.

**Comparison.** Name both scopes and the subtraction direction. The illustrative $7,810.00 is 78.1% of the larger proposal’s $10,000.00 in stock sales, not of account value. Omit ratios with missing or zero denominators. Show effort as well as outcomes; do not assume a subset or declare a winner. Successful Activity cleanup clears recent and compared plans, not the transition. Failed cleanup preserves the view.

## Visual and interaction rules

- **Hierarchy:** reuse the existing workspace shell and semantic tokens in `frontend/src/styles/globals.css`. Use a neutral surface, thin separators, restrained teal for primary actions, amber for attention and red for failures. Sales and intentional losses are not failures. Pair status with text. Check both application themes; the light studies are not a new palette.
- **Rhythm:** system sans, 22–24 px page title, 24–30 px outcome, 18–20 px figures, 16–18 px section headings, 14 px body, 12–13 px secondary labels. Use 4/8 px spacing increments, 16–24 px between sections, 24–32 px desktop and 16 px narrow insets. Prefer one continuous surface over nested cards. Align numbers right with tabular digits.
- **Values:** grouped dollars to cents, explicit signs for changes, percentages normally to two decimals and percentage-point gaps labeled `pp`. Keep exact inputs and exports; never round for math. Distinguish nonzero sub-cent amounts, approximate values, `Unavailable`, `Uncapped`, zero and `—` (not applicable). Preserve sell fractions and broker IDs as supplied. Buys show hundredths. Format instants in `America/New_York` with `ET`; never timezone-shift calendar dates.
- **Desktop (1440 × 900 reference):** keep the first order and export in the initial viewport in the ordinary case. Sticky column labels follow the long order list. Never hide a material warning to fit a height target.
- **Compact (roughly 680–1023 px of content):** wrap actions, switch metrics to two columns, bring analysis into one column and place secondary row detail on a second line. Keep order sequence, side, ticker, exact shares and value together. Break earlier at zoom or when the sidebar reduces space.
- **Narrow (below about 680 px; 390 × 844 example):** full-width order disclosures, labeled stacked lots, two-column metrics and per-measure comparison blocks. Wrap long IDs without truncation. Prefer 44 px touch targets. No horizontal page pan or fixed-height order list. The phone frames are illustrations, not a production width or height constraint.
- **Keyboard:** use native controls or accessible house components. Give each expander a security/sequence label and expanded state. Enter/Space toggles; retain focus on the trigger. Tab follows visible reading order. Search never steals focus. Restore focus after clearing filters, closing an action or returning from comparison. Route changes focus the review heading; announce progress and errors without repeatedly stealing focus.
- **Confirmation:** use a short titled dialog or dedicated confirmation step, not another scrollable trade report. Focus its heading or safe return action, contain focus if modal, allow Escape before submission and return to the trigger. Never default focus to the consequential action. Label reminder checkboxes with the order and lot identity and distinguish them from group choices.

## Boundaries and handoff

The [functional specification](../01_functional_specification.md) §§4–7, [technical specification](../02_technical_specification.md) §§4.5 and 8–9, and optimizer [financial](../optimizer/functional_specification.md) and [publication](../optimizer/technical_specification.md) rules take precedence. Relevant Backlog decisions: `d-0004` (no broker writes), `d-0005` (unique orders), `d-0052` (quantity precision), `d-0057` (history gaps), `d-0084` (two scopes), `d-0090` (confirmed revisions) and `d-0100` (whole estimate, advisory sync).

**Open question for G1:** which existing evidence proves two plans differ only in scope, especially after a group adjustment or a change to provisional limits? Check frozen portfolio, prices, policy, date, exposure and transition context. Do not equate similar timestamps or equal totals with compatibility. Until proven, explain the missing evidence, withhold differences and offer individual reviews. Escalate a required contract or eligibility change rather than inventing one.

**Next: A2 (`t-0267`).** Reproduce the 19-order / 92-lot and 46-order / 155-lot cases with synthetic test data, plus a small multiple-group case. The examples here are visual excerpts, not fixtures. At D4 (`t-0276`), compare the working page with these studies and record the owner’s feedback before rollout.
