# Historical experiment: IVV vs whole-US trim suggestions

**Offline comparison · `m-020` / `t-0235`–`t-0236` · synthetic holdings, not recommendations.**

**Not the current policy.** These five small examples asked which approach best approximated the entire US sleeve. ITOT plus low-tax candidates matched the guided result in that experiment. The owner later clarified the goal: limit concentration in the remaining direct stocks. `d-0081` replaces `d-0076`. See [current IVV guidance](optimizer_exposure_coverage.md).

## What the dollars mean

Each example starts with $100 in US equities. The illustrative ITOT holds 40% A, 40% B and 20% C. The completion fund (VB) holds only C. Illustrative IVV holds A and B equally. These **are not** actual fund compositions. A, B and C are separate tickers in different sectors. Size is unknown.

Active share is half the sum of absolute differences between actual and reference security weights **within US equities**. It measures holdings, not future returns. A 4% gap on $100 means $4 is in different securities from the reference. Check each ticker and sector too, not just this total.

### How much does allowing gains buy?

Opening holdings: $40 A, $40 B and $20 VB. Replace the indicated direct stocks with the same dollar amount of ITOT. Keep VB throughout. The target is 40/40/20.

| Hypothesis | Stocks retired / $80 | Actual A / B / C (%) | Active share | Gross gain | Modeled tax change |
| --- | ---: | --- | ---: | ---: | ---: |
| No change | $0 | 40 / 40 / 20 | 0% | $0 | $0 |
| $5 A at a loss | $5 | 37 / 42 / 21 | 3% | $0 | −$0.15 |
| $20 A at a loss | $20 | 28 / 48 / 24 | 12% | $0 | −$0.60 |
| $10 A and $10 B | $20 | 38 / 38 / 24 | 4% | $5 | +$0.60 |

Compared with $5 of loss-only retirement, the mixed example retires $15 more at $0.75 higher modeled tax. Compared with the same $20 of retirement at a loss, it costs $1.20 more but leaves much smaller ticker and sector deviations. **No tolerance is selected by this example.**

The remaining direct book in the last row still matches IVV exactly. But VB alone already supplies all $20 of C targeted by ITOT. Buying $20 of ITOT adds $4 of C. That leaves a **negative $4** residual target for direct C; selling more A or B cannot erase it. If the required tolerance rules this out, report the limit, not a VB sale.

### Concentration, dilution and money leaving US equities

- **Concentrated:** $60 A, $20 B, $20 VB. Converting $20 A to ITOT leaves 48/28/24 versus 40/40/20. Active share improves from 20% to 12% and the A overweight falls from 20 to 8 percentage points. But C goes from on target to 4 points overweight. Improvement in the average does not authorize that change.
- **Outside cash:** add $100 of existing cash to ITOT instead. The US sleeve grows from $100 to $200, A rises from $60 to $100 against an $80 target, and active share falls from 20% to 10%. The $20 A overweight is unchanged; no stock was retired.
- **Outflow:** from the balanced opening, remove $20 A without a US purchase. The new $80 US target is $32/$32/$16; actual holdings are $20/$40/$20. C is now $4 overweight even though VB never changed.
- **Completion-heavy:** $30 A, $30 B, $5 C and $35 VB. Retained VB alone exceeds the $20 target for C. Even removing all direct C leaves excess. A complete exit and a tight alignment goal can conflict.

## Matched $20 comparisons

Each column reports **whole-US active share / incremental tax in dollars** for its chosen hypothesis. Negative tax means a benefit. Compare columns on these common outcomes, never on the proxy score.

| Case | Opening A/B/C/VB ($) | Start | ITOT only | IVV only | IVV-guided | ITOT + low tax |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| balanced | 40/40/0/20 | 0% | 4% / +0.60 | 4% / +0.60 | 4% / +0.60 | 4% / +0.60 |
| concentrated | 60/20/0/20 | 20% | 12% / −0.60 | 12% / −0.60 | 12% / −0.60 | 12% / −0.60 |
| proxy-blind | 45/40/15/0 | 5% | 3% / +0.15 | 16% / −0.15 | 3% / +0.15 | 3% / +0.15 |
| extra-name | 37/38/5/20 | 5% | 9% / +1.125 | 9% / +0.60 | 9% / +0.60 | 9% / +0.60 |
| completion-heavy | 30/30/5/35 | 20% | 19% / −0.45 | 24% / +0.60 | 19% / −0.45 | 19% / −0.45 |

