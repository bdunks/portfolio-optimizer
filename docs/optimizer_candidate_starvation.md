# t-0205: Cross-sleeve starvation under a tight SELL-lot cap

On this synthetic case, the greedy shortlist used both lot slots for municipal exits. The exact objective preferred replacing one of those lots with a qualified direct-index (DI) loss sale even at the **same SELL proceeds and BUY quantity**. This is a measured shortlist miss, not a change request for tax, wash, ETF rank, or trading policy.

## Reproduce

From `backend/`, run `uv run pytest -q -s tests/test_optimizer_candidate_starvation.py`. The test uses the production `ProcessSupervisor` and worker, then calls `validate_candidate` independently on the returned legs before the overall deadline. It also validates no trade and the fixed baskets, through the existing whole-share enumerator. The same exact validator owns all comparisons; this does not independently prove the validator's financial rules. The test checks observable eligibility and the fixed-support economic comparison, not that production must keep missing the better basket. It prints the worker's t-0213 evidence before persistence; no HTTP or SQLite publication is needed for this fixture.

- Case `t-0205-cross-sleeve-starvation`, fixture v1, deterministic with no random seed. Frozen trade date 2026-12-01; canonical provenance SHA-256 (with `source_checksum` unset before hashing): `5dff666f2b753bb1608a9dc014c4af46d4525cf06144816f594266ff7941022e`. All runs use `t-0205-synthetic-policy-v1` unchanged.
- Production baseline `2ee8ff3269ddfc7be6262182fa3352b2ce8ecf61`, implementation `t-0180-core-v1`, diagnostics v1. Validator and [whole-share reference](optimizer_quality_protocol.md#reference-boundary) are the unchanged versions at that revision (Git blobs `e79db2340b16b785f0f7ce79c8ddbaa92f027cae` and `270b7c02ea9cea6ee28c642ae4b4766e680b25b9`, respectively). CVXPY 1.9.3, OSQP 1.1.3, CLARABEL 0.11.1; OSQP was the winning solver. Supervised budget 10 s per solve, including a 2 s owner-validation reserve.
- A $100 portfolio starts at 40% municipal / 20% US equities / 40% cash with targets 0% / 60% / 40% and bands 0 / 0 / 30 pp. The within-US ETF target is 100%. Four municipal ETF lots (`MUNI-1` through `MUNI-4`) compete with one lot each of `DI_A` and `DI_B`. Each lot is 1 share at a $10 mark and $15 exact remaining basis, held long term. Caps: 2 SELL tickers, 2 SELL lots, 3 orders. An ordinary `US_ETF` BUY uses the sole saved US preference and a $10 mark.
- History covers the full 30-day lookback. It includes an earlier attributed $5 municipal loss trim (also in the frozen YTD LT result), which blocks repurchase of the held municipal ETF. The ETF itself resolves via the saved policy. This is a known restriction on the **municipal BUY only**, not incomplete coverage or a reason to drop either DI lot. No in-window acquisition, clearance bundle, or selected-action history review. The comparisons hold this same history fixed; they do not claim the same result when the municipal repurchase block expires and the variant planner can see a different rank signature.

## Exact owner results

All rows are feasible. SELLs below are full one-share allocations per named lot, consolidated by ticker; the only BUY is `US_ETF`. Objectives are exact weighted fractions; lower is better. Sleeve weights are percentages (with the same $100 denominator in every row).

| Basket (SELL lots → ETF shares) | Municipal / US / cash % | Band | Allocation (incl. US mix) | Tax | Cleanup | Total |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| No trade | 40 / 20 / 40 | `3/25` | `33/250` | `0` | `0` | `63/250` |
| Production; same as municipal-only subset and fixed municipal control: MUNI-1 + MUNI-2 → 4 | 20 / 60 / 20 | `3/100` | `43/2250` | `-9/2000` | `-1/15` | `-397/18000` |
| Fixed one-lot swap at same BUY sizing: MUNI-1 + DI_A-1 → 4 | 30 / 50 / 20 | `3/50` | `9/500` | `-9/2000` | `-2/15` | `-359/6000` |
| Mixed support, production subset re-sized: MUNI-1 + DI_A-1 → 5 | 30 / 60 / 10 | `9/200` | `187/9000` | `-9/2000` | `-2/15` | `-1297/18000` |
| Finite reference best: DI_A-1 + DI_B-1 → 5 | 40 / 50 / 10 | `3/40` | `13/500` | `-9/2000` | `-1/5` | `-207/2000` |

Every trade row sells $20, realizes $10 LT loss, and has −$3 incremental tax cost, $3 estimated tax benefit and $0 trading cost (all $0 for no trade). The fixed swap improves the total by `17/450`: cleanup rewards closing a DI position as well as the lot, outweighing worse band slack; there is no tax, fee, or proceeds difference. Mixed subset resizing improves on production by `1/20`; the finite reference gap is `733/9000`. These are not uniformly better portfolios: the maximum absolute sleeve drift is 40 pp on no trade, 20 pp on production, 30 pp on either mixed basket and 40 pp on the finite best. The last row leaves the entire municipal sleeve in place.

| Trade basket | SELL tickers / lots / total orders | Binding limits beyond sold lots being full |
| --- | --- | --- |
| Production / fixed municipal | 1 / 2 / 2 | Lot cap, US hard upper bound (60%) |
| Matched fixed swap | 2 / 2 / 3 | All three batch caps; US and cash drift bounds slack |
| Re-sized mixed subset | 2 / 2 / 3 | All three batch caps, US hard upper bound (60%), cash lower drift bound (10%) |
| Finite reference best | 2 / 2 / 3 | All three batch caps, cash lower drift bound (10%), municipal non-worsening upper bound (40%) |

All baskets use $0 of the frozen $0 positive gain budget; loss lots do not compete for it. Cash and settled buying power remain positive after the trades, so the active cash lower bound in the last two rows is an **allocation** constraint, not a funding shortfall. Incremental tax cap of $100 is slack.

## What the search did and did not cover

- Version-1 `screening` counts show all four municipal lots and both qualified DI lots reached the SELL shortlist pool. Both DI lots are `stock_tlh` and `gain_aware_stock_cleanup` (overlapping labels). The ranked US ETF reached the BUY pool; the only wash exclusion was the executed-loss block on BUY `MUNI`.
- The sole variant's `sell_pass.pruned_units.sell_lot_cap` records all four omitted units: MUNI-3, MUNI-4 and both DI lots, none requiring clearance. Municipal lots score `509/4000`, DI lots `409/4000`. Identical weighted tax and lot-cleanup ranking contributions are `9/4000` and `1/10`; municipal gets `3/200` band and `1/100` allocation credit, while both US-mix rank contributions are zero. The tie within municipal admits MUNI-1 and MUNI-2. The shortlist uses 1 SELL ticker, 2 SELL lots, 2 orders (one US BUY), with no BUY order-slot pruning or reservation. `winning_shortlist_final_counts` selects both admitted lots and the US ETF; no DI reached quantity solving and then lost on the objective. The targeted fixed-support comparison changes no hard limit, policy or BUY preference; the same solver can publish an improving mixed basket when tested via the existing subset seam. The subset seam imposes a minimum positive selected-lot quantity; the independent fixed swap proves feasibility without relying on that seam.
- Fresh production is `ready`: one retained variant, not truncated; all 5 planned tax regions attempted, 4 infeasible, 1 optimal and owner-validated, 0 skipped. Tax-region search completed **on that shortlist**. Quantity-grid search did not complete (`share_quantity_grid_search_incomplete_continuous_relaxation_repaired`); continuous relaxation and bounded repair do not prove an optimum even on that support. Worker solve path took 0.17–0.25 s across the recorded reproductions (excludes process startup and independent validation); timing is illustrative, not a latency threshold.
- Reference bounds: each of six SELL lots has choices {0, 1} full shares; `US_ETF` has integer choices 0–6 shares (initial $40 plus at most $20 from two one-share sales). No municipal BUY in the reference (blocked in this frozen input). Assignment cap 448 and wall limit 5 s; observed **448 theoretical / 448 examined / 448 distinct owner-validated / 106 feasible** (includes no trade), stop `exhausted` in 0.40–0.69 s across the recorded reproductions. In the 28 assignments restricted to the production shortlist, 19 were feasible and none beat production. The exact optimum above is only for this finite whole-share universe. Even though this observed production basket is in-domain, the search does not enumerate fractional SELL quantities or the 0.01-share BUY grid. No exact-quality rate, live-account prevalence, or globally best basket is inferred from this synthetic case.

## Bounded next step (recommendation only)

Measure one predeclared one-lot swap on an alternate support, offline: when the SELL-lot cap omits an otherwise eligible loss sleeve, exchange one admitted lot for that sleeve's top pruned eligible unit if all caps and clearance requirements are still respected. Compare it with the original support on more fixtures (including no-improvement and municipal-preferred controls), and record exact objective, municipal/US drift and latency. Do not use a sleeve quota that forces a trade: it could worsen the objective or favor clearing a sleeve regardless of owner priorities. This measured one-slot mechanism is narrower than `t-0194`'s broad support/BUY/search coverage and is not `t-0196`'s drift-reservation rank/exact-mark correction (reservation is not reached at 1/3 screened SELL ticker/order capacity here; $10 marks are exact). Any production change to the accepted greedy design, variant budget, or ranking would need separate explicit owner approval under `d-0056`; this report authorizes none. Preserve `d-0054`, `d-0057`, and the no-live-access boundary for this work under `d-0004`.

## t-0206 offline breadth comparison

The owner approved this comparison as an offline benchmark only (historical `d-0060`, superseding `d-0059`): no production search, policy, or spec changes. This comparison starts from `8ca1fcc` with the same exact validator and finite reference blobs listed above. The experimental variants ran from scratch copies of `backend/app/optimizer/core.py`; the baseline checkout supplied all other modules. All branches screen from frozen inputs before any solve and use the same exact validation, hard caps, wash-clearance units, BUY preference, tax-region loop, and bounded quantity repair. No subset was forced and no experiment retried based on outcomes.

| Tier | SELL support evaluation |
| --- | --- |
| Greedy | Original greedy search, unchanged (one support for each existing harvest-depth plan). |
| Narrow | Keep greedy; promote only the highest-ranked eligible unit of the first sleeve crowded out at the lot cap; refill in original order. This changes one lot on the six-lot case (a wash unit may contain multiple lots). |
| Bounded | Keep greedy; promote all units of that one sleeve ahead of other units, preserving order within both sets. This can replace several lots. |
| Broad probe | Keep greedy; evaluate both the bounded and narrow supports, in that order. This is one extra comparison, not a sweep of all sleeves, BUY sets, or lot subsets. |

The alternate uses the first retained greedy screen with a cross-sleeve lot prune, reapplies the same capacity rules, and is discarded if its SELL IDs duplicate an existing support or if it changes that screen's screened loss signature on ranked BUY tickers. The original four-depth limit is unchanged; this does not open any new harvest depth. The original supports run first with their original region-budget formula. Each additional support uses the remaining shared deadline and reserve; exact objective chooses the incumbent with no sleeve or ticker quota.

### Inputs and measurement

- **Starvation:** the unchanged t-0205 fixture, policy and checksum above. **Municipal-preferred control:** same inputs except policy revision `t-0206-municipal-preferred-v1` and band/cleanup weights `0.65 / 0.10` instead of `0.15 / 0.60`; checksum `26a8f7faed62fa36a58230939b6684b9216f95ddbb45fb74e0b4fe4551e14bf0`. Those policy weights are fixed across the four variants of this control.
- **Scale:** `build_optimizer_benchmark_inputs(4602500)` (460 positions, 2,500 lots, SELL ticker / SELL lot / order caps 10 / 20 / 12). Add a 0%-target, zero-band `exit` sleeve and assign the two existing ETF positions `VB` and `VXF` to it; keep values, lots and BUY priorities fixed. Policy revision `t-0206-large-with-exit-v1`; checksum `604a6343d1df926635484e36774782cb10270de9fe2799dfe9e4c3e08ab8e95b`. This is one deliberately pressured synthetic seed, not a representative distribution.
- Canonical checksums exclude the checksum field's own value as above. The two small cases are deterministic without random seeds. On each tier and case, run five serial `ProcessSupervisor` trials with independently revalidated outputs, 10 s overall / 2 s owner-validation reserve. Repeat the scale case with tighter budgets as a stress probe, not a proposed timeout change. Report wall from before worker launch through independent owner validation (or supervisor timeout); worker elapsed excludes launch and owner validation. Nearest-rank p95 for five trials is the maximum. Versions: CVXPY 1.9.3, OSQP 1.1.3, CLARABEL 0.11.1.

### Six-lot results

| Case / tier | Exact objective (Δ vs. greedy) | Municipal / US / cash % | Max absolute drift (pp) | Wall p50 / p95 (s) | Worker p50 / p95 (s) | Supports; tax regions resolved / planned |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Starvation / greedy | `-397/18000` (`0`) | 20 / 60 / 20 | 20 | 0.915 / 0.925 | 0.131 / 0.133 | 1; 5/5 |
| Starvation / narrow | `-1297/18000` (`-1/20`) | 30 / 60 / 10 | 30 | 1.036 / 1.038 | 0.251 / 0.260 | 2; 10/10 |
| Starvation / bounded | `-207/2000` (`-733/9000`) | 40 / 50 / 10 | 40 | 1.030 / 1.044 | 0.244 / 0.246 | 2; 10/10 |
| Starvation / broad | `-207/2000` (`-733/9000`) | 40 / 50 / 10 | 40 | 1.154 / 1.162 | 0.367 / 0.369 | 3; 15/15 |
| Municipal / greedy | `267/2000` (`0`) | 20 / 60 / 20 | 20 | 0.929 / 0.931 | 0.131 / 0.132 | 1; 5/5 |
| Municipal / narrow | `267/2000` (`0`) | 20 / 60 / 20 | 20 | 1.040 / 1.073 | 0.251 / 0.256 | 2; 10/10 |
| Municipal / bounded | `267/2000` (`0`) | 20 / 60 / 20 | 20 | 1.023 / 1.033 | 0.242 / 0.250 | 2; 10/10 |
| Municipal / broad | `267/2000` (`0`) | 20 / 60 / 20 | 20 | 1.140 / 1.159 | 0.361 / 0.362 | 3; 15/15 |

All tiers on both small cases were `ready` and owner-accepted in 5/5 trials. Within each attempted support, four tax regions were infeasible and one yielded a validated basket. On starvation, the narrow variant selected `DI_A-1` and `MUNI-1`; bounded and broad selected `DI_A-1` and `DI_B-1`. All SELLs were full one-share allocations, gross proceeds $20, incremental tax −$3, tax benefit $3 and fees $0. The greedy tier bought 4 `US_ETF`; the other tiers bought 5. The better objective leaves more municipal drift because it rewards position cleanup; the economic differences are not a uniform improvement.

On municipal-preferred, all four tiers instead selected `MUNI-1` and `MUNI-2` in full and bought 4 `US_ETF`, with the same proceeds, tax and fees. The competing supports were evaluated and lost under the control's weights; diversity was not required in the result.

The independent whole-share enumerator resolved 448/448 assignments and distinct baskets, 106 feasible, stop `exhausted` in 0.407 s on starvation and 0.411 s on municipal-preferred (448-assignment / 5 s limits). Both use all six SELL lots at {0, 1} shares and `US_ETF` at 0–6 whole shares, including no trade. The exact finite optima were `-207/2000` and `267/2000`, respectively. Equality with the finite optimum is not proof of a global optimum on the production domain; every worker tier still used continuous relaxation and bounded repair and reported incomplete quantity-grid search.

### Scale and deadline results

At 10 s every tier was `ready` and owner-accepted in 5/5 trials. All 20 outputs had identical exact objectives and economic/drift outcomes (exact deltas zero), identical lot IDs/quantities, and the same buy of 142.75 VXUS. For readability, rounded values: objective `0.537209003140`; max drift `37.676419965577` pp (US); US / international / cash / exit weights `97.676420 / 0.860554 / 1.032733 / 0.430293`%; incremental tax −$680.5743, benefit $680.5743, fees $0. The raw JSONL stores exact objective/drift fractions and owner tax. Per support, four tax regions were infeasible and two yielded validated baskets; there is no exact full-size reference.

| Scale tier, 10 s | Wall p50 / p95 (s) | Worker p50 / p95 (s) | Supports; tax regions resolved / planned |
| --- | ---: | ---: | ---: |
| Greedy | 2.635 / 2.650 | 1.758 / 1.764 | 1; 6/6 |
| Narrow | 3.114 / 3.151 | 2.231 / 2.253 | 2; 12/12 |
| Bounded | 3.194 / 3.282 | 2.318 / 2.419 | 2; 12/12 |
| Broad | 3.725 / 3.762 | 2.858 / 2.887 | 3; 18/18 |

With a 3.8 s overall budget and 0.6 s validation reserve, the compute cutoff was 3.2 s from launch. Returned baskets were owner-accepted with zero exact economic/drift differences from 10 s greedy. No quality or coverage was inferred for supervisor timeouts, where no worker diagnostics returned.

| Scale tier, 3.8 s | Wall p50 / p95 (s) | Ready / incomplete with accepted basket / supervisor timeout (of 5) | Regions resolved / planned on returned results |
| --- | ---: | ---: | ---: |
| Greedy | 2.649 / 2.671 | 5 / 0 / 0 | 6/6 |
| Narrow | 3.133 / 3.150 | 5 / 0 / 0 | 12/12 |
| Bounded | 3.192 / 3.211 | 4 / 0 / 1 | 12/12 |
| Broad | 3.203 / 3.212 | 0 / 4 / 1 | 12/18 |

The broad probe's four returned trials skipped the third support at the existing reserve, reporting `search_incomplete` and incomplete tax-region coverage, not additional economic value.

With 2.3 s overall and the same reserve (1.7 s compute), all 20 trials ended in supervisor timeout, with no basket or worker diagnostics. Wall p50 / p95 was `1.708 / 1.708` s for greedy and broad and `1.708 / 1.709` s for narrow and bounded, including timeout cleanup.

### Recommendation for t-0194

Keep production greedy under `d-0056`, with any production change subject to the `m-019` / `t-0194` approval gates. Retain the **one multi-lot alternate as an offline comparator** for t-0194: it captured the full measured improvement at the same number of solved supports as the one-unit probe, while the third support added work without improving any of these cases. The bounded comparator still cost about 0.56 s median at scale (no improvement there) and timed out once in five trials at the 3.8 s stress budget. These samples do not establish a latency threshold, a production success rate, or a reason to generalize the support or BUY search. Test more fixed seeds and policy regimes, including rank-conflicting harvests and clearance bundles, before considering any wider search under the owner's t-0194 gates.

The handoff archive `t0206-offline-benchmark.tar.gz` contains the scratch variants, original experimental patch, fixture recipe, exact per-trial JSONL, summary and result assertions. From the baseline repo root, with `backend/.venv` installed, run `bash <extracted-directory>/reproduce.sh <new-results-directory>`. Recompute summaries with `<baseline>/backend/.venv/bin/python <extracted-directory>/summarize.py <results-directory>`. To check the archived measurements themselves, run `<baseline>/backend/.venv/bin/python <extracted-directory>/verify_results.py`.
