# Gain-budget semantics — t-0212 decision brief

> **Historical research:** The owner subsequently retained the baseline rules in Backlog `d-0062` and accepted measured revision `adea056` in [t-0217](optimizer_baseline_t0217.md). Approval-pending and Draft instructions below describe the original research stage. Current scope and readiness are governed by `m-019`/`t-0194`; no production search change is authorized by this brief.

**Recommendation, not an approval:** Retain the gross positive-lot cap for the `m-018` baseline. Make explicit that `$0` means **no appreciated-lot sales**, not “no net taxable gain” or “no extra estimated tax.” If the owner wants to permit offset-funded cleanup, review a separate, explicitly named same-basket net rule first. Do not silently reinterpret saved values, including `$0`.

## Baseline and authority

Reviewed `optimizer-baseline-improvements` at `c804679ce7b9021566814e2df603f842c948dbd1`. Functional §§2.2 and 4.1 and surviving `d-0019` define the cap on appreciated sales (`0` blocks them, positive caps USD gain, `null` is uncapped). Functional §1(3) is less precise: “when losses offset gains or configured gain/tax budgets allow them” can be read as making offsets an alternative to the hard gate. The baseline applies both configured limits independently. Clarify §1(3), §2.2, and Technical §§6.1–6.3 together: losses may reduce **estimated tax** on a basket that already satisfies the gross gain cap; losses do not replenish that cap. The current technical netting math and `d-0002` govern estimated tax, not gain-budget usage. `d-0020` superseded separate ST/LT gain limits; do not reintroduce them through this review.

For lot `l`, `g_l` is frozen-mark proceeds less exact sale-quantity-proportional adjusted basis. Use the frozen date and lot acquisition date for ST/LT. Gross usage is `G = Σ max(0, g_l)` over sold lots, across all terms and tickers. A negative lot cannot cancel a positive lot, even inside the same consolidated SELL. `$0` blocks any positive quantity of a positive-gain lot, and a positive cap is inclusive (`G ≤ cap`). Positive-cap feasibility can admit a partial sale even when a full lot exceeds the cap; it does not guarantee that the screen picks the lot or that any permitted sale improves the objective. Blank/`null` removes just this hard gain bound. YTD realized P/L, carryforwards and tax rates do not change `G`. The gain cap is per recommended basket, not an annual running allowance.

**Source-verified baseline behavior:** `backend/app/optimizer/core.py` (`_screen`, `_model_region`) gates positive-gain candidates at zero, then bounds the sum of positive modeled lot contributions per region regardless of the internal `net_*_gain_budget` names. It separately models signed ST and LT P/L and, where verifiable, the tax-cost cap. `backend/app/optimizer/validation.py` (`_cash_and_limits`, `validate_candidate`) recomputes the lot sum from exact accounting effects; it rejects `gain_budget_usd_exceeded` without a tax offset exception. Quantity repair calls this validator on actual resulting legs; `backend/app/services/optimizer_service.py` (`run_validated_candidate`) also independently validates before publication for fresh solves and authorized group selections. Incomplete rates are an **independent** guard: positive-gain lots are excluded and rejected even with an uncapped budget; if a tax-cost cap is set, a nonempty basket with unverifiable tax cost is rejected. Missing rates do not imply zero cost. This is more specific than Technical §6.2's description of null benefit and continuing gain-cap enforcement; include the independent guard in any clarification. The policy editor describes the appreciated-lot gate; `frontend/src/components/ReviewTradesModal.vue` and `frontend/src/pages/recommendations-state.ts` display gross selected positive-lot P/L against the frozen cap, not signed ST/LT or tax dollars. Display precision is not authoritative feasibility.

## Options and exact synthetic comparisons

