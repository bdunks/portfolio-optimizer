# t-0210: When a small BUY matters

> **Historical research:** The owner subsequently retained the baseline rules in Backlog `d-0062` and accepted measured revision `adea056` in [t-0217](optimizer_baseline_t0217.md). Approval-pending and Draft instructions below describe the original research stage. Current scope and readiness are governed by `m-019`/`t-0194`; no production search change is authorized by this brief.

**Recommendation for owner disposition:** Keep the current BUY policy and search for the `m-018` baseline. Preserve the 0.01-share grid, saved ETF preference, and positive replacement for ETF tax-loss harvests ([Functional §§2.1, 3, 4.1](01_functional_specification.md), [Technical §6](02_technical_specification.md)). Record one known search limitation: repair can pass an incidental BUY that loses on the **existing exact score** to the same basket without it. Do not add a dollar floor or infer a new order cost from this evidence. No treatment has been approved by this research.

## Evidence on `c804679ce7b9021566814e2df603f842c948dbd1`

Six bounded, deterministic synthetic worker runs (two BUY sleeves, zero or one SELL lot, at most three orders) on `optimizer-baseline-improvements`. Fresh and selected/empty-subset solves used production worker entry points; every comparison was recomputed from the same frozen inputs with `validate_candidate`. The drop and reinvest comparisons are **executed validator counterfactuals**, not results of a patched worker, selectable BUY toggles, or a reference search. All six runs returned `ready` with complete tax-region search and explicitly **incomplete** quantity-grid search. No global optimum is claimed.

In the cash-only cases the portfolio is $10,000; targets are 90% main, 0.014% satellite and 9.986% cash. Both top-ranked ETFs cost exactly $100/share. Each sleeve also has a saved lower rank; the two BUYs are in **different** sleeves, not a split between ranks. The harvest case starts with $9,998.60 in cash plus one 0.014-share lot of the preferred satellite, worth $1.40, with $14 exact remaining basis. The in-band loss qualifies with the fixture's disabled TLH minimums (it would not meet the default $100 minimum), full verified wash history and no recent acquisitions. Selling it blocks its same-ticker BUY and selects the next saved satellite ETF. The other BUY remains the preferred main ETF. These are synthetic quote-backed inputs, not a simulation of live marks, execution, or broker costs. Trading cost is zero in the baseline model (`d-0019`); both cash measures start equal.

### Continuous quantity → repair → exact score

| Case | Winning raw solver quantities (shares, abbreviated) | Grid-normalized basket and repair |
| --- | --- | --- |
| B — beneficial optional, cleanup weight 0 | `NEWETF` 90.002511; `SATETF` 0.01593064 | Floor to 90 and 0.01; first exact validation accepted, unchanged |
| D — dominated optional, cleanup weight 0.000001 | `NEWETF` 90.002511; `SATETF` 0.01593064 | Same floor and first-attempt acceptance as B |
| C — B with total-order cap 1 instead of 2 | Only `NEWETF` 90.015008 | Floor to 90.01; first validation accepted |
| R/S — fresh / requested `sat-loss` | `SATETF` SELL 0.014000000000000004; `SATALT` BUY 0.014000000001818011; `NEWETF` BUY 89.99999999999815 | Clamp SELL to exact remainder 0.014; near-grid snap main to 90, floor satellite to 0.01; first validation accepted (same in both runs) |
| E — R's frozen inputs, explicitly empty SELL subset | `NEWETF` 90.01262060; `SATETF` 0.00000058035 | Floor main to 90.01 and satellite to zero; first validation accepted, no sale or replacement |

OSQP supplied the winning raw quantities. In B, a continuous allocation at the exact targets would spend $1.40 on the satellite (0.014 share); the recorded raw quantity is near this, not near zero. Flooring reduces it; repair does not create it. In E the sleeve is already at target, the raw satellite quantity is consistent with solver dust, and the grid removes it. In D the continuous cleanup surrogate rewards only fractional progress on screened SELLs; there are no SELLs, so it sees no cost for opening another position. Exact cleanup **does** penalize an additional position. That is an objective-surrogate/support gap, not an invalid BUY, cash failure, or incorrectly snapped SELL.

