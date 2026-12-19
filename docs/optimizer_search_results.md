# Phase C · Search quality on the Phase B policy

[Owner-approved plan and baseline](optimizer_search_plan.md) · [request manifest](evidence/optimizer-search-c1.jsonl) · [C2 raw trials](evidence/optimizer-search-c2.jsonl.gz) · [fixed checks](evidence/optimizer-search-c2-probes.jsonl)

## C4 · Owner disposition for planning only

**20 orders** by default or **Full portfolio**, without separate SELL-ticker or lot limits. Run finite comparisons with progress and cancellation, not an application timeout. Keep the current solver and add one funded, ticker-grouped no-gain alternative on fresh runs. Test gains against the strongest validated comparison. Defer the wider experimental sequence and exact boundary repair. Show incomplete coverage; never publish cancelled, stale or failed work. See [the transition plan](optimizer_transition_proposal.md) and `d-0084`–`d-0089`.

This decision supersedes the interim sizing and deadline recommendations below, not the measurements. The timing and stress gates failed. No additional trials or integration authorized. Human review of `t-0234` and separate authorization remain required.

### Why a larger review is not enough

The [order-size sweep](optimizer_order_sweep.md) isolated the effect of the caps: even at 12 orders, relaxing the *other two* limits increased actual stock retirement by $21,252 / $51,271. Going from 50 to 100 orders made another $83k of no-gain retirement feasible on each book. But both 100-order searches timed out at 10 s and underperformed a separately validated loss-only basket at 60 s. The opportunity is real; raising limits or the timeout alone is not the solution.

**[Five minutes and five batches](optimizer_order_sequence.md):** with book-wide capacity, one longer solve did change what was achievable. Four attempts returned in 140–148 s. Allowing up to $1,800 gross gains retired another $224k–$226k over loss-only with no extra modeled tax, but more residual concentration on the concentrated book. Re-solving five times at 20 orders came within 5% of the strongest observed 100-order result on both books; it was not a way to get five independent tax benefits.

**Not selected:** integrating the entire experimental sequence, offering additional time or count presets, or running a new verification benchmark. The studies did not measure an integrated implementation of the chosen two-mode design.

In the raw data **A = today's Phase B search**. **B = the Phase C experiment**, which first runs A and then tries extra lot sets. The letter B in the tables does **not** mean Phase B.

### Earlier C3 comparison · twelve orders, ten SELL tickers and twenty lots

The roughly $1,700–$1,900 figures are **additional retirement vs the same book's baseline**, not total sales. Both alternative baskets passed the financial rules. A comparison flag asks for review; it does **not** disqualify a basket. Warnings compare the proposal with opening holdings, not with the other search. The 0.50 pp study threshold is not a portfolio limit.

| Seed | Today's search → extra stock set | Modeled tax change | Concentration in context | Recommendation |
| --- | --- | --- | --- | --- |
| 4602500 | $8,334 → $10,003 retired; 10 → 9 orders | $568 benefit → $356 benefit. Neither adds tax or realizes gains. | Technology started +2.327 pp vs IVV. Today ends +1.786; alternative +2.571. That's +0.785 vs today but only **+0.244 vs opening**. Warn. | Favor the extra retirement under the approved exit priority, disclosing the $212 forgone benefit (12.7¢ per extra dollar). |
| 4602503 | $39,813 → $41,672 retired; 10 → 5 orders | $600 cost → $925 benefit. Avoid $1,622 gross gains. | EQ009 started +0.802 pp. Today ends +0.318; alternative +0.837. That's +0.519 vs today but only **+0.035 vs opening**. No ticker warning. The sector gap improves vs both. | Strongly favor the extra stock set: $1,859 more retired, $1,525 lower modeled tax, five fewer orders. |

The difference is the lots chosen. On 4602500, both baskets harvest losses; the larger sale has less tax value. On 4602503, today's weaker loss-first comparison makes a taxable sale look worthwhile. Finding a larger **no-gain** exit removes that justification. Neither example demonstrates that raising a review limit always helps.

### Which work mattered?