1. **Gross positive lots (current):** Direct control over how much appreciation is realized. A zero cap retains its strong meaning; reducing a basket's sold lots at unchanged quantities cannot increase gross usage. It can prevent useful cleanup when losses would fully offset a gain, including an appreciated recent-acquisition lot needed to clear a same-ticker loss sale. The owner can already allow a limited amount of gross realization with a positive cap and separately constrain the estimated tax cost.
2. **Same-basket net gain (counterfactual):** `N = max(0, ΔS + ΔL)`, with `ΔS`, `ΔL` the signed basket P/L. Offset within term, then cross-net losses against opposite-term gains; the surviving term still matters for tax. This lets an *included* loss finance appreciation, not an unsold opportunity or previously realized loss. It may create dependency on keeping the offset SELL in the batch, make some deselections or partial fills exceed the intended budget, and encourage loss sales to fund cleanup even when the exact objective values the loss little. Another possible rule counts `max(0, ΔS) + max(0, ΔL)` (same-term offsets only); it gives no cross-term budget credit. Neither variant is current policy or a tax estimate.
3. **Profile-aware net gain (one counterfactual definition):** Let `A = S₀ + L₀` with YTD realized amounts minus carryforwards by term. Use `P = max(0, max(0, A + ΔS + ΔL) − max(0, A))`. This caps the **increase** in positive modeled year-to-date net capital gain, not the absolute post-trade gain (which could reject no-trade due to already realized gains). It lets the frozen profile's loss balance fund appreciation and makes the same basket's usage depend on that profile. This is not a claim about tax due, future carryforward value, or what other accounts did. An explicit alternative is no gain bound plus the existing tax-cost cap; that controls a different risk and can allow sales that use up losses. No ST/LT subcaps, schema changes, or new settings are assumed.

**Tax dollars are separate.** With complete rates the app computes `ΔT = T(S₀+ΔS,L₀+ΔL) − T(S₀,L₀)` using the specified ST/LT, ordinary-deduction and retained-loss regions. Estimated benefit is `−ΔT`, with a negative value indicating cost, not a loss-harvesting preference. A `$0` incremental tax-cost limit rejects positive `ΔT` even with uncapped realized gains; neither a zero net gain nor a zero profile gain increment guarantees zero tax cost. Conversely, a large loss balance past the modeled valuation range can make `ΔT = 0` even while the sale consumes loss dollars. No multi-year inference follows.

All amounts below are USD. Two exact one-share allocations from different five-share equity lots of one ticker, at `$100` per share, consolidate into one SELL; basis per sold share is `$100 − g_l`. No BUY, fees or wash conflicts, verified frozen wash coverage, ST/LT lots held 100/500 days, rates 30%/15%, retained-loss target `$3,000`, other profile entries zero. Drift, cash and batch limits permit the proposed SELL. These are feasibility checks for specified baskets, **not** predictions of what production search will choose or of how common the cases are.

| Case | Basket signed ST / LT | Profile input | Gross `G` | Basket `N` | Profile `P` | Modeled `ΔT` |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| A. Opposite-term loss more than offsets | +60 / −80 | — | 60 | 0 | 0 | −6 |
| B. Surviving ST gain | +60 / −20 | — | 60 | 40 | 40 | +12 |
| C. Same residual as B, but LT | −20 / +60 | — | 60 | 40 | 40 | +6 |
| D. B with saturated carryforward | +60 / −20 | LT carryforward 5,000 | 60 | 40 | 0 | 0 |
| E. B consumes modeled deduction | +60 / −20 | LT carryforward 100 | 60 | 40 | 0 | +12 |
| F. Zero basket net, shifts gain character | +60 / −60 | YTD LT gain 100 | 60 | 0 | 0 | +9 |

With no tax-cost cap, the **executed gross validator** rejects all six at gain budgets `$0` and `$50`, and accepts all at `$60` (inclusive) and `null`. The **analytical net rules** would pass A and F at `$0` under `N`, and A, D, E and F under `P`; both would pass all six at `$50`, `$60` and `null`. Under the same-term-only variant, A would still use `$60`. In every regime an independent `$0` tax-cost cap excludes B, C, E and F; when uncapped on gains, A and D pass. For E, modeled tax value moves from −$30 to −$18; the residual remains a loss, but the modeled deduction shrinks. For F, the profile changes from ST/LT `(0,100)` to `(60,40)`; tax rises from `$15` to `$24` even though total gain is unchanged. In D the modeled loss falls from `$5,000` to `$4,960`, both beyond the deduction/valuation target; it is not a free resource merely because modeled cost is zero. B vs. C isolates term differences at equal gain-budget usage.

