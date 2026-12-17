# t-0208 research: should qualified losses earn a separate preference?

> **Historical research:** The owner subsequently retained the baseline rules in Backlog `d-0062` and accepted measured revision `adea056` in [t-0217](optimizer_baseline_t0217.md). Approval-pending and Draft instructions below describe the original research stage. Current scope and readiness are governed by `m-019`/`t-0194`; no production search change is authorized by this brief.

**Recommendation: retain the current objective for the `m-018` baseline.** Keep both TLH screening thresholds, exact modeled tax (including the existing limited carryforward credit), cleanup and drift. Do not give a loss a bonus simply because it qualifies. Past the ordinary deduction but below the retained-loss target, the current model already values incremental losses; at or beyond the target, paying for additional losses would undo the anti-churn policy. If a synthetic basket is valid and improves the accepted score but production misses it, that is evidence for a search assessment, not for changing the score.

This is a recommendation, not owner approval. Snapshot: `optimizer-baseline-improvements`, `c804679ce7b9021566814e2df603f842c948dbd1`. Authority: [Functional §§1–4, 6–7](01_functional_specification.md), [Technical §§4.4, 6–7](02_technical_specification.md), and Backlog `d-0002`, `d-0019` (surviving financial rules), `d-0004`, `d-0020`, `d-0052`, `d-0054`, `d-0056`, `d-0057`, `d-0060`, `d-0061`. No live inputs, network, multi-year model, or execution changes.

## What the current objective does

