# Five minutes book-wide, or five batches of 20?

**t-0243 · C4 supplemental evidence, not implementation approval.** [Plan](optimizer_search_plan.md) · [earlier order sweep](optimizer_order_sweep.md) · [new observations](evidence/optimizer-order-sequence.jsonl.gz) · [same-day replay](../backend/tests/optimizer_order_sequence.py)

**Interim recommendation, superseded by the [C4 disposition](optimizer_search_results.md):** keep the short default for manual use. A separate, explicitly requested large-basket search is worth evaluating: a longer solve succeeded where 60 seconds failed. Do not quietly lengthen every request or remove review limits. For a 100-order target, reviewing 20 at a time was competitive on these synthetic books, but it was not equivalent to slicing up the 100-order result. A real review would need fresh state and decisions after each batch.

## 1. Book-wide at 300 seconds

One call per trial, not repeated starts. Same 460 positions, 2,500 lots, 462 possible orders, $1,800 gross gain and $600 tax ceilings. No result at 10 or 60 s in the earlier sweep. **Both 300 s passes on each book returned identical validated trades and economics.** This establishes a useful longer run, not the shortest possible deadline.

| Result | 4602500 | 4602503 (concentrated) |
| --- | ---: | ---: |
| Time, passes 1 / 2 | 144.145 / 147.456 s | 140.103 / 146.620 s |
| Direct stock sold / opening direct stock | $874,076.77 / 77.46% | $948,649.89 / 76.09% |
| Stock remaining | $254,316.80 | $298,081.32 |
| Complete stock exits | 59 | 38 |
| SELLs + BUYs / lots sold | 458 + 2 / 1,957 | 458 + 2 / 1,872 |
| Cash after VTI and VXUS purchases | $114,541.04 | $126,374.87 |
| No-gain stock sold | $649,755.31 | $723,090.98 |
| **Extra stock sold with gains** | **+$224,321.46 (+34.52%)** | **+$225,558.91 (+31.19%)** |
| Added gross gain / extra dollar sold | $1,800 / 0.802% | $1,800 / 0.798% |
| Incremental tax vs no trade / vs no-gain | −$925 / $0 | −$925 / $0 |
| Max sleeve drift | <0.001 pp | <0.001 pp |
| Tech vs IVV: opening → no-gain → solver | +2.327 → +0.510 → +0.676 pp | +9.225 → +6.911 → +8.821 pp |
| Largest absolute ticker gap: no-gain → solver | 0.200 → 0.390 pp | 0.994 → 1.897 pp |

The larger solver baskets included **every one of the 1,419 non-gain lots in exactly the same quantities** as the independent construction. They added 538 / 453 gain lots with little embedded gain per dollar sold. Gross gains rounded to $1,800 but were below the exact limit. They consumed $1,800 of net losses on each book without changing the modeled current tax benefit. Trading costs in this model were zero.

I favor the additional retirement under the approved priorities, with a specific warning on 4602503: six remaining direct stocks exceeded the 1 pp warning level, led by EQ003 (+0.80 → +1.90 pp). Its Tech gap improved vs opening but worsened by 1.910 pp vs no-gain. These are exposures of remaining direct stocks, not the whole account or eligibility vetoes. No IVV warning on 4602500.

## 2. Absolute and relative tax

Both books start with $1,200 net short-term and −$1,700 net long-term after YTD and prior carryforwards. Net **−$500** gives **T = −$185** before trading. At 37% short-term / 20% long-term, the $3,000 ordinary deduction leaves $2,500 of unused deduction. The fixture's $500 retained-loss target gives no extra discounted credit beyond that deduction. Thus the maximum further modeled benefit here is **$2,500 × 37% = $925**, once per path. A trade realizing $60,000 in losses does not produce a $60,000 deduction or a $60,000 tax saving.

Tables in dollars, rounded for display. **Post T** is the modeled capital-gain/loss tax component after trading, not an entire income-tax bill or refund. **Δ tax** = post T minus doing nothing; negative saves tax. **Δ / sold** divides that change by stock dollars sold, not by taxable gains. **vs default** compares tax with the current 10-ticker/20-lot/12-order solver result on that book. A negative percentage is not a statutory rate. **Excess loss** is the ending net capital loss above $3,000 after the opening position and trades. It is not valued as cash here; no future tax years were projected.

Solver = what the worker returned against its own comparison. Loss = separately validated no-gain construction. Best = stronger eligible selection at each step. Default is distinct from relaxed 12. All = 462-order cap; 460 used. † Would not qualify against the stronger independent no-gain result; shown for diagnosis only. See [the original comparison](optimizer_order_sweep.md) for the 10/60 s split.