## Handoff and baseline boundary

- **Owner choice for the coordinator to record:** Keep gross (recommended), prefer explicitly defined same-basket netting, or prefer a specified profile-aware measure. For an offset rule, explicitly decide cross-term credit, `$0` intent, which offsets count (actual otherwise-admissible final loss quantities only, whether TLH-qualified or independent cleanup/drift), treatment of frozen profile and incomplete rates, and how to handle dependent gain/loss groups. Retaining gross trades flexibility for predictability. No decision ID or authorization exists from this review. Clarifying copy and definitions need not change financial behavior.
- **`t-0215` if unchanged:** Record the decision and no-change disposition; verify public behavior using existing focused checks and these matched mixed-lot examples. If an alternative is approved, reconcile both specs and settle compatibility before writing code: saved policy values retain their old meaning unless the owner explicitly approves conversion; existing runs must stay readable/exportable with their original rule. Agree whether a compatible run uses its frozen rule for subset selection or must be recreated; do not reprice historical budgets or silently re-solve them under new semantics. Review policy/API validation, frozen snapshots, displayed usage and labels (editor, overview, group/basket review, export), and reason/diagnostic wording. Prefer backend-authoritative metrics under a changed rule. No inferred migration or new policy selector.
- **An offset change is not just a solver-line edit.** For a finite nonnegative cap, `N ≤ cap` is the linear inequality `ΔS + ΔL ≤ cap`; `P ≤ cap` is `A + ΔS + ΔL ≤ max(0,A) + cap`. Neither needs new tax regions by itself. But gate-at-zero screening currently drops the gain before the solver sees a possible offset. A gain paired with a loss can be skipped by greedy ranking/capacity or by an individual-sale drift-reserve probe (`t-0196`); this is different from infeasibility of the matched basket. Evaluate wash-clearance bundles, actual-loss-triggered ETF rank, replacement buy slots, pruning diagnostics, exact post-repair feasibility, and tiny fractional sales/offset quantities (`t-0197`). Recompute on authorized fixed-lot or empty group subsets; do not introduce an omitted loss, trade on an unselected lot, or publish an infeasible selection. Rejection must leave the prior basket intact. Prove boundary behavior with exact owner validation, including quantities reduced by repair and loss dropped from an offset-dependent selection. A favorable matched-basket result is not evidence that search finds it.
- **Adjacent decisions stay independent.** `t-0208`/`t-0209` decide whether qualifying but tax-saturated losses deserve a *scoring* preference; a gain-offset rule affects *feasibility*. Do not count offset dollars or a TLH preference as additional tax savings. Preserve both TLH materiality thresholds and cleanup/drift eligibility (`d-0019`); do not require all offsets to come from TLH-qualified lots without a separate decision. `t-0210`/`t-0211` address avoidable tiny BUYs, not SELL offsets; smaller BUYs must not orphan genuine replacements or change the gain rule. Preserve exact partial lot shares and the BUY grid (`d-0052`), saved ETF rank/no fall-through (`d-0054`, `d-0056`, `t-0195`), and known wash blockers and group review notices (`d-0057`). An appreciated sale does not trigger wash BUY fallback; a potential but unsold loss does not either. An actual loss sale of the preferred ticker blocks its BUY—even if the consolidated SELL realizes a net gain.
- **`t-0216`/`t-0217` and `m-019`:** Under `d-0061`, carry the decision/no-change or explicitly approved deferral to the clean integrated baseline, including the precise rule and separate gross gains, signed ST/LT, realized losses and tax-cost measures. If economics change, preserve the old evidence, recompute a comparable baseline, and do not label a policy change a search improvement. If implementing offsets needs cross-layer redesign, decompose and get explicit baseline disposition; do not freeze disputed semantics. Preserve `t-0205`/`t-0206` evidence. Wider support selection and the FIRST/FIRSTALT gain-lot witness belong to `t-0194`/`t-0219` in Draft `m-019`, after owner acceptance of `t-0217` (`d-0060`, `d-0061`); keep no-change viable there. This review neither widens production search nor authorizes orders or live connections (`d-0004`).

