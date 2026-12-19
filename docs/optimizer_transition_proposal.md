# Cash-first rebalancing and a measured DI exit

**Backlog `m-020` · Phase B corrections `d-0081`–`d-0082` · Phase C plan `d-0084`–`d-0089` · Implementation on hold**

The goal is to **retire individual stocks without losing the market exposure they provided**. Use cash to rebalance. Harvest worthwhile fund losses. Do not sell an appreciated ETF to improve a percentage on a dashboard.

This document explains the decisions and how to start work. The [functional specification](01_functional_specification.md) defines behavior and the [technical specification](02_technical_specification.md) defines the calculations and safeguards. Neither the design nor a Draft task authorizes trading.

## Why the old result looked wrong

Two saved baskets exposed different failures. These are aggregate observations from the [read-only review](../README.md#review-recent-optimizer-runs), not benchmark results or target portfolio settings.

| Observation | What it tells us |
| --- | --- |
| In the newer basket, 71 of 75 sold lots were ETFs. Of 66 appreciated ETF lots, 65 were already in-band. | The sale rule was wrong. Drift bands alone cannot fix it. |
| Two in-band sleeves ended farther from target. The basket closed no positions and the model reported no added tax. | Zero modeled tax does not mean zero realized gains or useful cleanup. |
| The earlier basket raised the approved US ETF share by 2.42 percentage points without selling any individual stocks. | ETF share measures composition, not a direct-indexing (DI) exit. |
| The workers reported 3.71 and 2.11 seconds. Both finished their scheduled tax regions but warned that ETF alternatives were skipped. | Neither result establishes that a longer deadline alone would help. |

The prototype screen admitted profitable funds as `allowed_etf_swap_exit` even inside a band. Its scoring rewarded moving toward the approved ETF share and reducing **total** lots or positions. Selling an unrelated fund to buy a US ETF could look attractive without retiring a single stock.

In the newer run, the US ETF share rose 10.42 percentage points. Direct-stock sales amounted to only 31% of the increase in US ETF dollars. Despite a cleanup weight 100 times each other weight, final scoring gave no net cleanup credit: the sizing model rewards partial reductions, but validation counts net closures. This is not evidence that a different weight would have found a good basket.

Wider bands leave that path open. A zero gain budget also blocks desired DI gains. A zero tax ceiling can still permit fund gains. **Permission to sell must come before scoring.**

## 1. What can be sold?

| Holding | Ordinary recommendation |
| --- | --- |
| Strategic ETF at a gain or breakeven | **Hold.** No exception for drift, zero target, changed preference or a favorable net tax result. |
| Strategic ETF at a loss | Harvest only if the actual sale is material and saves modeled tax. Replace its exposure at the highest eligible saved rank. A retired sleeve can exit at a qualifying loss without buying back. |
| Completion ETF, including VB or VXF | **Hold for now**, even at a loss. Count it in the US allocation, not in direct stocks. |
| Individual DI stock | Prefer losses and flat lots. Allow gains for worthwhile extra progress within the tax and gain limits. |

Apply protection **per lot**, including after rounding and when the user changes selected groups. If clearing a recent purchase for a wash sale would require selling a protected ETF lot, skip the harvest. Never disguise a large sale with a token replacement BUY.

**Would we pay more tax without this harvest?** Compare the same other sales with and without the loss. A loss may offset a stock gain even if the final added tax is zero. But harvesting just to record a loss after its modeled value has run out is not a reason to trade.

A future *Reallocate this sleeve* request would need separate, explicit permission. It is **not** a switch to add in this milestone.

## 2. Which basket should win?

1. **Start with no trade and cash only.** Use spendable balances, including deposits and dividends already received. Do not count them twice.
2. **Compare loss-first and gain-enabled baskets.** Consider gains and losses together; one may make the other feasible.
3. **Fund required ETF replacements, then pool DI proceeds with cash.** Repair breached sleeves before fine-tuning underweights. DI proceeds need not stay in US equities. Show the net transfer and remaining drift.
4. **Default to the best permitted basket found.** Show how much additional stock exposure it retires and what that costs versus loss-first. For comparable progress prefer lower tax, lower gross gains, better alignment and fewer orders or lots. Do not spend the budget just because it is available.

If no permitted sale helps, show the remaining cash need. Waiting is an acceptable result.

## 3. How do we know the DI exit is working?

Keep three questions separate.

### Which individual equity lots should be evaluated first?

Every individual equity is in scope for eventual full exit (`d-0075`). There is no residual stock target. Prefer tax-efficient trims that reduce overweights versus IVV. Once full exit is confirmed and both existing caps reviewed, there is no additional gain switch (`d-0077`).

### What concentration is left in the direct stocks?

The direct stocks approximate IVV. VTI and ITOT are possible destinations for the proceeds, not the yardstick for the remaining stock book. Exclude VB and all other ETFs from this comparison.

If $100,000 remains in stocks, a $7,000 position has a 7% weight. If IVV holds 5%, the gap is +2 percentage points. Selling $10,000 of other stocks increases the weight to 7.78%, widening the gap to +2.78 points. Warn, but don't veto an otherwise worthwhile sale. A hard percentage limit could strand the last few stocks as the denominator shrinks. At zero stocks the exit is complete.

Use the [cached IVV comparison](optimizer_exposure_coverage.md) when available. Missing evidence does not block a sale. The [earlier experiment](optimizer_alignment_comparison.md) studied a different question: alignment of the whole US sleeve.

### How much stock exposure actually went away?

Measure direct-stock dollars sold at frozen prices divided by opening direct-stock dollars. Also show dollars remaining and names fully exited. New money and ETF swaps get zero credit. Display ETF composition separately: a 100% approved-ETF goal can be incompatible with retaining VB.

## 4. What should the user set?

**Allocation Policy — save financial intent.** Keep allocation, fund rank, stock-exit goal, benchmark, concentration warnings, tax facts, both ceilings and harvest criteria. A $100 gain offset by a $100 loss still consumes $100 of gross gain allowance. The retained-loss target caps discounted credit; it does not stop harvesting.

**Overview and Recommendations — choose one of two modes (`d-0084`).** **20 orders** is the default, not a quota. A basket of 19 SELLs and one shared BUY uses all 20 orders, even if those SELLs cover hundreds of lots. **Full portfolio** removes the order limit, not the tax, funding or sale rules. Neither mode has a SELL-ticker cap, lot cap or time selector. Retire the prototype controls rather than hiding them. Full portfolio does not sync the account or opt the owner into a stock exit.

**The search can consider more trades than it recommends.** Size a self-contained, funded batch. Never take the first few orders of a larger plan: that can strip out funding, an offsetting loss or a required replacement.

## 5. How does another batch work?

1. **Plan and review.** Show the last portfolio sync, price freshness and any manual changes. Warn that other activity may be missing. Keep Sync Portfolio and Refresh Prices independent. No full sync, refresh or acknowledgment is required just because the snapshot is old (`d-0087`).
2. **Trade externally, if desired.** In review, check the SELL lots and BUYs actually filled. Start with the recommended shares and price. Change a shared order price once, adjust partial quantities or other actuals, check the financial effects and confirm together (`d-0089`). This records facts locally; it never places an order or changes optimizer group selection.
3. **Plan Next Batch.** Solve again from local holdings, cash, tax and wash facts adjusted for confirmed trades. If nothing filled, the same plan may return. A later voluntary sync reconciles each fill once. Flag conflicts instead of guessing quantities, broker lot IDs or settled funds.

**One transition, one allowance for each ceiling (`d-0088`).** For example, $600 of positive realized gains against a $1,800 gross limit leaves $1,200, even with offsetting losses. Show actual versus proposed progress, incremental and cumulative modeled tax and remaining limits. Only explicitly finishing and starting another transition renews the allowances. It does not reset YTD facts. Clearing Activity removes saved plans, not financial facts.

## 6. What did the search studies change?

The [order-size sweep](optimizer_order_sweep.md) found that removing two separate SELL caps mattered even at the same order count. At 100 orders a funded no-gain basket retired $53,481 and $110,117 more stock than the solver on the two synthetic books. **Add that comparison on fresh runs** (`d-0086`): group eligible loss/flat stock lots by ticker and marked dollars, leave room for purchases and check gains against the strongest validated no-gain alternative. Keep the current solver. Defer broader variants and the [zero-tax sizing miss](optimizer_search_results.md).

In the [sequential study](optimizer_order_sequence.md), five reviews of 20 came within 5% of the best observed single 100-order result on each book, using the same allowance throughout. The full-book solves finished in 140–148 seconds. They retired more stock but consumed gains and left more concentration on one book. These fixed-price simulations do not predict live fills or establish optimality.

**Let the finite search finish or cancel it (`d-0085`).** Show progress and keep cancellation effective during native work and validation. Never publish cancelled or stale results. The [earlier time ceilings](optimizer_search_plan.md) were research controls, not application modes, deadlines or test requirements.

The earlier planners in `~/dev/portfolio-transition/di-exit-plan/` are references, not dependencies:

- `simple_planner.py` coordinates sales of overweight positions and checks active share, assuming proceeds buy [IVV](https://www.ishares.com/us/products/239726/ivv-ishares-core-sp-500-etf).
- `planner.py` delegates to `optimizer.py` to compare conversion first, then alignment, pace and tax, assuming [ITOT](https://www.ishares.com/us/products/239724/ITOT).

Both exclude existing ETFs from the modeled stock book. Borrow the ideas, not those assumptions, projected years or execution shortcuts.

## Start here in a new session

Use the worktree containing this document. Read `AGENTS.md` and the Backlog skills, then inspect the milestone and **first authorized** task. Do not rely on a project-wide “next” result to select this milestone.

```sh
backlog milestone show m-020 --json
backlog task list --milestone m-020 --json
backlog task show t-0243 --json
backlog task show t-0257 --json
```

| Phase | Tasks | Outcome |
| --- | --- | --- |
| A · Protect and fund | `t-0228`–`t-0231` | Block prohibited sales, validate useful harvests, compare cash only and explain deferrals. |
| B · Measure and align | `t-0232`–`t-0239` | Establish coverage and actual exit metrics, review snapshots, then enable aligned DI baskets. |
| C · Search decision | `t-0240`–`t-0243` | Review the [Phase C evidence](optimizer_search_results.md) and the approved planning decisions. No further experiments. |
| C · Authorization and integration | `t-0257` → `t-0258` → `t-0259` → `t-0244` | Record human review and authorization first. Then cancellation, funded comparisons and integration. |
| D · Simplify and repeat | `t-0245` → `t-0246` → `t-0260`–`t-0263` → `t-0247` | Retire prototype controls, expose both modes, account for external fills, reconcile, replan and verify. |

**Before implementation:** record human review of the recommendations from `t-0234` and obtain separate authorization (`t-0257`). The Done status of `t-0234` is not human sign-off. Agree the run lifecycle before coding, and resolve YTD updates, corrections, settlement and disputed matches before transition storage. Use the clean-history precondition in `t-0245`, not a legacy reader or automatic purge.

**Approved policy:** explicit full exit. Warn for worsening gaps over 1 pp per ticker or 2 pp per sector. Require $1,000 extra retirement versus loss-first or finish the exit with positive extra progress, subject to both caps.

Follow native prerequisites and read the referenced decisions. Use synthetic fixtures and isolated databases. This plan authorizes no implementation, live calls, broker order workflow, Activity reset or release.