### 4602500

| Basket / cap | Stock sold | Gross gains | ST P/L | LT P/L | Net P/L | Excess loss | Post T | Δ tax | Δ / sold | vs default |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| solver default | 8,334.31 | 0.00 | −434.20 | −1,101.32 | −1,535.52 | 0.00 | −753.14 | −568.14 | −6.817% | 0.00 |
| solver 12 | 29,586.67 | 1,245.26 | −120.92 | −993.22 | −1,114.13 | 0.00 | −597.23 | −412.23 | −1.393% | +155.91 |
| solver 20 | 48,123.61 | 1,800.00 | −769.23 | −1,385.63 | −2,154.86 | 0.00 | −982.30 | −797.30 | −1.657% | −229.16 |
| solver 50 | 113,353.63 | 1,800.00 | −2,316.14 | −5,688.96 | −8,005.11 | 5,505.11 | −1,110.00 | −925.00 | −0.816% | −356.86 |
| solver 100 | 125,447.19 | 0.00 | −5,163.72 | −10,849.35 | −16,013.07 | 13,513.07 | −1,110.00 | −925.00 | −0.737% | −356.86 |
| solver all | 874,076.77 | 1,800.00 | −19,821.10 | −41,692.00 | −61,513.10 | 59,013.10 | −1,110.00 | −925.00 | −0.106% | −356.86 |
| loss default | 8,334.70 | 0.00 | −478.33 | −419.91 | −898.24 | 0.00 | −517.35 | −332.35 | −3.988% | +235.79 |
| loss 12 | 25,001.28 | 0.00 | −1,175.87 | −1,512.48 | −2,688.35 | 188.35 | −1,110.00 | −925.00 | −3.700% | −356.86 |
| loss 20 | 41,251.96 | 0.00 | −1,974.67 | −2,593.75 | −4,568.42 | 2,068.42 | −1,110.00 | −925.00 | −2.242% | −356.86 |
| loss 50 | 95,590.10 | 0.00 | −4,104.25 | −6,692.17 | −10,796.43 | 8,296.43 | −1,110.00 | −925.00 | −0.968% | −356.86 |
| loss 100 | 178,928.33 | 0.00 | −6,687.93 | −12,313.89 | −19,001.82 | 16,501.82 | −1,110.00 | −925.00 | −0.517% | −356.86 |
| loss all | 649,755.31 | 0.00 | −20,701.79 | −42,611.31 | −63,313.10 | 60,813.10 | −1,110.00 | −925.00 | −0.142% | −356.86 |
| best 5×20 | 187,467.22 | 1,800.00 | −5,947.20 | −11,005.57 | −16,952.77 | 14,452.77 | −1,110.00 | −925.00 | −0.493% | −356.86 |
| loss 5×20 | 173,928.56 | 0.00 | −6,485.33 | −11,915.52 | −18,400.85 | 15,900.85 | −1,110.00 | −925.00 | −0.532% | −356.86 |

### 4602503