## Reproduce the baseline checks

From `backend/`, run the focused existing tests (no benchmark):

```sh
uv run --no-sync pytest -q -p no:cacheprovider tests/test_optimizer_core.py \
  -k 'gain_budget or nonterminating_lot_gain_validation'
```

Run the following with `uv run --no-sync python` on stdin from `backend/`. It uses only repository synthetic fixture inputs and the public owner validator. Assertions check the complete reasons, not just the presence of a rejection. `N` and `P` in the table are arithmetic counterfactuals, not implemented validator behavior.

```python
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

from app.domain.portfolio_accounting import ConsolidatedLeg, LotAllocation
from app.optimizer.validation import validate_candidate
from tests.optimizer_test_support import _inputs

base = _inputs()
legs = (ConsolidatedLeg(
    "sell:AAPL", "SELL", "AAPL", D(2), D(100),
    (LotAllocation("synthetic-st", D(1)), LotAllocation("synthetic-lt", D(1))),
    (), 0, ("sale:AAPL",),
),)
cases = (
    ("A", 60, -80, 0, 0, -6),
    ("B", 60, -20, 0, 0, 12),
    ("C", -20, 60, 0, 0, 6),
    ("D", 60, -20, 5000, 0, 0),
    ("E", 60, -20, 100, 0, 12),
    ("F", 60, -60, 0, 100, 9),
)
checks = 0
for case, st, lt, cf, ytd, cost in cases:
    lots = tuple(
        replace(base.lots[0], broker_lot_id=f"synthetic-{term}", shares=D(5),
                acquired_date=base.proposed_trade_date - timedelta(days=days),
                adjusted_unit_basis_usd=D(100 - gain))
        for term, days, gain in (("st", 100, st), ("lt", 500, lt))
    )
    for cap in (D(0), D(50), D(60), None):
        for max_tax in (None, D(0)):
            settings = replace(
                base.policy.settings, gain_budget_usd=cap,
                max_incremental_tax_cost_usd=max_tax,
                lt_loss_carryforward_usd=D(cf), ytd_realized_lt_usd=D(ytd),
            )
            inputs = replace(base, policy=replace(base.policy, settings=settings), lots=lots)
            result = validate_candidate(inputs, legs)
            assert result.tax is not None, (case, result.reasons)
            assert (result.tax.realized_st_usd, result.tax.realized_lt_usd) == (st, lt)
            assert result.tax.incremental_tax_cost_usd == cost
            expected = set()
            if cap is not None and cap < 60:
                expected.add("gain_budget_usd_exceeded")
            if max_tax == 0 and cost > 0:
                expected.add("max_incremental_tax_cost_exceeded")
            assert set(result.reasons) == expected, (case, cap, max_tax, result.reasons)
            assert result.accepted == (not expected)
            checks += 1
print(f"{checks} exact synthetic validator checks passed")
```

**Observed:** 4 focused existing tests passed (107 deselected); all 48 synthetic validator checks passed. The linked worktree's `uv run --no-sync` lacked dependencies, so both checks used the registered checkout's existing `backend/.venv/bin/python -B` from this worktree's `backend/` (add `-m pytest` for the first command). No dependency sync or repository-wide checks were run.
This is deterministic, with no random seed. It does not measure timing, broaden a search universe, test a hypothetical solver, or establish production search completeness. Under `docs/optimizer_quality_protocol.md`, the shared validator is the production feasibility owner, not an independent proof of financial semantics; no reference optimum or quality comparison is claimed.
