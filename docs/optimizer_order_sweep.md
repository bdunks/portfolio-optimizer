# How much is a larger order budget worth?

**C4 · t-0243 · supplemental offline study.** [Frozen plan](optimizer_search_plan.md#c4-supplement--order-size-separate-owner-approval-t-0243) · [12 inputs](evidence/optimizer-order-inputs.jsonl) · [50 observations](evidence/optimizer-order-sweep.jsonl.gz) · [driver](../backend/tests/optimizer_order_sweep.py) · [Phase C report](optimizer_search_results.md)

**Follow-up:** the timeouts below are at 10 and 60 seconds. The [300-second trials, tax breakdown and sequential comparison](optimizer_order_sequence.md) subsequently recovered both book-wide results.

**Interim recommendation, superseded by the [C4 disposition](optimizer_search_results.md):** Keep 12 as the manual review default, not as a permanent maximum. There was no economic plateau at 12, 20, 50 or 100 on these two synthetic books. But raising the limits alone would make many requests return nothing. Keep the production deadline and settings unchanged. If separately authorized, first test a fast, funded loss-first basket against the existing search, with 12 as the control and 50/100 as larger targets. Treat 100 as a test point, not a selected upper bound.

## What changes at the same order count?

The current default is **10 SELL tickers / 20 SELL lots / 12 consolidated orders**. A SELL can include many lots. On these books there are only two possible BUY tickers, so changing the order limit alone above 12 cannot help with the other caps in place. Per-run settings can only tighten the saved policy. No policy was changed here.

The unchanged solver retired **$8,334 → $29,587** on 4602500 and **$39,813 → $91,084** on concentrated 4602503 just by lifting both SELL caps while keeping 12 orders. That used **72 lots instead of 20**, with 12 instead of 10 orders. The first book closed 12 names but gave up $156 of modeled tax benefit and realized $1,245 of gains. The second improved modeled tax by $1,525. This comparison measures the SELL caps **together**, not each in isolation. Both 10 s passes agreed on each book. The four default results matched C3 A's exact legs and economics.

## How much does more order capacity add?

Keep the SELL caps nonbinding at 460 tickers and 2,500 lots. Compare two distinct methods: the **current solver** and a **separate loss-only construction**. The latter groups whole loss/flat lots by ticker, ranks the groups by marked dollars, and makes room for funded BUYs. It is one independently validated feasible basket per input, not a timed solver win or a claim of optimality. Each row is a fresh solve or construction, not part of a larger plan. Dollar figures are direct stock sold, not profits, proceeds net of purchases or tax savings.

| Order limit | 4602500 solver | 4602500 loss-only | 4602503 solver | 4602503 loss-only |
| --- | ---: | ---: | ---: | ---: |
| Default 10/20/12 | $8,334 | $8,335 | $39,813† | $41,670 |
| 12 | $29,587 | $25,001 | $91,084 | $85,420 |
| 20 | $48,124 | $41,252 | $107,151‡† | $106,254 |
| 50 | $113,354‡ | $95,590 | $124,139‡† | $166,422 |
| 100 | $125,447‡ | $178,928 | $139,648‡† | $249,764 |
| Book-wide (462) | Timeout | $649,755 | Timeout | $723,091 |

**‡** Finished only under the 60 s offline ceiling. Solver amounts without ‡ finished at 10 s. **†** The original gain basket passed against the solver's own loss-first result, but would **not** qualify against the stronger independent comparison. These are observations, not recommendations. On 4602503 it retired $1,857 **less** than loss-only at default, only $897 more at 20, and $42,283 / $110,117 less at 50 / 100. None finished the stock exit. The required improvement is $1,000 unless the last positive balance is retired. The remaining gain results cleared that comparison. The two methods were not combined in the timed runs.

- **Holding method constant:** from 12 to 20 to 50 to 100 orders, the loss-only baskets added $16,251 / $54,338 / $83,338 on 4602500 and $20,834 / $60,168 / $83,343 on 4602503, step by step. All these wider loss-only baskets had **zero gross gains and the same $925 modeled tax benefit**. The improvement is faster stock retirement and better allocation, not an ever-growing current tax saving.
- **Why the solver appears to flatten:** every completed wider solver result used all its orders for SELLs and bought nothing. At 100 both ended at 12% cash (the upper band), with international still 30 percentage points below target. The independent baskets used **99 SELLs and one VXUS BUY**. They retired $53,481 / $110,117 more, reduced maximum sleeve drift to 23.33 / 19.29 pp and cost no additional tax. This is evidence of a missed choice, not proof that more computation alone would find it.
- **Book-wide is not a full exit.** The constructions traded 458 stocks plus VTI and VXUS, covering 1,419 lots each. They sold 57.58% / 58.00% of opening stock dollars, leaving $478,638 / $523,640. Every stock still had a balance. Sleeve drift fell below 0.001 pp, but on 4602503 the remaining stock sector gap rose from 2.125 pp at 100 to 6.911 pp book-wide (opening 9.225 pp). This is a real trade-off even though it did not trigger an opening-relative warning. Less manual entry would not remove review of hundreds of lots or execution risk. Trading cost here is modeled as zero; there was no fill or slippage test.

## Economics and exposure checks

500 = 4602500, 503 = 4602503. Negative incremental tax is a benefit; positive is a cost. Benefit is the negative of tax in every row. Cash is post-trade. Drift = maximum absolute sleeve gap; Tech = signed direct-stock Technology weight minus IVV. Both are in percentage points. The two synthetic sectors have opposite gaps. Opening Tech was +2.327 / +9.225 pp. No protected funds sold, no recorded wash reviews and no complete-name exits except the 12 on 500 at relaxed 12. Nonzero gains are shown rounded, never evaluated at rounded values.

| Book / cap | Solver SELLs / lots | Gross gain | Tax | Cash | Drift / Tech | Loss-only SELLs + BUYs / lots | Tax | Cash | Drift / Tech |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 500 default | 10 / 20 | 0 | −568 | 20,334 | 38.22 / +1.79 | 4+0 / 20 | −332 | 20,335 | 38.22 / +1.97 |
| 500 12 | 12 / 72 | 1,245 | −412 | 41,587 | 36.37 / +0.37 | 12+0 / 60 | −925 | 37,001 | 36.77 / +1.62 |
| 500 20 | 20 / 120 | 1,800 | −797 | 60,124 | 34.75 / −0.91 | 20+0 / 95 | −925 | 53,252 | 35.35 / +1.64 |
| 500 50 | 50 / 300 | 1,800 | −925 | 125,354 | 30.00 / −5.79 | 49+1 / 211 | −925 | 91,632 | 30.61 / +1.75 |
| 500 100 | 100 / 359 | 0 | −925 | 137,447 | 30.00 / −2.98 | 99+1 / 411 | −925 | 91,632 | 23.33 / −1.17 |
| 500 all | — | — | — | — | — | 458+2 / 1,419 | −925 | 114,542 | <0.001 / +0.51 |
| 503 default | 10 / 20 | 1,622 | +600 | 51,813 | 35.90 / +7.05 | 5+0 / 20 | −925 | 53,670 | 35.75 / +6.95 |
| 503 12 | 12 / 72 | 1,800 | −925 | 103,084 | 31.84 / +4.04 | 11+0 / 41 | −925 | 97,420 | 32.29 / +4.39 |
| 503 20 | 20 / 120 | 1,800 | −925 | 119,151 | 30.57 / +3.04 | 19+1 / 79 | −925 | 101,099 | 30.64 / +3.64 |
| 503 50 | 50 / 216 | 1,800 | −925 | 136,139 | 30.00 / +1.95 | 49+1 / 205 | −925 | 101,099 | 25.88 / +4.66 |
| 503 100 | 100 / 600 | 1,791 | −925 | 151,648 | 30.00 / +0.93 | 99+1 / 405 | −925 | 101,099 | 19.29 / +2.13 |
| 503 all | — | — | — | — | — | 458+2 / 1,419 | −925 | 126,374 | <0.001 / +6.91 |

**Warnings are advisory.** On 500 the solver's 50- and 100-order results crossed from overweight to underweight and increased the absolute sector gap by 3.462 and 0.653 pp vs opening. These were the only IVV warnings. On 503, at 100 the loss-only result improved retirement but had 1.198 pp more sector gap than the solver. No ticker warning; even the largest remaining book-wide ticker gap was 0.994 pp. See `d-0081`/`d-0082`.

**Signed differences, solver minus separate loss-only** (each matched setting once; both solver passes identical). Δ benefit = −Δ tax, Δ fees = 0. Exposure columns compare maximum absolute gaps, not the same name in each basket. Nearest-rank p95 of absolute differences is also the worst for n=10.

| Book / cap | Δ sold $ | Δ tax $ | Δ sleeve pp | Δ sector pp | Δ ticker pp |
| --- | ---: | ---: | ---: | ---: | ---: |
| 500 default | −0.40 | −235.79 | +0.00003 | −0.186 | 0 |
| 500 12 | +4,585.39 | +512.77 | −0.400 | −1.254 | 0 |
| 500 20 | +6,871.64 | +127.70 | −0.600 | −0.728 | 0 |
| 500 50 | +17,763.53 | 0 | −0.607 | +4.040 | 0 |
| 500 100 | −53,481.14 | 0 | +6.669 | +1.810 | 0 |
| 503 default | −1,857.32 | +1,525.00 | +0.147 | +0.105 | −0.002 |
| 503 12 | +5,663.33 | 0 | −0.448 | −0.346 | +0.005 |
| 503 20 | +897.28 | 0 | −0.071 | −0.605 | +0.549 |
| 503 50 | −42,282.78 | 0 | +4.119 | −2.710 | +0.535 |
| 503 100 | −110,116.52 | 0 | +10.714 | −1.198 | +0.405 |
| Absolute p95 / max | 110,116.52 | 1,525 | 10.714 | 4.040 | 0.549 |

## Time versus capacity

**10 s: 10/24 timely; 60 s: 10/14 timely on the cutoffs.** Unlike C3, the longer measurement gave a single solver call up to 58 s before the validation reserve, not more 10 s attempts. No incumbent was returned by the cutoffs. Timeout means unknown, not zero benefit, infeasibility or a no-trade recommendation.

Seconds through independent validation and cleanup or timeout/reap. Each cell is **median / p95 (= max)** of two passes, both successful or both cut off (×). First independent acceptance matched final time at the shown precision on successes; none on failures. A dash means no longer run was called for.

| Limit | 500 at 10 s | 503 at 10 s | 500 at 60 s | 503 at 60 s |
| --- | ---: | ---: | ---: | ---: |
| Default | 4.066 / 4.141 | 4.812 / 5.173 | — | — |
| 12 | 6.137 / 6.190 | 8.232 / 8.782 | — | — |
| 20 | 9.109 / 9.201 | × 8.018 / 8.021 | — | 9.699 / 9.729 |
| 50 | × 8.014 / 8.017 | × 8.018 / 8.019 | 18.472 / 18.615 | 17.956 / 18.467 |
| 100 | × 8.017 / 8.018 | × 8.015 / 8.019 | 29.517 / 29.789 | 32.916 / 34.885 |
| Book-wide | × 8.020 / 8.021 | × 8.021 / 8.024 | × 58.022 / 58.023 | × 58.025 / 58.029 |

The 8 s worker cutoff reserves 2 s for the owner. On 503 at 20, even the longer run's first pass needed 8.58 s through worker cleanup despite finishing validation before 10 s. An unchanged 10 s supervisor cannot count that as a success. Relaxed 12 already exceeded the 8 s p95 target on 503. All 12 loss-only constructions validated separately (construction through validation and recording preparation: median 1.122 s, worst 2.678 s). They did not perform the required full search and comparisons. Do not add their times to successful solver jobs and infer a production guarantee.

## Audit and limitations

- 2026-12-19 16:03:49–16:14:35 UTC. Slot 644.060 s including per-cell saves. All 12 witnesses, 24 initial and 14 conditional jobs completed or timed out as recorded, no omissions or retries. Forward and reverse passes, same locked host, versions and thread limits as C3. Sampled one-minute load 1.30–2.19 on 8 logical CPUs; preflight I/O wait 77%, 10 s full I/O pressure 81%. **Timing is descriptive only.** No HTTP, persistence, live data or broker action.
- The archive contains one JSON line per observation in monotonic `offset` order. `seconds=0`: `legs` and `owner` for a separate witness. `10` or `60`: inspect `jobs[0].candidate` and `owners[winner]` when timely, plus `native:loss` when present. `sha` joins the manifest. Exact amounts are rational strings. The same owner validator is independent of the solver, not a second tax model. Solver accuracy and expression-size warnings occurred. All returned solver winners had complete tax-region status, **not** exhaustive quantity coverage. Both exact miss rates unavailable (0/0). Neither frequency nor runtime generalizes from two synthetic portfolios.
- The [plan](optimizer_search_plan.md) records the measured driver hash. The driver subsequently acquired type assertions, a 300 s option and support for continuing from partially sold lots and international holdings. Recover the original measured bytes without modifying the worktree: `patch -s -o - backend/tests/optimizer_order_sweep.py < docs/evidence/optimizer-order-original.patch | sha256sum`. No trial was repeated.
- Verified all 50 observation IDs, input digests, pass order, paired legs/economics, applicable limits, validation status, timeout exclusions and worker cleanup. Archive SHA-256 `bfcd06485dcb16d2bdc81058d04cbfd566fc1b90f8fae00dd12b6e22518bc9d8`. Source/input hashes and reproduction command are in the plan. `d-0070` separates search, review and time. This is an experiment, not a change to those policies. Owner disposition remains open; `t-0244` still requires human review of `t-0234` and separate authorization.