| Basket / cap | Stock sold | Gross gains | ST P/L | LT P/L | Net P/L | Excess loss | Post T | Δ tax | Δ / sold | vs default |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| solver default† | 39,812.96 | 1,621.62 | 787.66 | 833.96 | 1,621.62 | 0.00 | 415.00 | 600.00 | 1.507% | 0.00 |
| solver 12 | 91,083.80 | 1,800.00 | −1,977.07 | −3,970.89 | −5,947.95 | 3,447.95 | −1,110.00 | −925.00 | −1.016% | −1,525.00 |
| solver 20† | 107,151.44 | 1,800.00 | −2,771.70 | −4,682.97 | −7,454.67 | 4,954.67 | −1,110.00 | −925.00 | −0.863% | −1,525.00 |
| solver 50† | 124,138.92 | 1,800.00 | −646.97 | −1,853.03 | −2,500.00 | 0.00 | −1,110.00 | −925.00 | −0.745% | −1,525.00 |
| solver 100† | 139,647.71 | 1,791.46 | −373.72 | −2,126.28 | −2,500.00 | 0.00 | −1,110.00 | −925.00 | −0.662% | −1,525.00 |
| solver all | 948,649.89 | 1,800.00 | −22,250.32 | −46,400.48 | −68,650.80 | 66,150.80 | −1,110.00 | −925.00 | −0.098% | −1,525.00 |
| loss default | 41,670.28 | 0.00 | −2,251.88 | −2,208.98 | −4,460.85 | 1,960.85 | −1,110.00 | −925.00 | −2.220% | −1,525.00 |
| loss 12 | 85,420.47 | 0.00 | −2,841.52 | −5,212.07 | −8,053.59 | 5,553.59 | −1,110.00 | −925.00 | −1.083% | −1,525.00 |
| loss 20 | 106,254.16 | 0.00 | −3,641.67 | −6,858.02 | −10,499.69 | 7,999.69 | −1,110.00 | −925.00 | −0.871% | −1,525.00 |
| loss 50 | 166,421.70 | 0.00 | −6,655.19 | −10,931.14 | −17,586.33 | 15,086.33 | −1,110.00 | −925.00 | −0.556% | −1,525.00 |
| loss 100 | 249,764.23 | 0.00 | −8,762.73 | −16,819.59 | −25,582.33 | 23,082.33 | −1,110.00 | −925.00 | −0.370% | −1,525.00 |
| loss all | 723,090.98 | 0.00 | −23,133.53 | −47,317.28 | −70,450.80 | 67,950.80 | −1,110.00 | −925.00 | −0.128% | −1,525.00 |
| best 5×20 | 243,097.60 | 0.00 | −8,587.09 | −16,396.56 | −24,983.65 | 22,483.65 | −1,110.00 | −925.00 | −0.381% | −1,525.00 |
| loss 5×20 | 243,097.60 | 0.00 | −8,587.09 | −16,396.56 | −24,983.65 | 22,483.65 | −1,110.00 | −925.00 | −0.381% | −1,525.00 |

## 3. Were smaller baskets subsets of the 100?

**Current solver: same stock names, different instructions.** Compare the original independently re-solved baskets. All smaller SELL names appeared in the matching 100, but no consolidated SELL matched exactly, and not a single common lot had precisely the same share quantity. Dollar overlap sums the smaller quantity sold from each identical lot ID at its frozen mark divided by smaller-basket stock sales.

| Book / order cap | SELL names in 100 | Lot IDs in 100 | Exact SELL orders | Same-lot dollar overlap |
| --- | ---: | ---: | ---: | ---: |
| 4602500 default | 10/10 | 20/20 | 0 | 82.80% |
| 4602500 relaxed 12 | 12/12 | 45/72 | 0 | 50.85% |
| 4602500 relaxed 20 | 20/20 | 76/120 | 0 | 53.17% |
| 4602503 default | 10/10 | 20/20 | 0 | 32.40% |
| 4602503 relaxed 12 | 12/12 | 72/72 | 0 | 19.66% |
| 4602503 relaxed 20 | 20/20 | 120/120 | 0 | 25.42% |

**Loss-only: yes for the relaxed SELLs.** Both books' 12- and 20-cap SELLs were exact subsets of the 100, including all quantities (60/95 lots on 4602500; 41/79 on 4602503). On 4602503 the 12 cap used only 11 orders, and the 20 cap also bought 244.90 VXUS vs 2,293.58 at 100. The complete 20-order list was therefore not identical to a subset. The separate constructions rank whole non-gain groups; the solver optimizes partial quantities again. Neither approach justifies truncating a larger plan.

## 4. Five 20-order reviews vs one 100-order review

Each step starts from the previous simulated fills at unchanged prices on the same date. Carry cash, settled buying power, per-lot balances and basis, acquisitions and losses for wash checks, and YTD ST/LT forward. Use **one shared** $1,800 gross-gain and $600 incremental-tax limit, never increasing a per-basket limit. Count every order, even repeated VXUS purchases. No broker, price movement, settlement delay, partial execution or slippage. One deterministic path per method per book; no claim of a globally best plan.

For each step, compare the unchanged solver, its validated comparisons and the separate loss-only result. Gains need at least $1,000 more retirement than the strongest no-gain result or a positive addition completing the exit. Rank permitted results by the same exact priorities, including repairing out-of-band sleeves before retirement dollars. Both best single 100s were the independent no-gain results, **not** the weaker raw 100-order solver outputs. This is an offline comparison, not a production workflow.

| Book / method | One 100 | Five 20s | Difference | SELLs + BUYs | Lots | Gross gain | Max sleeve drift: one → five |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 4602500 best qualifying | $178,928 | $187,467 | +$8,539 (+4.77%) | 96 + 4 | 436 | $1,800 | 23.33 → 22.59 pp |
| 4602500 loss-only | $178,928 | $173,929 | −$5,000 (−2.79%) | 96 + 3 | 399 | $0 | 23.33 → 23.77 pp |
| 4602503 both methods | $249,764 | $243,098 | −$6,667 (−2.67%) | 95 + 5 | 389 | $0 | 19.29 → 19.81 pp |