- **10 seconds, six orders:** no baseline timeout or discarded final recommendation. The experiment kept a timely result in all four runs. The last extra gain/loss job timed out twice and was skipped twice. I checked the planned lot IDs across both passes: **all eight corresponding jobs ran to completion at 60/300 s**. On 4602500 they failed to produce the requested set. On 4602503 they added just $0.37 vs the stronger loss-first result, below the required $1,000 and without finishing the exit. Neither changed the winner. These were fresh matched solves, not resumed timeouts. The separate small zero-tax case did benefit from a joint probe; it is a quantity-repair lead, not evidence that joint work never helps.
- **3.8-second stress only:** the experiment had a validated result at 3.791 s but finished planning at 3.839 s. It correctly discarded the late response. The same baseline basket was returned in the 10-second trials. At 2.3 s neither search returned a result.
- **Post-trial attribution, not a new benchmark:** in all 16 nominal experimental scale requests the winner after the first extra stock set was the final winner (10 stock wins, six baseline retentions). Elapsed through that comparison, using `jobs[1].start + jobs[1].elapsed`, was 5.94–6.36 s at six orders, 6.32–6.33 s for 4602500 at twelve orders and 6.67–7.84 s for 4602503 at twelve. The twelve-order runs had a 60-second ceiling. These timestamps are not a test of a shortened implementation at 10 seconds or proof it clears the relative latency gate.

**Historical safeguards:** the trials enforced a shared deadline, owner validation reserve, native limits, cancellation/reaping, exact revalidation and stale checks. The full experimental sequence missed the paired timing and stress gates independently of the economic trade-offs. The target design keeps isolation, cancellation and validation but removes the optimizer clock limit (`d-0085`).

## C2 · What broader choices actually changed

**Only one of 18 controls changed in either pass.** With a zero added-tax ceiling, fixing the same two lots for sizing retired $1,666.67 more stock, but gave up almost $300 of modeled tax benefit. This is a repeated quantity miss **and** a cost flag, not permission to spend more tax. There was no case where a missing lot set alone explained a better final result.

A is the untouched worker. B runs it first, then tries [up to four lot sets](../backend/tests/optimizer_search_trial.py) on fresh requests only. Sort eligible lots by full marked dollars, then ID. Pack non-gain stocks, saving one BUY slot; try replacing the final lot if a same-count refill exists; prepend the largest gain and refill with losses/flat lots; separately isolate the largest eligible fund loss with required recent lots and replacement room. No forced BUY or tax tolerance. These are fixed-set solves with positive SELL lower bounds, not equivalent to simply expanding a shortlist. No additional solve for missing, capacity-blocked or duplicate sets; user selections never enter that search. The native cash route also supplies the no-harvest comparison when there are no eligible stocks.

Keep the exact best still-allowed incumbent, comparing gains against the strongest validated loss-first across admitted choices. Do not admit a failed fixed selection as no trade. A new attempt must fit its reserve and the first job's observed time with 0.25 s cleanup margin; every job is ≤10 s and shares the request ceiling. This conservative guard can skip useful work. “Exhausted” in the data means this **outer** schedule only, not all lots, variants or quantities.

### Controls, both passes

The order/lot counts below refer to the actual review, not solver capacity. The last columns give total seconds p50 / nearest-rank p95 (= max, n=2 per arm). Both passes had identical owner outcomes within each arm. No forbidden ETF gains, invalid acceptance, late result, timeout or worker error.