In **proxy-blind**, IVV favors selling $5 A and $15 C, leaving direct stocks 50/50 but whole-US holdings 48/48/4. ITOT favors $15 A and $5 B, leaving 38/43/19. In **extra-name**, expanding the B/C shortlist to include A changes $15 B + $5 C into $10 A + $10 B. Gross gain falls from $7.50 to $5 and tax falls by $0.525, at equal active share. Both alternatives worsen alignment relative to opening.

## Owner calibration

The original calibration was replaced by advisory warnings (`d-0081`). These examples are hypothetical, not eligible recommendations. The [local check](optimizer_exposure_coverage.md#local-calibration-check-owner-only) uses the current direct-stock definition.

## Method and reproduction

From `backend/`, run `uv run python -m tests.optimizer_alignment_comparison` and `uv run pytest tests/test_us_exposure.py`. See [fixtures](../backend/tests/us_exposure_cases.py), [comparison](../backend/tests/optimizer_alignment_comparison.py) and [coverage contract](optimizer_exposure_coverage.md).

- Deterministic fixture and comparison v2; no random seed. Account date 2026-11-13, $1 marks, one long-term lot per name. Basis per share: A $1.10, B $0.50, C and VB $1. US short/long rates 30%/15%, zero starting gains and carryforwards; gross gain/tax caps $20/$5. The toy broad-market weights and VB composition are local to the experiment. The direct comparison uses synthetic IVV data. No provider has been verified live.
- Fixed $20 ITOT purchase **only for this experiment**. Rank held stocks by excess dollars after that purchase, before assigning sales. Keep two names per signal, alphabetical ties. ITOT uses the whole sleeve; IVV uses only direct dollars against the remaining direct total. Guided uses the union; the low-tax control adds the highest-basis stock to ITOT's list. Minimize whole-US active share (stock-only for IVV alone), breaking ties by modeled tax, then enumeration order. These are experimental selectors, not approved policy priorities.
- Enumerate $0/$5/$10/$15/$20 per held direct name, no oversales, exactly $20 sold across at most two lots and two tickers; one consolidated BUY, three orders at most. The table counts distinct fixed-$20 baskets after filtering; each evaluated once and shared by methods. Opening and smaller loss examples are separate. The 2-second per-case limit and finite assignment bounds were not reached prematurely; all five grids exhausted.
- Exact accounting and tax use `evaluate_portfolio` and `evaluate_tax`. At the Phase A baseline (`c2e88f0`), the owner validator deferred **all 35** distinct conversion baskets. Reproduction under Phase B keeps the same hold policy; the separate [stock-exit tests](../backend/tests/test_stock_exit.py) explicitly enable full exit. This experiment does not run production search, establish thresholds or measure the owner's account.

| Case | Assignments | Distinct | ITOT / IVV / guided / low-tax counts | Seconds | Frozen input SHA-256 |
| --- | ---: | ---: | --- | ---: | --- |
| balanced | 25 | 5 | 5/5/5/5 | 0.0118 | `461517e77f4f6a29d366d026ac26c2d1cb5a5e15282ba4889531abca752361da` |
| concentrated | 25 | 5 | 5/5/5/5 | 0.0068 | `32d4b9f45fcd5d0a3301ffc6b3bb98787ac19d0c949cdaf32c2418dc1b61ec0b` |
| proxy-blind | 125 | 11 | 5/4/11/5 | 0.0148 | `8d8f07d1001d5b8b2e697c9252f4d9286d899b8c6f43e0fd3826fa40967e55d6` |
| extra-name | 125 | 7 | 2/5/7/7 | 0.0098 | `b7b189dbeb454af71bb6dfda06dcf86163a0d87bdbaa513b12930b6683267889` |
| completion-heavy | 125 | 7 | 2/5/7/2 | 0.0101 | `96f3a4b8b1278b599d90219b3f64e7e2cf37584a5360af821e56347fea0e47fa` |