The relevant path in [`core.py`](../backend/app/optimizer/core.py) is `optimize_worker` / `resolve_subset` → `_optimize` → `_model_region` → `_decimal_solution` → `_repair_and_validate`. The first usable repaired candidate in each case passed at factor 1 with no corrective step; repair did not test deleting the satellite to improve an already-feasible basket. The region loop ranks exact accepted baskets against no trade with a small basket-level margin, not a per-order economic hurdle. [`validation.py`](../backend/app/optimizer/validation.py) checks actual rank, replacement, funding, tax, drift and order limits; its score includes squared allocation/mix drift, band slack, normalized incremental tax and actual position/lot cleanup. Continuous scores are not a substitute. The worker exposes `winning_region.solver_quantities` and `repair.before/steps/after`; `before` is already grid-normalized. The [t-0213 owner persistence path](optimizer_quality_protocol.md#inspecting-saved-decision-diagnostics-t-0213) adds `final_objective` and `final_capacity`; figures below come from standalone exact owner checks, not from SQLite saves of these six baskets.

### Matched basket comparisons

Drift is signed actual minus target in percentage points, ordered main / satellite / cash. Post-basket settled buying power equals the cash shown (under this model, with equal starting amounts and all SELLs before BUYs). Order use means consolidated legs. Lower exact score is better; score is unitless, **not** dollar value.

| Case / basket | Exact score | Cash | Drift (pp) | Orders used / cap |
| --- | ---: | ---: | --- | ---: |
| B native: 90 main + 0.01 satellite | `1/625000000` | $999 | 0 / −0.004 / +0.004 | 2/2 |
| B drop satellite, no resize | `49/2500000000` | $1,000 | 0 / −0.014 / +0.014 | 1/2 |
| B drop, put $1 into main; also C native under its tighter cap | `39/2500000000` | $999 | +0.010 / −0.014 / +0.004 | 1/2; C 1/1 |
| D native: same legs as B | `625499999/312500000000000` | $999 | 0 / −0.004 / +0.004 | 2/2 |
| D drop satellite, no resize | `1274499951/1250000000000000` | $1,000 | 0 / −0.014 / +0.014 | 1/2 |
| D drop, put $1 into main | `1269499961/1250000000000000` | $999 | +0.010 / −0.014 / +0.004 | 1/2 |
| R/S native: exact SELL + 0.01 replacement + 90 main | `−29531/156250000` | $999 | 0 / −0.004 / +0.004 | 3/3 |
| R/S drop replacement only | **Rejected**: `etf_tlh_replacement_missing:SATETF:SATALT` | $1,000 | 0 / −0.014 / +0.014 | 2/3 |
| R/S drop both harvest legs, keep 90 main and clear its SELL dependency | `0` | $998.60 | 0 / 0 / 0 | 1/3 |
| E native: empty SELL subset, resized to 90.01 main | `1/100000000` | $997.60 | +0.010 / 0 / −0.010 | 1/3 |

- **B – real but small modeled value.** With no tax or cleanup difference, retaining the satellite improves the exact score by `45/2500000000` versus a straight drop, and `35/2500000000` versus reinvesting the dollar. It consumes one order and creates a position. There are no funding dependencies. The no-trade objective is `2025315049/2500000000`; most of the improvement comes from the main BUY. In C the satellite is omitted by the order cap before sizing; this does not show that the B satellite displaced an otherwise eligible trade.
- **D – incidental and avoidable on the configured score.** Dropping the satellite worsens the small allocation component but avoids an exact `1/1000000` cleanup penalty for opening one position; net score improves by `245500009/250000000000000`. Both simplified baskets pass and the native basket still beats its own no-trade score (`1012655499184951/1250000000000000`). This is a strict local dominance witness, not a threshold calibrated from an example and not proof of a general market benefit. B and D use different weights; compare each with its own counterfactual only.
- **R/S – mandatory replacement.** Realized ST loss is $12.60, exact estimated tax benefit is $3.78, and portfolio-normalized weighted tax contributes `−189/1000000` to the score (allocation `1/625000000`; other components zero). No-trade is `81/100`. Dropping the $1 replacement is rejected even if the dollar is added to the main BUY. Both native BUYs carry the SELL dependency; that is conservative group wiring, not proof that the $9,000 main BUY needs proceeds (here it does not). Removing the whole SELL/replacement pair can pass but gives up the modeled tax benefit; a requested-lot re-solve may **not** drop that lot. Empty subset E shows actual re-sizing with the sale removed, not the same basket as a manual removal. R/S use one SELL ticker and one lot (caps 1 and 2); B/C/D/E use neither. Capacity slack is not evidence of an alternative use.

## Disposition and alternatives

| Option | Consequence |
| --- | --- |
| **Retain current policy and search (recommended for baseline)** | Keeps genuine small allocations and mandatory replacements, avoids inventing an economic burden, and preserves exact feasibility and existing coverage. Accepts that some incidental orders survive, including D. Record this limitation explicitly rather than treating `ready` as an optimality claim. |
| Later, compare an already-formed basket with a dependency-safe BUY omission | Narrowest candidate for D: same SELL support/quantities and retained BUY sizes, no rank or weight change; independently validate omission and accept only on a strictly better exact score. Reject if wash/rank/replacement, cash/drift, order caps or requested lot intent fail; rebuild groups, funding, metrics and notices from the winner. This would keep B and R in the shown pairwise comparisons, but adds search/validation work. A BUY that is not a required ETF replacement can still be needed for hard drift or cash bounds; exact validation, not its notional, decides. No additional passes or re-solve behavior are authorized here. If omitting one BUY requires increasing others or changing SELL support, compare those as search alternatives, not as simple repair. |
| Suppress positive-score but low-value optional BUYs | Requires an owner-defined meaning of materiality (for example, an explicit economic hurdle or preference for fewer orders). That changes the objective or acceptance rule and could discard B. Measure cash, drift, trade count, tax and quality with the same frozen policy before and after; do not tune a rule from these examples. |
| Dollar/share floor, lower-ranked substitution, or UI hiding | Do not use: a floor above $1 breaks R unless the whole harvest is re-planned or exempted, and quantity alone is not economics. Do not fall through for size or tradability (`d-0052`, `d-0054`, `d-0056`) or hide an order that still affects basket calculations, dependencies, display or export. Do not weaken exact fractional SELL handling. |

**Handoff:** Ask the owner to accept retaining current baseline semantics with D as a known search limitation, or specify the value of suppressing an otherwise valid, marginally beneficial order. If unchanged, `t-0211` should document the no-change disposition; link it to `t-0217` and include B/D/R in the `t-0216` corpus. Capture exact components, score vs no trade and vs feasible omission, cash/buying-power, signed drift, order usage, dependency type, incomplete-search flags and raw/normalized quantities. Report optional-beneficial, optional-dominated and required separately. Do not silently route D into `t-0211` as a new support search; refer it to `t-0194` (scheduling/repair evidence for `t-0222`) under `d-0060`/`d-0061`. `m-019` remains Draft until owner accepts the single integrated `t-0217` baseline and separately approves assessment scope. Recompute comparable baselines if approved semantics change; do not credit changed policy to search.

### Cross-task boundaries

- `t-0091` is a deferred **missed** tiny-replacement / positive-fee search witness from a historical whole-share model. B/D/R are current **emitted** fractional baskets under $0 modeled fees; no reproduction or disposition of the old fee case is implied. The 0.01 grid can still miss a valid required tiny BUY when relaxation/flooring leaves none; investigate under `t-0194`, not by reviving the previous planner or assuming the fractional rule cured all misses.
- `t-0197` concerns requested **SELL** rounding around `1e-5` share; R/S hold 0.014, so they are not that regression. Preserve requested minima, exact remaining-lot and wash-clearance quantities. Likewise, a rank/availability or pre-solve reserve problem (`t-0195`/`t-0196`) is not evidence of tiny BUY economics; the C cap control changes neither eligibility nor sizing policy.
- `t-0208`/`t-0209` TLH preference and `t-0212`/`t-0215` gain-budget choices can change which SELLs enter a basket and therefore which BUYs become mandatory. Isolate them on matched policy inputs and keep modeled tax benefit separate from preference. R has no offsetting gains or exhausted tax savings; it answers neither policy question. `t-0205`/`t-0206` concern candidate starvation; the free slot in a drop comparison does not demonstrate recovery of a pruned SELL or a better trade.
- `d-0057` review-only history gaps never advance rank or turn an optional BUY into a mandated replacement. Independent wash blockers still win; if approved behavior ever changes a basket, recompute notices on the validated actions for permitted frozen subset re-solves, review, reopen and export. No API, settings, storage, broker or order-workflow change is proposed (`d-0004`, `d-0020`).

## Reproduce

Python 3.14.10, CVXPY 1.9.3, OSQP 1.1.3, Clarabel 0.11.1 on Linux x86-64. Deterministic fixture transformation with no random seed; the test helper's `test-checksum` is a placeholder, not an input hash. Save this block outside the worktree as `tiny_buys.py`; from `backend/` run `PYTHONPATH=. uv run --offline --no-sync python -B /path/to/tiny_buys.py` with the installed locked environment, or use its Python binary directly. Raw float values may vary by solver build; compare the exact output and assertions. No enumeration, performance comparison or live data is needed.

```python
from dataclasses import replace
from decimal import Decimal as D
from fractions import Fraction as F
import time

from app.domain.allocation import AllocationSleeve, AllowedSecurity, SecurityIdentity, SleeveAssignment
from app.domain.financial_inputs import SecurityInput
from app.optimizer.core import OptimizerRequest, optimize_worker, resolve_subset
from app.optimizer.validation import validate_candidate
from tests.optimizer_test_support import inputs


def case(cleanup='0', harvest=False, orders=2):
    x = inputs()
    main, cash = x.policy.allocation.sleeves
    sleeves = (
        replace(main, drift_band_pp=D(1)),
        AllocationSleeve('sat', target_pct=D('.014'), drift_band_pp=D('.02')),
        replace(cash, target_pct=D('9.986'), drift_band_pp=D(1)),
    )
    allowed = (
        AllowedSecurity('NEWETF', 'equity', 0), AllowedSecurity('MAINALT', 'equity', 1),
        AllowedSecurity('SATETF', 'sat', 0), AllowedSecurity('SATALT', 'sat', 1),
    )
    settings = replace(x.policy.settings, objective_allocation_weight=D('.5') - D(cleanup),
                       objective_tax_weight=D('.5'), objective_cleanup_weight=D(cleanup),
                       max_total_orders_per_batch=orders)
    usd = D('9998.60') if harvest else D(10000)
    positions = (replace(x.positions[0], ticker='SATETF', asset_type='ETF', shares=D('.014'),
                         market_value_usd=D('1.4'), assignment=SleeveAssignment('sat')),) if harvest else ()
    lots = (replace(x.lots[0], ticker='SATETF', broker_lot_id='sat-loss', shares=D('.014'),
                    adjusted_unit_basis_usd=D(1000)),) if harvest else ()
    return replace(
        x, account=replace(x.account, cash_usd=usd, settled_buying_power_usd=usd),
        securities=tuple(SecurityInput(SecurityIdentity(a.ticker, 'ETF')) for a in allowed),
        quotes=tuple(replace(x.quotes[0], ticker=a.ticker) for a in allowed),
        positions=positions, lots=lots, exposures=(),
        policy=replace(x.policy, settings=settings,
                       allocation=replace(x.policy.allocation, sleeves=sleeves, allowed_securities=allowed)),
    )


def report(x, name, legs):
    v = validate_candidate(x, legs)
    assert v.evaluation is not None
    post = v.evaluation.proposed_exact
    values = dict(post.sleeve_values_usd)
    drift = [100 * values.get(s.key, F(0)) / post.portfolio_total_usd - F(s.target_pct)
             for s in x.policy.allocation.sleeves]
    print(name, [(l.side, l.ticker, str(l.shares), l.depends_on_leg_ids) for l in legs],
          v.accepted, v.reasons, str(v.objective_value_exact),
          [str(c) for _, c in v.objective_components_exact], str(post.cash_usd),
          [str(d) for d in drift], len(legs))
    return v


for key, x, subset, score in (
    ('B', case(), None, '1/625000000'),
    ('D', case('.000001'), None, '625499999/312500000000000'),
    ('C', case(orders=1), None, '39/2500000000'),
    ('R', case(harvest=True, orders=3), None, '-29531/156250000'),
    ('S', case(harvest=True, orders=3), ('sat-loss',), '-29531/156250000'),
    ('E', case(harvest=True, orders=3), (), '1/100000000'),
):
    request = OptimizerRequest(x)
    deadline = time.monotonic() + 10
    r = optimize_worker(request, deadline) if subset is None else resolve_subset(request, subset, deadline)
    assert r.status == 'ready'
    evidence = r.metadata.decision_diagnostics
    assert evidence['tax_region_search_complete'] and not evidence['quantity_grid_search_complete']
    region = evidence['winning_region']
    print(key, region['solver'], region['solver_quantities'], region['repair'])
    v = report(x, 'native', r.legs)
    assert v.accepted and v.objective_value_exact == F(score)
    report(x, 'no trade', ())
    if key in ('C', 'E'):
        assert [(l.side, l.ticker, l.shares) for l in r.legs] == [('BUY', 'NEWETF', D('90.01'))]
        continue
    drop = tuple(l for l in r.legs if l.side == 'SELL' or l.ticker == 'NEWETF')
    omitted = report(x, 'drop', drop)
    shifted = report(x, 'reinvest', tuple(replace(l, shares=l.shares + D('.01'))
                                         if l.side == 'BUY' else l for l in drop))
    if key == 'B':
        assert omitted.accepted and shifted.accepted
        assert v.objective_value_exact < min(omitted.objective_value_exact, shifted.objective_value_exact)
    elif key == 'D':
        assert omitted.accepted and shifted.accepted
        assert max(omitted.objective_value_exact, shifted.objective_value_exact) < v.objective_value_exact
    else:
        assert not omitted.accepted and not shifted.accepted
        assert 'etf_tlh_replacement_missing:SATETF:SATALT' in omitted.reasons
        unpaired = report(x, 'drop both harvest legs', tuple(replace(l, depends_on_leg_ids=())
                                                            for l in drop if l.side == 'BUY'))
        assert unpaired.accepted and unpaired.objective_value_exact == 0
```

Also ran the existing focused `tests/test_optimizer_api_integration.py -k optimizer_diagnostics` with an isolated `--basetemp`: 2 passed, 7 deselected, with existing Alembic configuration deprecation warnings. Those fixtures verify private diagnostics persistence/reopen/export and distinguish wash blockers from capacity; they are not API reproductions of the above witnesses. No repository-wide checks, live broker calls, performance measurements, or production/test changes were made.