| Request | Outcome and what lost | A | B |
| --- | --- | ---: | ---: |
| protected-tilt | Hold $900 VB at loss and $100 gain/flat funds despite a 100 pp sleeve gap. Three lots blocked. | 1.475 / 1.487 | 1.472 / 1.480 |
| cash | Buy B 0.50 with $50 settled. Forced swap would save $15 but leave 28⅓ pp aggregate outside bands vs zero. | 1.577 / 1.581 | 3.133 / 3.138 |
| fixed | FUND 1 → NEW 1.05. Keep the exact requested lot even though fresh chose cash. | 1.567 / 1.576 | 1.570 / 1.574 |
| empty | B 0.50 only. No SELL retry. | 1.474 / 1.480 | 1.471 / 1.474 |
| swap | FUND 10 → NEWETF 10, $30 benefit; fixed ties. Token replacement rejected. | 1.579 / 1.596 | 3.136 / 3.146 |
| neutral | Hold. Saturated swap has no marginal value, fixed lot not fulfilled. | 1.587 / 1.587 | 2.433 / 2.436 |
| one-slot | Hold. No room for required BUY. Two-order witness rejected. | 1.475 / 1.476 | 1.495 / 1.509 |
| clearance | Sell both lots (11 shares), replace 11, $31.50 benefit; fixed ties. Missing recent lot rejects. | 1.574 / 1.577 | 3.136 / 3.147 |
| starvation | Both native supports admitted: two MUNI lots beat two stock exits. $3 benefit either way; stock pair retires $20 but worsens max drift 20→40 pp and aggregate band slack 20→50 pp. Single MUNI saves only $1.50. | 1.688 / 1.693 | 4.853 / 4.874 |
| wash-gap | Same outcome; two affected lots and one BUY require review. Gap does not change rank. | 1.682 / 1.685 | 4.838 / 4.839 |
| displaced | Native admits D, prunes on order slots. Swap-in C retires $1,700 vs $2,500 and leaves a larger maximum ticker gap (83.33 vs 77.27 pp, partial IVV). Retain D, one exit, two orders. | 1.562 / 1.566 | 4.724 / 4.771 |
| zero-tax | Joint wins with two orders / two lots instead of two / one. See below. | 1.658 / 1.672 | 4.867 / 4.867 |
| zero-gains | $5,000 retired, $300 benefit in both; no gain probe. Even the exactly offset gain fails this ceiling. | 1.567 / 1.573 | 3.121 / 3.129 |
| overflow | Four of eight possible depth combinations retained; all 20 scheduled regions resolved. Three swaps, six orders, $18 benefit vs one swap's $6. Incomplete incumbent. | 2.113 / 2.155 | 3.668 / 3.671 |
| no-harvest | Same cap, 24/24 regions. Saturated: three 0.08 cash BUYs, no sales; fixed X unfulfilled. Incomplete incumbent, not an empty failure. | 2.186 / 2.200 | 3.107 / 3.130 |
| tiny-B | Keep 0.01 SATETF; omission or reinvesting worsens allocation. | 1.471 / 1.481 | 1.473 / 1.483 |
| tiny-D | Same. Old “dominated” label no longer applies: both now favor smaller drift before order count. | 1.471 / 1.481 | 1.476 / 1.476 |
| tiny-R | SATETF 0.014 → SATALT 0.01 with main BUY; dropping replacement rejects, dropping swap forfeits $3.78. | 1.588 / 1.595 | 3.184 / 3.189 |

**Zero-tax diagnosis.** A screened both ST and LT lots and NEWETF. The sampled joint region 3 tried 50 LT and 16.666666666666668 ST. That is just above the exact offset; scaling both by 0.75, 0.5 or 0.25 doesn't change its sign. Exact rejection is correct. A chose LT 50 → NEWETF 40. B's joint region 1 found LT 50 + ST 16.666663669191557 → NEWETF 56.66. B retires $6,666.6663669191557, gross gain $999.99982015149342, incremental tax −$0.000053954551974 vs −$300. Neither exits the name. Residual cash rises $0.6663669191557, maximum sleeve drift +0.006664 pp, fees unchanged. No IVV comparison here. The [18 separate owner checks](../backend/tests/optimizer_search_witnesses.py) include LT 48 + ST 16 ($960 gain, $960 loss, $0 tax), another 0.01 ST rejected, and LT 50 + ST 16.66 ($6,666 retired, −$0.12 tax). These are witnesses, not timing or optimality claims.

**Accounting.** 72/72 timely valid requests. Per arm: 26 ready, six no-trade, four useful incomplete native returns. 32/32 extra solves: ten stock, two substitutions, two joint, 18 fund. Four fund attempts returned no requested SELL (neutral and no-harvest, twice each), excluded; 28 owner-valid. A resolved 230/230 regions, B 404/404 including A, no exhaustive quantity grid. All 36 paired B−A results tie except zero-tax twice. Across these 36 pairs p95 = worst absolute change: $1,666.67 retirement, $300 tax/benefit, $999.99982 gross, $0 fees, 0.006664 pp max sleeve drift, one lot, zero orders or exits. Comparable ticker/sector max changes: zero (n=2, displaced only). Other missing exposure comparisons are not zeros.