All single 100s in this table used 99 SELLs and one BUY. All paths saved $925 total and closed zero stock names. The extra purchases used slots otherwise available for stock sales; the 4602500 loss-only path also left one slot unused in round two. All 399 / 389 loss-only lot allocations matched the 411 / 405 in their single 100 counterparts in both lot ID and shares, leaving 12 / 16 allocations out. The mixed 4602500 path instead shared only 316 exactly sized allocations with the single 100.

| Cumulative stock sold | Round 1 | Round 2 | Round 3 | Round 4 | Round 5 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 4602500 best qualifying | $48,124 | $87,125 | $124,126 | $155,799 | $187,467 |
| 4602500 loss-only | $41,252 | $78,919 | $110,593 | $142,262 | $173,929 |
| 4602503 both methods | $106,254 | $144,756 | $179,759 | $211,430 | $243,098 |

- **4602500:** the first mixed batch consumed almost all the gain allowance, saved $797.30, and the next saved $127.70. The remaining rounds added no modeled tax benefit. The last four selections were loss-only. Vs one 100, the extra $8,539 sold came with $2,049 less excess loss and a worse absolute Tech gap (1.170 → 3.278 pp; opening 2.327 pp). Rounds four and five warned. The pure no-gain path warned in round two and finished at −0.771 pp.
- **4602503:** the first solver gain result added only $897 vs no-gain. Later solver results sold more than the independent construction but left larger total out-of-band gaps by using every slot for SELLs. The funded no-gain basket won each time. It took the entire $925 benefit in round one. Round two's Tech gap widened vs the prior round and warned; the final gap was +2.111 pp vs +2.125 pp in one 100. Excess loss was $599 less than in one 100.

## Reproduction and limits

- Same frozen synthetic data and Phase B baseline as the [plan](optimizer_search_plan.md). [Original archive](evidence/optimizer-order-sweep.jsonl.gz) supplies the first 20 and one-shot 100; all paired legs and economics agreed. [New archive](evidence/optimizer-order-sequence.jsonl.gz) SHA-256 `69a689b03e018ff690053588ffcba70f1ea43cf5dac00de4dc775a4bf879545f`. Its 24 records are four book-wide solves then 20 transitions (two methods × two books × five steps). Join opening IDs to the earlier archive, follow `same_witness` for identical states and `sha` → `after` for state transitions. No previously completed trials were repeated. See the plan for source hashes and commands. All 20 transitions replayed with exact cash, remaining holdings, budget and tax checks.
- 2026-12-19 16:50:02–17:00:55 UTC, 651.344 s slot, no retries or omitted cells. Four 300 s jobs, eight subsequent 60 s jobs, 12 new loss-only validations (four shared). All returned timely, fully reaped. Book-wide first validation and total median / nearest-rank p95 (= max) were 145.800 / 147.456 s and 143.361 / 146.620 s. The eight subsequent solver calls took median 6.685 s, p95/max 8.367 s. These are solver-through-validation times, not end-to-end times for selecting between methods or posting trades. The book-wide post-worker step took 4.67–7.06 s: a 2 s reserve alone would not guarantee validation near cutoff.
- One locked host, same versions and thread environment as the sweep. Preflight I/O wait 86%; sampled load 1.26–3.84 on eight logical CPUs. Timing is **descriptive**. Solver accuracy and expression-size warnings occurred. All new native winners had complete tax-region status, not exhaustive quantity coverage. No fees modeled, no protected-sale violations or recorded wash reviews. No exact enumeration: both miss rates unavailable (0/0).
- Book-wide solver minus loss-only, n=2: absolute p95/worst retirement $225,558.91, gross gain $1,800, tax/benefit/fees $0, max sleeve drift <0.001 pp, max sector gap 1.910 pp and max ticker gap 0.903 pp. Five batches minus single, four book-method pairs (two identical paths on 4602503): corresponding absolute p95/worst $8,538.89, $1,800, $0, 0.745 pp, 2.108 pp and 0.004 pp. Dollar differences use exact arithmetic before display rounding.
- No production setting or contract changed in this study. The later [planning decision](optimizer_transition_proposal.md) replaces the deadline proposal, not the observations. No integration before human review of `t-0234` and separate authorization.
