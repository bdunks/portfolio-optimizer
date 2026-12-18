# Cash-first rebalancing and a measured DI exit

**Owner-approved design · Implementation pending · Backlog `m-020`**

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

The old [screen](../backend/app/optimizer/core.py) admits profitable funds as `allowed_etf_swap_exit` even inside a band. [Scoring](../backend/app/optimizer/validation.py) rewards moving toward the approved ETF share and reducing **total** lots or positions. Selling an unrelated fund to buy a US ETF can look attractive without retiring a single stock.

In the newer run, the US ETF share rose 10.42 percentage points. Direct-stock sales amounted to only 31% of the increase in US ETF dollars. Despite a cleanup weight 100 times each other weight, final scoring gave no net cleanup credit: the sizing model rewards partial reductions, but validation counts net closures. This is not evidence that a different weight would have found a good basket.

Wider bands leave that path open. A zero gain budget also blocks desired DI gains. A zero tax ceiling can still permit fund gains. **Permission to sell must come before scoring.**

## 1. What can be sold?

| Holding | Ordinary recommendation |
| --- | --- |
| Strategic ETF at a gain or breakeven | **Hold.** No exception for drift, zero target, changed preference or a favorable net tax result. |
| Strategic ETF at a loss | Harvest only if the actual sale is material and saves modeled tax. Replace its exposure at the highest eligible saved rank. A retired sleeve can exit at a qualifying loss without buying back. |
| Completion ETF, including VB or VXF | **Hold for now**, even at a loss. Count the exposure it still provides. |
| Individual DI stock | Prefer losses and flat lots. Allow gains for worthwhile extra progress within the tax, gain and alignment limits. |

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

### Which stocks might be worth trimming?

Compare **individual stocks only** with a large-cap proxy such as IVV or VOO. Flag overweights and low-cost lots. This is optional: a benchmark need not be purchased, and selling a proxy overweight is not automatically good for the whole portfolio.

### What will the US sleeve actually own?

Use one broad reference, such as ITOT or VTI. For each issuer, sector and size segment:

```text
Desired direct-stock dollars = whole-US target dollars − exposure already in funds
Active dollars               = actual direct-stock dollars − desired direct-stock dollars
```

Use the actual holdings of every retained or proposed fund. [VB](https://fund-docs.vanguard.com/F0969.pdf) covers small caps; [VXF](https://fund-docs.vanguard.com/F0965.pdf) is designed to complement the S&P 500. Neither justifies subtracting a flat “tail” percentage from every segment. Buying the exact benchmark with new cash can dilute a percentage mismatch without reducing its dollar size.

**Worked example — why the stock-only comparison is insufficient**

A synthetic $100 US sleeve holds two stocks and a completion fund. Sell $10 of each stock and buy $20 of the broad benchmark. Keep the completion fund.

| Exposure | Target | Before | After |
| --- | ---: | ---: | ---: |
| A | 40% | 40% | 38% |
| B | 40% | 40% | 38% |
| Other | 20% | 20% | 24% |

The remaining direct stocks still match a 50/50 proxy. Yet whole-sleeve active share (half the sum of absolute weight gaps) rose from **0% to 4%**. That is a holdings difference, not forecast tracking error. If retaining a fund limits further progress, show the conflict rather than overriding protection.

**Missing data means no DI sales.** If required whole-US coverage is missing, stale or unreliable, defer even loss and flat DI lots. Explain the gap. Cash deployment and independently eligible ETF harvests can still proceed. A missing optional proxy is different: skip that comparison only.

At review time both local cache-status endpoints showed ITOT configured but missing. The standard application does not supply the complete set of required exposures by default. **Expect DI sales to pause in Phase A.** Phase B must establish coverage, approve the alignment limits and verify the actual basket before resuming them. We have not established whether VB is correctly sized.

### How much stock exposure actually went away?

Measure direct-stock dollars sold at frozen prices divided by opening direct-stock dollars. Also show dollars remaining and names fully exited. New money and ETF swaps get zero credit. Display ETF composition separately: a 100% approved-ETF goal can be incompatible with retaining VB.

## 4. What should the user set?

**Allocation Policy — save financial intent.** Keep allocation, fund rank, stock-exit goal, benchmark, alignment protections, tax facts, both ceilings and harvest criteria. A $100 gain offset by a $100 loss still consumes $100 of gross gain allowance. The retained-loss target caps discounted credit; it does not stop harvesting.

**Recommendations — choose the work to review.** Show total orders including BUYs, with an optional tighter lot limit. One SELL order can cover many lots. Retire the four solver weights and separate sell-ticker knob without hiding or widening existing constraints. The [current API](../backend/app/services/optimizer_service.py) already supports tightening per-run limits; both UI entry points currently send defaults.

**The search can consider more trades than it recommends.** Size a self-contained, funded batch. Never take the first few orders of a larger plan: that can strip out funding, an offsetting loss or a required replacement.

## 5. What is worth testing?

The [historical tight-lot case](optimizer_candidate_starvation.md) lost useful stocks before sizing. A separate zero-tax-cap case in `d-0066` admitted the right stocks but missed a feasible quantity. These require different remedies.

Start with alternative baskets using the existing solver. Measure **10, 60 and 300 seconds as offline ceilings**, not mandatory waits. Bound attempts too. Record time to a valid result, what better outcomes extra work found, and what was skipped. Keep today's 10-second production limit until evidence and owner approval justify a change. No automatic solver rewrite.

The earlier planners in `~/dev/portfolio-transition/di-exit-plan/` are references, not dependencies:

- `simple_planner.py` coordinates overweight trims and checks active share, assuming proceeds buy [IVV](https://www.ishares.com/us/products/239726/ivv-ishares-core-sp-500-etf).
- `planner.py` delegates to `optimizer.py` to compare conversion first, then alignment, pace and tax, assuming [ITOT](https://www.ishares.com/us/products/239724/ITOT).

Both exclude existing ETFs from the modeled stock book. Borrow the ideas, not those assumptions, projected years or execution shortcuts.

## Start here in a new session

Use the worktree containing this document. Read `AGENTS.md` and the Backlog skills, then inspect the milestone and **first authorized** task. Do not rely on a project-wide “next” result to select this milestone.

```sh
backlog milestone show m-020 --json
backlog task list --milestone m-020 --json
backlog task show t-0228 --verbose --json
```

| Phase | Tasks | Outcome |
| --- | --- | --- |
| A · Protect and fund | `t-0228`–`t-0231` | Block prohibited sales, validate useful harvests, compare cash only and explain deferrals. |
| B · Measure and align | `t-0232`–`t-0239` | Establish coverage and actual exit metrics, review snapshots, then enable aligned DI baskets. |
| C · Evaluate search | `t-0240`–`t-0244` | Compare breadth, time and review limits separately under the [quality protocol](optimizer_quality_protocol.md). |
| D · Simplify and verify | `t-0245`–`t-0247` | Migrate controls safely and verify the complete review experience. |

**Settled:** fund protection (`d-0067`), coverage and progress (`d-0068`), pooled proceeds and best-permitted default (`d-0069`), search evaluation (`d-0070`), policy vs review controls (`d-0071`).

**Still needs owner input:** data sources and coverage rules (`t-0233`); numerical alignment tolerances, meaningful progress and existing stock goals (`t-0236`); benchmark effort and production search choice (`t-0240`, `t-0243`); migration of saved limits (`t-0245`). Do not guess these values.

Tasks start in Draft. Follow native prerequisites and read the referenced decisions before implementation. Use synthetic fixtures and isolated databases. No live broker calls, order placement, activity reset or implementation approval follows from this document.