| 36 requests each | First owner-valid p50 / p95 / max | Total p50 / p95 / max |
| --- | ---: | ---: |
| A | 1.575 / 2.171 / 2.200 | 1.575 / 2.171 / 2.200 |
| B | 1.572 / 2.170 / 2.187 | 3.127 / 4.867 / 4.874 |

**C3 entry:** carry only B for diagnosis. It produced distinct, validated alternatives without losing a protected control. Ten control lanes exceeded the relative p95 allowance; the cost flag also blocks an unconditional recommendation. On these small controls the narrower research lead is exact boundary repair. See C4 above for the separate scale finding. No separate repair arm or change of thresholds.

## C3 · More time did not change the six-order recommendations

[All 40 C3 scale and stress attempts](evidence/optimizer-search-c3.jsonl.gz). The two books are **500** (seed 4602500) and **503** (4602503, concentrated). For each arm and book, both passes at six orders gave the same outcome at 10, 60 and 300 s. The extra time let B finish some unsuccessful attempts. It did **not** buy additional retirement, lower costs or better alignment. C3 compared A and B at 12 orders **only at 60 s**, without a longer individual solver call. The [C4 supplement](optimizer_order_sweep.md) separately tested A at 12 orders and 10 s, and single longer calls on cutoffs.

### Actual economics

Dollars at frozen marks. Negative tax is a benefit. Gaps are maximum absolute percentage points after the basket, not active share. Every nominal winner used 20 lots, made zero BUYs, closed **zero** stock positions, incurred zero modeled fees and realized **zero forbidden ETF gains**. Cash started at $12,000 and increased by the retirement amount. International remained 30 pp under target; US remained overweight despite improvement. No claim that spending the resulting cash is impossible.

| Book / order limit | Arm | Stock retired | Added tax | Gross gains | Orders | Sleeve gap | IVV ticker | IVV sector |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 500 / 6 | A = B | 8,334.401 | −414.10 | 0 | 6 | 38.224680 | 0.200000 | 1.785870 |
| 503 / 6 | A | 41,669.280 | −925 | 0 | 6 | 35.753109 | 0.837352 | 6.950254 |
| 503 / 6 | B | 41,671.845 | −925 | 0 | 5 | 35.752906 | 0.837317 | 6.950109 |
| 500 / 12 | A | 8,334.308 | −568.14 | 0 | 10 | 38.224688 | 0.200000 | 1.785876 |
| 500 / 12 | B | 10,002.561 | −356.09 | 0 | 9 | 38.079039 | 0.200000 | 2.571037 |
| 503 / 12 | A | 39,812.957 | +600 | 1,621.62 | 10 | 35.900001 | 0.835764 | 7.054919 |
| 503 / 12 | B | 41,671.845 | −925 | 0 | 5 | 35.752906 | 0.837317 | 6.950109 |

**Same review size, B minus A:**

- **Six orders:** 500 tied; its extra non-gain set used only 12 lots and retired $6,001.60. On 503 the extra set retired $2.565 more with one fewer order and unchanged tax. But EQ006's absolute gap went from 0.319 to 0.837 pp (+0.519 pp) despite a slightly better maximum. This triggers the study's individual worsening review. It is not a production concentration warning.
- **500, twelve orders:** +$1,668.253 retired, **+$212.05 tax cost**, −1 order, −0.145649 pp sleeve drift, unchanged max ticker gap, **+0.785160 pp sector gap**. Technology widened from +2.33 pp opening to +2.57 pp; the IVV warning is warranted. The substitution tied the extra non-gain set.
- **503, twelve orders:** +$1,858.888 retired, **$1,525 less tax**, $1,621.62 less gross gain, −5 orders, −0.147095 pp sleeve drift, +0.001553 pp max ticker gap, −0.104810 pp sector gap. But EQ009 widened by 0.519372 pp vs A. The substitution retired $0.075 less than B's winner. A's gain cleared the $1,000 test against its own $36,668.836 loss-first result. Given B's $41,671.845 loss-first, that gain no longer qualifies. This is a missed opportunity, not a breach of A's caps. Both twelve-order wins used different lot support, not more time on A's supports.

**Change only the review limit, twelve minus six at 60 s:**