- **Three different saturation points/conditions:** First offset the modeled ST/LT gains, then apply up to $3,000 of modeled ordinary-income deduction. Incremental residual net losses past that deduction can still earn the model's fixed `0.50 × LT rate` up to the retained net loss target. Once that credit is exhausted, more net loss earns no incremental tax credit. At the default $3,000 target there is no discounted band. If a target is below $3,000 it does not shrink the ordinary deduction; if the LT rate is zero the discounted band produces no tax credit even with headroom. This is a point-in-time model, not an estimate of when carryforwards will be used. The target caps this credit, **not** the realized loss admissible in a basket.
- **Eligibility ≠ value.** [Screening](../backend/app/optimizer/core.py#L558) tests the **full remaining lot** using exact loss dollars and `100 × loss / sale market value` (not a rounded UI percent or basis denominator). Negative sign and both enabled inclusive thresholds are required for the TLH category; each zero disables only its own test. A below-threshold lot can still qualify through cleanup or allocation exit. The current test is not a minimum realized loss on a partial SELL. [Exact validation](../backend/app/optimizer/validation.py#L601) evaluates actual lot quantities, including all realized losses however admitted; it does not reapply the shortlist thresholds as hard feasibility or tax gates. An independent cleanup/drift reason can waive the ETF harvest replacement requirement, but never waives wash checks or BUY rank.
- **Four terms, not a fifth TLH reward.** The screen ranks by standalone full-lot modeled tax delta, drift/mix proxies and cleanup credit. The region model uses the same tax function with affine pieces and relaxation proxies for cleanup/mix. After repair, the [owner validator](../backend/app/optimizer/validation.py#L517) scores exact frozen-basket results with normalized weights: band slack + squared sleeve/within-US mix drift + incremental modeled tax cost divided by starting portfolio value − count-based cleanup reward. Reported tax benefit is the negative of the exact modeled tax delta (the [tax function](../backend/app/domain/tax.py#L234) includes limited discounted credit); it is not the objective or its “tax-weighted” term. Incomplete tax stays unavailable, not a reported $0. For a feasible no-trade baseline the [production comparison](../backend/app/optimizer/core.py#L2865) requires material objective improvement (the current exact comparison uses a `1e-10` score margin); qualification alone cannot turn a tie into an improvement.

## Demonstrated: matched baskets on identical inputs

One deterministic synthetic portfolio: **$20,000** ($16,000 US, $4,000 cash), US/cash targets 90/10 with ±10 pp bands; 100% within-US ETF target. Weights band/alloc/tax/cleanup **0/.495/.495/.01** (band hard bounds still apply). All marks are $100. Three positions/six lots, no recent conflicts and fully verified 30-day window; proposed date 2026-11-13. `NEWETF` ranks first and is already held; `HELDETF` ranks second. Tax rates ST/LT 30%/15%, no carryforwards, retained target $4,000, gross gain budget and max incremental tax cost both $0, caps 1 SELL ticker / 2 SELL lots / 2 orders. These are controls, not proposed defaults.

Each row is one **alternative basket** (not cumulative, not all baskets), tested as fixed exact legs including no trade under each frozen tax profile. All 18 were accepted by the exact validator. Each ETF swap below sells a full `HELDETF` lot and buys the same number of `NEWETF` shares; both legs and replacement rank are valid. `P` and `U` are scoring controls, **not** TLH choices available to this in-band production screen at 3%/$100.

| Basket | Exact action / realized ST P&L | Pass 3%? | Pass $100? | Benefit if baseline net ST is $0 | Benefit at −$3,500 | Benefit at −$4,000 | Objective improvement at −$4,000 (higher better) |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: |
| N, no trade | None | — | — | $0 | $0 | $0 | 0 |
| H, qualified harvest | Swap 40 shares; −$200 / $4,000 notional | Yes, 5% | Yes | $60 | $15 | $0 | +0.0011111 |
| P, percentage miss | Swap 50 shares; −$120 / $5,000 | **No, 2.4%** | Yes | $36 | $9 | $0 | +0.0011111 |
| U, dollar miss | Swap 10 shares; −$80 / $1,000 | Yes, 8% | **No** | $24 | $6 | $0 | +0.0011111 |
| C, DI cleanup | Sell 10 stock shares, buy 10 preferred ETF; −$20 / $1,000 | **No, 2%** | **No** | $6 | $1.50 | $0 | +0.0041558 |
| D, drift | Buy 10 preferred ETF shares using cash; $0 | — | — | $0 | $0 | $0 | +0.0076458 |

At saturation `H/P/U` all leave sleeve and US-mix weights unchanged. Their positive score is **cleanup**, not tax or a TLH bonus: the current portfolio evaluator removes the fully sold lot from the count and does not add a tax lot for the planning BUY. That is an observed convention, not a prediction of post-fill broker lot counts. `C` removes a position and a lot and takes within-US ETF allocation from 93.75% to 100%; sleeve drift remains 10 pp. `D` uses $1,000 existing cash, taking max sleeve drift from 10 to 5 pp and within-US ETF allocation to 16/17 (about 94.12%); no lots or positions are closed. Thus `D > C > H` among these qualified alternatives with these weights at saturation. With tax as the **only** weighted term, the worker returned `no_trade` at −$4,000 in all four threshold configurations below. This shows a flat-tax scenario, not a conclusion that all saturated harvests return no trade.

**Eligibility controls.** Fresh worker diagnostics counted ETF TLH-qualified lots **1 / 2 / 2 / 3** for `(3,100) / (0,100) / (3,0) / (0,0)`. C qualified for cleanup in all four. Exact source identifies which gate fails for each lot; counts are pre-shortlist, not assertions about final selection. In a separate drift control (same securities/lots, cash $0, ±5 pp bands, baseline ST $0), selling **U** with **no BUY** was exact-valid and improved the objective: cash 0% → 6.25%, US 100% → 93.75%, modeled benefit $24. U still fails the dollar threshold but is an independent allocation exit from an overweight sleeve. None of this implies an unpaired in-band ETF harvest is acceptable.

**Zero-rate control.** At −$3,500 with LT rate set to zero, H/P/U all retain headroom, have zero incremental modeled benefit and tie at +0.0011111. A within-target tie-break would rank H over P/U on this forced slate but would still not outrank C or D. P/U remain screened out for TLH under both enabled thresholds; this control shows the distinction between qualification and measured benefit, not a current search miss.

## Analytical counterfactuals (same legs, not implemented or solved)

Let `J` be the exact current objective (lower is better), `V` the frozen account value, `N0/N1 = max(0, -(S+L))` before/after, and `K` the retained target. Let `Q` be exact loss USD actually realized from lots that pass both full-lot screen thresholds. Only qualifying, otherwise-valid economic reasons count: e.g., for an ETF credited as a harvest require the appropriate positive preferred replacement; don't turn an independent unpaired allocation exit into harvest credit. Missing tax-profile inputs must not be interpreted as evidence of saturation or as tax savings.

| Option | Rule and consequence |
| --- | --- |
| **Keep current (recommended)** | No separate preference. At −$3,500 H already receives $15 of modeled carryforward credit (score improvement 0.0014824); at −$4,000 the credit is $0 and H improves only on cleanup. Preserves materiality, anti-churn and no new policy choice besides accepting the current behavior. Trade-off: at the cap the investor's subjective preference for collecting additional losses does not affect ranking. |
| **Literal current-year-only comparator** | Analytically remove the discounted carryforward component of the tax term for scoring; this is **not** what runs today. At −$3,500 H drops to 0.0011111 (and ties P/U on score), C drops to 0.0041558, D is unchanged. At −$4,000 nothing changes; at baseline $0 the example trades still earn their ordinary benefit. This leaves no incentive for retained losses short of K once the deduction is used, unlike current policy. No change to exact tax reporting is implied by this analytical re-score. |
| **Tie-break only, within target** | Consider retained qualified loss only among equal primary scores of already-improving feasible baskets. For illustration use exact `R = min(Q, max(0, min(N1,K) − max(N0,3000)))` in loss USD. Exact equality, not rounding; preserve the existing win-over-no-trade margin, so an otherwise neutral trade won't be created. H leads P/U among equal primary-score improving swaps only if R is positive (e.g. under the current-year-only comparator at −$3,500); it has zero R at −$4,000. No demonstrated gain over current ranking of the production-eligible alternatives in this fixture. |
| **Weighted within-target preference** | Illustrative primary score `J − λ × R/V`, `λ` dimensionless. At −$3,500 H has R=$200; P, U, C and D have R=$0. With λ=0.5, H improves by 0.0064824, overtakes cleanup C (0.0041929), but not drift D (0.0076458); with λ=1, H improves by 0.0114824 and wins this slate. Reported benefit remains **$15**. At −$4,000 the bounded rule changes nothing. At −$3,900 with H, only $100 counts inside K. This stacks a behavioral reward on a region the model already credits, and its strength is a business choice, not a tax rate. |
| **Bonus beyond target** | A raw `λ × Q/V` credit would prefer H even at −$4,000: λ=1 gives H 0.0111111 versus D 0.0076458 despite $0 additional modeled benefit. Can consume a scarce lot/order slot and yield recurring loss swaps at the target. Not recommended; would need explicit approval of a separate cap, displacement tolerance and economic intent, and reconciliation with Technical §6.2's anti-churn rule. |

The illustrative R is a basket-level incremental **net** measure capped by threshold-qualified gross loss; it does not promise that a particular lot will carry forward or give bonus credit to loss dollars absorbed by same-basket gains. It rewards only headroom past the ordinary deduction, not a projected future payoff. On partial SELLs it measures realized dollars rather than the full lot substitute. Requiring that the *executed quantity* itself pass the $ threshold would be a **new** materiality rule; neither that nor a minimum notional belongs in an unapproved scoring change.

## Decision and comparison gate

1. **For `t-0209`:** Recommend an explicit no-change disposition and focused verification rather than implementing a bonus. If the owner wants a change, ask for (a) the priority (tie-break or primary) and score scale/cap, (b) treatment once current-year savings and/or K is exhausted, (c) qualification on full-lot or realized quantities and treatment of dual-intent/required replacement lots, and (d) the maximum acceptable displacement of drift repair or cleanup. Approve a separate bounded implementation only after the owner records the rule, units and materiality and reconciles both specs. Keep the report `−ΔT`, exact netting, gain/tax caps and incomplete-tax handling separate. Screening uses a standalone lot proxy; a capped basket measure depends on other realized lots. A solver implementation would have to account for the breakpoints or prove the surrogate and final exact ordering consistent (including repair and group priority). Appending a term only at publication or bolting on a pairing search won't meet the brief. New settings, lifecycle changes, or broader modeling/solver work need separate scope.
2. **Compare on matched baskets before comparing search.** Freeze date, generation, lot IDs/marks, basis, wash coverage/assumptions, policy and limits. Use the *same exact legs and independently revalidated feasibility* for current and alternate scoring, including no trade and feasible off-shortlist witnesses. Report signed modeled tax deltas separately from any preference, weighted exact components and improvement over no trade, realized and qualifying loss USD, target headroom, post-trade sleeve drift/US mix, count changes, cash, lot/ticker/order use and sizing. Compare ties and rank reversals; record what the preferred alternative gives up. A defensible success criterion is a reproducible owner-desired improvement or tie-break **on the matched feasible slate** with unchanged hard constraints and reported tax, no bonus for nonqualifying losses or above the agreed cap, and no drift/cleanup displacement outside explicitly approved tolerances. No threshold calibration or economic generalization from this fixture.
3. **Then separate ranking from discovery.** On later representative cases compare the production candidate and exact revalidations on the frozen union of candidate baskets. Distinguish absent/blocked legs, shortlisted but not selected, quantity repair, and lower exact score. Apply [the quality protocol](optimizer_quality_protocol.md): explicit bounded domains/checksums, assignment/canonical/feasible counts, complete vs. best-known cases, comparable denominators only; a matched finite slate is not an optimum and the legacy whole-share reference is not exhaustive for fractional SELLs/BUYs. Use status, incomplete regions/variants and elapsed/timeout distributions only in authorized serial measurement. These runs were functional only, not a quality or latency benchmark.
4. **Adjacent decisions are independent.** `t-0212/t-0215`: today's gross positive-lot cap is not the tax model; offsetting losses do not buy gain-budget capacity. If net budgeting is separately approved, use additional matched gain/loss baskets and re-freeze semantics rather than attributing effects to TLH. `t-0210/t-0211`: keep required positive replacement vs. incidental tiny BUY distinct; a preference cannot permit deleting a required leg, falling through saved rank, or introducing a SELL floor. Vary caps/wash eligibility in the baseline corpus; a verified history date gap is review-only, not clearance or a ranking fallback (`d-0057`). `t-0195`–`t-0197` concern rank, exact marks/drift reserve and snap correctness, not permission to reprice harvesting. `t-0207` studies paired DI transitions offline only, not a dependency of `t-0209`.
5. **`t-0217` is the freeze/acceptance gate, not provided by this brief.** Record the eventual owner TLH decision ID or accepted no-change disposition with the other baseline decisions before freezing the clean integrated revision and corpus (`t-0216`); keep previous results separately and recompute comparable baselines if policy changes. `m-019/t-0194` stays Draft until the integrated baseline is accepted. Under `d-0056/d-0060/d-0061`, retain the current shortlist, bounded harvest variants and shared 10s deadline for baseline; broader pairing, in-band ETF harvest discovery, shortlist breadth, fallback or cap changes are offline search questions, not authorized production changes. Preserve exact fractional quantities, explicit subset semantics, single-account/no broker writes, and honest incomplete results.

## Reproduction

Python 3.14.10, using the installed backend dependencies and this checkout as the import root. From `backend/`, run the Python block with `uv run --offline --no-sync python` in an already synced backend environment (e.g. paste into a temporary script and run with `PYTHONPATH=.`). This probe reuses only the existing synthetic input factory. The exact objective is printed as a rational; improvements in the table are rounded for display.

```python
from dataclasses import replace
from decimal import Decimal as D
from time import monotonic

from app.domain.allocation import AllowedSecurity, SecurityIdentity
from app.domain.portfolio_accounting import ConsolidatedLeg, LotAllocation
from app.optimizer.core import OptimizerRequest, optimize_worker
from app.optimizer.validation import validate_candidate
from tests.optimizer_test_support import _inputs

base = _inputs()
stock, = base.positions
stock_lot, = base.lots
_, quote = base.quotes
held = "HELDETF"
etf = "NEWETF"
etf_assignment = replace(stock.assignment, us_bucket="etf")
lots = (
    replace(stock_lot, broker_lot_id="clean", adjusted_unit_basis_usd=D(102)),
    *(replace(stock_lot, ticker=held, broker_lot_id=name, shares=D(n),
              broker_total_cost_usd=D(100 * n + loss))
      for name, n, loss in [("H", 40, 200), ("P", 50, 120), ("U", 10, 80), ("base", 30, 0)]),
    replace(stock_lot, ticker=etf, broker_lot_id="already-held",
            shares=D(20), adjusted_unit_basis_usd=D(100)),
)
inputs = replace(
    base,
    account=replace(base.account, cash_usd=D(4000), settled_buying_power_usd=D(4000)),
    positions=(stock, *(replace(stock, ticker=t, asset_type="ETF", shares=D(n),
                                market_value_usd=D(100 * n), assignment=etf_assignment)
                        for t, n in [(held, 130), (etf, 20)])),
    lots=lots,
    securities=(*base.securities, replace(base.securities[1],
                                          identity=SecurityIdentity(held, "ETF"))),
    quotes=(*base.quotes, replace(quote, ticker=held)),
    policy=replace(
        base.policy,
        allocation=replace(base.policy.allocation, us_etf_target_pct=D(100),
                           allowed_securities=(*base.policy.allocation.allowed_securities,
                                               AllowedSecurity(held, "equity", 1))),
        settings=replace(base.policy.settings, target_retained_net_loss_usd=D(4000),
                         min_tlh_loss_pct=D(3), min_tlh_loss_usd=D(100),
                         objective_allocation_weight=D(".495"), objective_cleanup_weight=D(".01"),
                         objective_tax_weight=D(".495")),
    ),
)

def buy(n, depends=()):
    return ConsolidatedLeg("buy", "BUY", etf, D(n), D(100), depends_on_leg_ids=depends, sequence=1)

def swap(name, n, ticker=held):
    return (
        ConsolidatedLeg("sell", "SELL", ticker, D(n), D(100), (LotAllocation(name, D(n)),)),
        buy(n, ("sell",)),
    )

baskets = {
    "N": (), "H": swap("H", 40), "P": swap("P", 50), "U": swap("U", 10),
    "C": swap("clean", 10, stock.ticker), "D": (buy(10),),
}
for ytd, credits in (
    (0, (0, 60, 36, 24, 6, 0)),
    (-3500, (0, 15, 9, 6, D('1.50'), 0)),
    (-4000, (0, 0, 0, 0, 0, 0)),
):
    frozen = replace(inputs, policy=replace(
        inputs.policy, settings=replace(inputs.policy.settings, ytd_realized_st_usd=D(ytd))))
    baseline = validate_candidate(frozen, ())
    for (label, legs), benefit in zip(baskets.items(), credits, strict=True):
        result = validate_candidate(frozen, legs)
        assert result.accepted, (label, result.reasons)
        assert result.estimated_tax_benefit_usd == benefit
        j = result.objective_value_exact
        improvement = baseline.objective_value_exact - j
        print(ytd, label, result.evaluation.realized_st_usd, benefit, j,
              float(improvement))

zero_rate = replace(inputs, policy=replace(inputs.policy, settings=replace(
    inputs.policy.settings, ytd_realized_st_usd=D(-3500), long_term_tax_rate=D(0))))
flat = {name: validate_candidate(zero_rate, legs) for name, legs in baskets.items()}
assert all(result.accepted and result.estimated_tax_benefit_usd == 0 for result in flat.values())
score = {name: result.objective_value_exact for name, result in flat.items()}
assert score["D"] < score["C"] < score["H"] == score["P"] == score["U"] < score["N"]
print("zero LT rate", score)

for pct, usd, count in [(3, 100, 1), (0, 100, 2), (3, 0, 2), (0, 0, 3)]:
    settings = replace(inputs.policy.settings, ytd_realized_st_usd=D(-4000),
                       min_tlh_loss_pct=D(pct), min_tlh_loss_usd=D(usd),
                       objective_tax_weight=D(1), objective_cleanup_weight=D(0),
                       objective_allocation_weight=D(0))
    frozen = replace(inputs, policy=replace(inputs.policy, settings=settings))
    result = optimize_worker(OptimizerRequest(frozen), monotonic() + 10)
    rows = result.metadata.decision_diagnostics["screening"]
    qualified = {r["type"]: r["lots"] for r in rows["counts"]
                 if r["stage"] == "qualified" and r["side"] == "SELL" and r["type"]}
    assert qualified["etf_tlh"] == count
    assert qualified["gain_aware_stock_cleanup"] == 1
    assert result.status == "no_trade" and not result.legs
    print("thresholds", pct, usd, qualified, result.status)

# Change only cash/bands to make the loss fund's sleeve out of band; no BUY.
out = replace(
    inputs,
    account=replace(inputs.account, cash_usd=D(0), settled_buying_power_usd=D(0)),
    policy=replace(inputs.policy, allocation=replace(
        inputs.policy.allocation,
        sleeves=tuple(replace(row, drift_band_pp=D(5)) for row in inputs.policy.allocation.sleeves),
    )),
)
u_sale = validate_candidate(out, baskets["U"][:1])
assert u_sale.accepted, u_sale.reasons
assert u_sale.objective_value_exact < validate_candidate(out, ()).objective_value_exact
assert u_sale.estimated_tax_benefit_usd == 24
print("out-of-band U", u_sale.estimated_tax_benefit_usd, u_sale.objective_value_exact)
```

Also ran the existing focused core checks: `python -m pytest -q -p no:cacheprovider tests/test_optimizer_core.py -k 'joint_loss_harvest_is_independently_validated_and_prioritized or worker_excludes_immaterial_etf_loss_from_cleanup or direct_index_etf_cleanup_loss_needs_no_harvest_replacement'` — **3 passed, 108 deselected**. No independent financial model, production scoring prototype, broad suite, live integration, or performance comparison was run.
