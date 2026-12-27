# Optimizer search and validation

[Financial rules](functional_specification.md) · [Application architecture](../02_technical_specification.md) · [Quality assessment](quality_assessment.md)

The worker proposes trades. The backend independently evaluates the resulting orders from frozen inputs before publication. **A continuous solution is neither an executable basket nor the final ranking.**

## Freeze inputs

Use local holdings, exact basis, cash, saved policy, cached exposures, wash evidence, accepted quotes and [transition state](../02_technical_specification.md#45-provisional-transition-state). Freeze and recheck the holdings generation, price publication, policy, exposure and transition inputs.

- **Replan:** Plan Next Batch starts a fresh run on usable local data. Count a reviewed frozen estimate separately without requiring a new sync. Recommend a full sync before planning again after external trades; it is not a gate (`d-0100`).
- **Block:** Refuse a run without saved policy or with unclassified or unresolved holdings. For missing required marks, direct users to Refresh Prices for holdings or Sync Portfolio for unheld candidates.
- **Freshness:** Never call the broker during optimization. Snapshot age alone does not block planning.

Broker-sourced E*TRADE positions and lots must match their frozen full-sync generation and must not be dated after its completion. Preserve their original as-of. A later quote timestamp does not imply later quantities.

## Build candidate baskets

Screen the eligible book before applying the final review size. Compare these alternatives on identical holdings, trade date, policy, intent and remaining allowances:

| Alternative | What it tests |
| --- | --- |
| No trade and cash only | Whether selling improves on holding or deploying spendable cash alone. |
| No harvest and loss-first | Whether fund swaps add value and how much stock can be retired without realizing gains. |
| Funded no-gain alternative on fresh runs | Group eligible loss and flat stock lots by ticker, prioritize marked dollars and reserve room for required purchases. |
| Joint gain and loss search | Whether offsets allow enough additional stock retirement within both ceilings. |

### Lot screening and replacements

Use frozen classification and sleeve assignment, not a ticker name or legacy bucket alone. Check [sale permissions](functional_specification.md#which-lots-can-be-sold) before ranking and again after repair, including wash clearances and group changes.

- **Funds:** Reject all completion-fund sales and any other fund lot with nonnegative realized P/L. For a loss of magnitude `L` on marked notional `V`, require `L ≥ min_tlh_loss_usd` and `100 × L / V ≥ min_tlh_loss_pct`. A full-lot screen cannot qualify a smaller final sale.
- **Marginal tax:** Remove the harvest bundle while holding other sales fixed. Require strictly greater modeled tax without it. Do not sum overlapping counterfactual savings or assume that the comparison itself is feasible.
- **Stocks:** Require verified direct-stock assignment and full-exit intent. Prioritize marginal tax benefit per dollar and positive opening ticker and sector deviations where available. Do not impose a per-lot minimum, index membership or overweight requirement.
- **Replacement:** Use the first saved ETF after actual wash exclusions. For a nonzero target, aggregate harvested notional by sleeve. Require one positive replacement covering it to within one 0.001-share step. A shared BUY may include discretionary cash. Reject split ranks, same-ticker round trips, orphan sales and unfunded swaps. No replacement is required for a qualifying zero-target exit.

Apply [wash checks](../02_technical_specification.md#7-wash-sale-implementation-domainwashpy-serviceswash_salespy) during screening and validation. Screened but unsold lots and review-only gaps do not exclude a BUY.

### Sizing and repair

Decision variables: $s_l \in [0, \text{remaining}_l]$ (shares sold from lot $l$), $b_i \ge 0$ (shares bought of allowed security $i$), no short positions. Post-trade shares $q'_i = q_i - \sum_{l \in \text{lots}(i)} s_l + b_i$.

Use the [shared tax model](../02_technical_specification.md#62-exact-irs-stlt-tax-netting) to enumerate affine regions by sign, cross-netting, deduction and retained-loss breakpoints. Solve convex subproblems with CVXPY and OSQP, with CLARABEL fallback. The search limits harvest variants and repair attempts; it does not enumerate all lot sets or quantities.

Round each continuous SELL proposal independently to the nearest **0.001 share** (ties to even) using exact arithmetic, capped at the frozen remaining balance. Prefer exact full exits over otherwise equivalent partial sales. Preserve mandatory full wash clearances. Omit zeros and empty orders or groups; sum the surviving allocations exactly by ticker. Fund BUYs from actual proceeds and available balances on the **0.001-share** grid.

Rebuild and validate the basket after each change. Try local grid repairs (for example, trim a marginal gain lot or reconcile cash on the two share grids) before coarse scaling. For partial stock sales with the same ticker, term and exact per-share gain, compare an alternative that concentrates the sale into fewer lots while respecting selected-lot minimums. All alternatives, scaled proposals and group recalculations use the same grids. Reject off-grid allocations independently, even when their sum is on-grid. Rank only validated baskets. Rounding may change the tax region. Neither floating tolerance nor a solver objective can waive an exact check.

## Validate hard limits

Recompute with `evaluate_portfolio` and `app.optimizer.validation`, never the worker's totals. Recheck marks, basis, lot identity, remaining shares, permissions, replacement value, wash evidence, rank, funding and review size. Derive notices only from included actions.

### Allocation and funding

For each sleeve $s$ with target $w_s^*$, drift band $\pm \delta_s$, and current weight $w_s^{\text{cur}}$ (over total economic portfolio including cash):

- **Hard non-worsening bound:** $w_s^{\text{post}} \in [\min(w_s^{\text{cur}}, w_s^* - \delta_s),\; \max(w_s^{\text{cur}}, w_s^* + \delta_s)]$.
- **Remaining band gap:** the positive part of the absolute distance from target minus the band width. A sleeve inside its band contributes zero.

Check both account cash and settled buying power after every ordered prefix. Count each sale once. Reserve replacements before pooling cash and DI proceeds. Report net US transfers and the dollar shortfall to band at the stated denominator; an actual deposit changes that denominator.

**20 orders** counts distinct consolidated legs including required purchases. **Full portfolio** removes the order cap. Neither imposes a separate ticker or lot cap. Re-optimize for the requested mode; never truncate a larger solution.

### Tax and gain ceilings

Apply each limit independently on fresh runs, comparisons and selections. For each shared limit use the tighter non-null opening or current ceiling. Two blanks mean uncapped; zero binds.

| Check | Calculation |
| --- | --- |
| Gross gains | Sum positive realized lot gains without offsets. Enforce the current basket cap and, for shared cap G, remaining room `max(0, G − counted positive gains)`. |
| Opening tax | Evaluate the locked opening facts to obtain `To`. |
| Counted tax | Add counted signed short- and long-term estimates to the opening facts and evaluate again to obtain `Tc`. |
| Proposed tax | Include the proposed basket as well to obtain `Tp`. Enforce the current basket ceiling on `Tp − Tc` and the shared ceiling on `Tp − To`. |

Use carryforwards and the deduction once per evaluation, not once per batch. Never add independent runs' tax estimates. Prior savings do not expand per-basket permission. Report overages and unavailable values. Counted estimates are not actual fills or changes to YTD facts.

## Measure stock exposure

At frozen marks, let `D0` and `D1` be the pre/post value of individual DI equities. Report `D0 − D1`, the fraction `(D0 − D1) / D0` when positive opening value exists, dollars remaining and complete name exits. Distinguish a known empty book from missing evidence. Neither completion funds nor cash enter the direct numerator. Show net movement into/out of the US sleeve separately.

With positive direct value `D` in the state being evaluated, compute signed gaps in percentage points:

```text
ticker gap[i] = 100 × (direct dollars[i] / D − published IVV weight[i])
sector gap[s] = 100 × (classified direct dollars[s] / D − published IVV sector weight[s])
```

Use distinct ticker keys from the union of the direct book and published IVV weights. An unmatched direct name has no weight in the observed reference; keep its dollars in `D`, disclose unknown sector value and label the comparison partial. Do not require a direct match for unheld constituents. No known sector data means no sector comparison. If `D = 0`, report completion instead of a gap. Funds and cash never enter these calculations.

Use unambiguous IVV sector labels only. Do not renormalize missing weights. Warn for each gap where `abs(post) > max(abs(opening), threshold)` using the frozen [warning thresholds](functional_specification.md#reading-ivv-gaps). Report the largest signed gaps and evaluate the actual rounded basket. No active-share or concentration veto applies.

## Ranking valid baskets

Compare `outcome_key` in [validation.py](../../backend/app/optimizer/validation.py) from top to bottom. **Only a tie advances to the next criterion.** Use exact quantities and values, not rounded display amounts.

| Priority | Prefer |
| --- | --- |
| 1 | Smaller sum of remaining band gaps across sleeves |
| 2 | More direct-stock dollars retired |
| 3 | Lower incremental modeled tax |
| 4 | Lower gross gains |
| 5 | Smaller largest absolute post-trade ticker gap versus IVV when retiring stock with a comparison available |
| 6 | Smaller sum of squared allocation deviations from sleeve targets |
| 7–9 | Fewer consolidated orders, then fewer sold lots, then fewer partial lot sales |

The ticker term contributes zero without a proposed comparison or retirement; this does not establish perfect alignment. Sector gaps inform screening and warnings. The scalar diagnostic objective is **not** the comparison key.

Use this same order to select the strongest valid no-gain baseline, including the funded alternative on fresh runs. Before accepting any gains, enforce the [additional retirement test](functional_specification.md#when-is-a-stock-gain-worthwhile) at exact frozen marks. Missing baseline evidence disqualifies gains. Return no trade when no permitted candidate improves on it.

## Selection and publication

- **Selection:** Require exact equality with the SELL-lot set owned by the selected groups. An explicit empty set requests no sales. Recompute BUYs, funding links, exposures, marginal tax and clearances. Do not fetch quotes, substitute lots, toggle independent BUYs or retry as a fresh run.
- **Coverage:** Finish finite scheduled work, not a timed loop. Report skipped alternatives, quantity limits, stop reason and validation. Optional omissions may leave an eligible partial fresh result only if all mandatory comparisons are present. Distinguish no improvement, inconclusive work and proven infeasibility.
- **Supervision:** Use isolated processes, bounded concurrency and stage progress. No application deadline, elapsed-time tracking, client cutoff or sentinel timeout. Leave the OSQP vendor default untouched. Cancellation, failure, shutdown or supersession must stop and reap native work, not merely cancel an await.
- **Publication:** Workers never persist results. Check ownership and cancellation atomically at commit, with currentness for fresh or in-place work and a source basket revision check for a separate saved version. Preserve the prior confirmed basket on failure. See the [operation lifecycle](../02_technical_specification.md#8-backend-api-contracts).