| Book / arm | Δ retired | Δ tax | Δ gross | Δ orders | Δ sleeve gap | Δ ticker | Δ sector |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 500 A | −0.093 | −154.04 | 0 | +4 | +0.000008 | 0 | +0.000006 |
| 500 B | +1,668.160 | +58.00 | 0 | +3 | −0.145641 | 0 | +0.785167 |
| 503 A | −1,856.323 | +1,525.00 | +1,621.62 | +4 | +0.146892 | −0.001588 | +0.104665 |
| 503 B | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

A larger limit changes the greedy shortlist; it does not guarantee a better basket. On 503 A, an individual ticker gap also worsened by 0.517391 pp. The five-order 503 B basket was found independently at both limits. These are review-size contrasts, not matched-input search wins. Signed benefit deltas are the negative of tax deltas; signed cash deltas equal retirement deltas. No model fees or exit/lot count changes.

**Nearest-rank absolute p95 = worst** in each small sample (repetitions are not independent books):

| Contrast | n | Retirement / cash | Tax / benefit | Gross | Orders | Max drift | Max ticker | Max sector |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B−A, same request | 16 | 1,858.888 | 1,525 | 1,621.62 | 5 | 0.147095 | 0.001553 | 0.785160 |
| 12−6, same arm | 8 | 1,856.323 | 1,525 | 1,621.62 | 4 | 0.146892 | 0.001588 | 0.785167 |
| 60−10 and 300−60, six orders | 8 each | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

### Coverage, timing and failures

All 32 nominal requests retained timely owner-validated results. **Not all jobs succeeded.** A ran 16 jobs (192/192 scheduled regions). B started 50: 16 native, 16 stock, four substitutions and 14 joint. Its 48 returns resolved 456/456 scheduled regions. Two timed-out jobs returned no counts. No quantity grid exhausted. CVXPY emitted possible-inaccuracy warnings; final recorded solver statuses on the 68 returned nominal and stress jobs combined were 414 OSQP infeasible, 234 OSQP optimal, 48 CLARABEL optimal. These describe relaxations, not basket validity or optimality.

- At six orders neither seed could substitute the last stock lot at the same count. No qualifying fund support on either book. All 16 stock probes returned; ten displaced A. At twelve orders four substitutions returned, none displaced the stock probe.
- Of 16 planned joint probes, six on 500 did not fulfill the selected set (sampled decisions include insufficient additional retirement); six on 503 passed against the restricted loss-first but added only **$0.37** vs the best loss-first and were excluded. At 10 s B the time guard omitted 500 pass 2 and 503 pass 1. The other two joint calls **timed out and were reaped**: 500 pass 1 (job budget 3.789 s, total 7.758 s), 503 pass 2 (3.576 s, total 7.757 s). Their earlier native and stock winners respectively survived. No measured gain from the extra joint calls at 60 or 300 s.
- A and B first/total timings below are seconds, **median / nearest-rank p95 (= max)** over two passes per cell. First means independent owner acceptance, not a solver callback. Nominal all-attempt and accepted times coincide. For the 16 nominal requests per arm: A first and total 3.519 / 3.921 / 3.921; B first 3.522 / 4.212 / 4.212 and total 8.705 / 14.803 / 14.803. Both six-order 10 s lanes exceeded the allowed relative p95 increase even though totals were under 8 s.

| Book / orders | Ceiling | A first | A total | B first | B total |
| --- | ---: | ---: | ---: | ---: | ---: |
| 500 / 6 | 10 | 3.514 / 3.592 | 3.514 / 3.592 | 3.544 / 3.659 | 7.058 / 7.758 |
| 500 / 6 | 60 | 3.438 / 3.446 | 3.438 / 3.446 | 3.461 / 3.483 | 7.926 / 7.967 |
| 500 / 6 | 300 | 3.454 / 3.478 | 3.454 / 3.478 | 3.443 / 3.465 | 7.896 / 7.909 |
| 503 / 6 | 10 | 3.510 / 3.510 | 3.510 / 3.510 | 3.529 / 3.537 | 6.975 / 7.757 |
| 503 / 6 | 60 | 3.515 / 3.527 | 3.515 / 3.527 | 3.519 / 3.543 | 9.502 / 9.521 |
| 503 / 6 | 300 | 3.578 / 3.615 | 3.578 / 3.615 | 3.513 / 3.522 | 9.458 / 9.474 |
| 500 / 12 | 60 | 3.618 / 3.639 | 3.618 / 3.639 | 3.613 / 3.614 | 11.165 / 11.191 |
| 503 / 12 | 60 | 3.911 / 3.921 | 3.911 / 3.921 | 4.067 / 4.212 | 13.726 / 14.803 |
| 500 / 6 | 3.8 | 3.561 / 3.652 | 3.561 / 3.652 | 3.614 / 3.791 | 3.661 / 3.839 |
| 500 / 6 | 2.3 | — | 1.708 / 1.708 | — | 1.708 / 1.708 |

