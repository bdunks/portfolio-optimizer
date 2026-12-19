# Direct stocks vs IVV

**Phase B · `m-020` · `d-0081`, `d-0082`.** The individual stocks approximate IVV. VTI and ITOT are possible transition purchases, not the benchmark for what remains. A comparison of the entire US sleeve answers a different question.

## How to use it

1. **Refresh ETF Look-Through** in Overview manually refreshes ITOT and IVV through the existing iShares adapter. Optimization and review use SQLite only. No classification file, new provider or automatic download is required.
2. Review the gross gain and incremental tax caps and explicitly enable **full exit** in Policy. The default is hold. An ETF percentage does not authorize stock sales.
3. In Recommendations, compare the remaining direct stocks for no trade, cash only, loss-first and the proposed basket. Positive gaps are overweights, negative gaps are underweights. The date is the fund holdings date, not download time. The largest gap can change names between baskets.

The optimizer favors trims of overweight tickers and sectors alongside tax efficiency. It warns when an absolute ticker gap grows beyond 1 percentage point or a sector gap grows beyond 2 points. These are **not sale limits**. A small remaining book can be concentrated even when the dollar risk is shrinking. The last sale completes the exit; no percentage is meaningful at zero.

## Data and limitations

- Divide each eligible equity's market value by the total positive equity market value in that fund, not the rounded `Weight (%)` column. The manual cache preserves provider dates, aggregate weights, listing sectors and publication revisions. Do not renormalize missing weights.
- Divide a direct position by the value of **all remaining individual stocks**, excluding cash and every ETF, including VB and VXF. Keep share classes separate. A ticker without a published IVV weight has no observed target in the comparison. This is not proof of index membership or exclusion. Unheld constituents require no matching exercise.
- Use IVV sector labels for unambiguous securities only. Display unknown-sector dollars separately; keep them in the denominator. Sector weights can therefore be understated. Size is not needed. No data from an ETF purchase or retained fund is required to evaluate a stock sale.
- A partial comparison or holdings older than the existing 95-day freshness window gets a short warning. Without usable IVV weights, use tax economics and show the comparison as unavailable. Invalid publications still leave the last good cache intact. A refresh invalidates changed run inputs for publication and re-solve, not historical results.
- Sync Portfolio publishes validated holdings atomically. When an individual lot read fails or returns nothing, Overview warns about the excluded positions at sync time. The analysis describes the published book; there is no second completeness flag or additional sync-age requirement. Missing prices, invalid lots, unclassified instruments and other independent safeguards still apply.

## Offline verification

From `backend/`, run `uv run pytest tests/test_ivv_transition.py`. The test serves synthetic CSVs through a mock HTTP transport, publishes to temporary SQLite, runs the real optimizer and reopens the saved result. The fixture uses 400 individual stocks, one protected VB holding, 2,406 lots, 500 IVV rows and 3,000 ITOT rows. All `Weight (%)` values are zero on purpose. The opening direct book is $1 million with 37% technology versus IVV's 23%, and one unmatched $975 position. This is functional verification, not a search-quality benchmark or a claim about actual holdings.

## Local calibration check (owner only)

To inspect an existing current-schema SQLite database on your own machine, from `backend/` run:

```sh
uv run --offline python -m scripts.report_us_alignment data/portfolio.sqlite3
```

The [report](../backend/scripts/report_us_alignment.py) opens the supplied database read-only and reports aggregate gaps without names, balances or account identifiers. It does not migrate, refresh, contact providers or create runs. `alignment: null` is not a zero gap. Real iShares and broker verification remains a human step.