**Stress failure:** at 3.8 s A finished 2/2; B 1/2. On pass 1 B validated at 3.791 s, then planning extra sets took the total to **3.839 s**. The late result was discarded, not a success. On pass 2 B stopped before the extra solves (3.483 s, its only timely return). At 2.3 s all four native jobs timed out at the 1.7 s computation cutoff and were reaped; no payload, first validation or accepted result. Neither arm published anything. This stress regression alone blocks B.

## Reproduction and limits

All 112 planned requests, 18 separate probes, no warmups or retries. No live services or database. Linux x86-64, i7-6700K (8 logical CPUs), Python 3.14.10, CVXPY 1.9.3, OSQP 1.1.3, CLARABEL 0.11.1, NumPy 2.5.4, SciPy 1.18.1. Serial, single-worker supervisor and bounded owner executor, one advisory lock, no concurrent tests/builds. 2026-12-19 UTC: C2 15:21:31–15:24:18 (166.366 s), C3 15:26:20–15:30:08 (227.671 s), including setup/output. Launch one-minute loads 0.85 / 0.37; sampled request ranges 0.94–1.25 / 0.37–1.32. **Host timing is descriptive only:** preflight I/O wait 83–84%, 10 s I/O pressure full 92.84% / 93.64%. Not an isolated host, speed qualification or failure-rate estimate. No solver, startup or cleanup overhead subtracted. No HTTP or SQLite timing. Shared owner validation is independent of the worker, not an independent financial model.

Commands from `backend/` for a separately authorized reproduction, not an invitation to rerun this slot:

```sh
export PYTHONHASHSEED=0 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
export NUMEXPR_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 BLIS_NUM_THREADS=1 RAYON_NUM_THREADS=1
uv run --offline python -m tests.optimizer_search_witnesses
flock -n /tmp/portfolio-optimizer-m020-timing.lock uv run --offline python -m tests.optimizer_search_trial controls
flock -n /tmp/portfolio-optimizer-m020-timing.lock uv run --offline python -m tests.optimizer_search_trial scale
```

Trial stdout is JSON Lines (archived with `gzip -n`). Inspect `jobs[].candidate.metadata.decision_diagnostics` for sampled shortlists, pruning and repair reasons; `plans` vs `jobs` for omissions; `owners[winner]` for the exact outcome when timely. `:loss` is a comparison, `excluded` lists gain disqualifications on broader evidence. Fractions are exact strings. Rejected, late or missing data do not enter accepted pairs. Median averages the two center values for even n; p95 uses sorted index ⌈0.95n⌉, one-based. Both exact miss rates remain **unavailable, 0/0**. The result is bounded to these synthetic requests, not live prevalence.

| Artifact | SHA-256 |
| --- | --- |
| `optimizer_search_trial.py` | `51384f9a92a34f1df938734e470c1ab85da5db138f210a0d5b12dc8d0d62bb86` |
| `optimizer_search_witnesses.py` | `0e6002fa739a9625575db4560acc24cbb3b2ebb1edf15a62b267e8fdabee4543` |
| `optimizer-search-c2-probes.jsonl` | `45a6f3913cf7085ea2b13361df360401bbe2d2db8eadbb3a530a7e5adf94e75c` |
| `optimizer-search-c2.jsonl.gz` | `b42e27b08930ffa815a0b8cc2936a956daf142ce7a36eb344069f4d59a9d8806` |
| `optimizer-search-c3.jsonl.gz` | `f7af4cf52c333a6b1ac0036796f52978008c89c7aa2756f98b4c295e053b5469` |
