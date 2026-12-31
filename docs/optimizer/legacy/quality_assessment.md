# Assessing recommendation quality

[Optimizer overview](README.md) · [Financial rules](functional_specification.md) · [Search and validation](technical_specification.md)

A valid basket can still miss a better trade. Investigate **permission**, **discovery** and **ranking** separately. Use synthetic inputs for automated work. Keep real portfolio data, credentials and private exports out of fixtures and reports.

## Why did a trade not appear?

| Question | Evidence to check |
| --- | --- |
| Was it allowed? | Lot classification, exact basis, full-exit intent, harvest thresholds, wash history, required clearances and replacement rank. |
| Could it be funded? | Settled cash at each step, shared purchases, order slots, band bounds, remaining budgets and the no-gain comparison. |
| Did the search try it? | Screening, shortlisted variants, tax regions, solver quantities and repairs. A full shortlist alone does not explain an omission. |
| Did it survive rounding? | Re-evaluate each 0.001-share SELL allocation and funded 0.001-share BUY. A smaller harvest may now fail the minimum or leave its replacement unfunded. |
| Did it beat the alternative? | Compare validated baskets at the [first differing priority](technical_specification.md#ranking-valid-baskets). Show the economic trade-off, not just a score. |

**Known limitation:** Completing all scheduled regions does not explore every lot combination or quantity. For example, a zero-added-tax ceiling can leave a better quantity undiscovered even for the same lots. A hand-built alternative is evidence only after independent validation under identical rules.

## Comparing two searches

1. **Use the same inputs.** Match holdings, prices, policy, trade date, review size, selected groups, remaining allowances and wash evidence. Identify the fixture and versions being compared. Keep synthetic cases separate from observations on real portfolios.
2. **Define the alternatives.** State which lots, tickers, quantities and limits each search can consider. Include no trade where applicable. Account for 0.001-share sales and purchases. Count distinct baskets after consolidating equivalent orders.
3. **Report coverage.** Record attempts, omissions, failures, stop reason, limits and wall time. An exhausted finite reference proves an optimum only inside its stated domain. A cutoff or larger search yields a best-known result. A shared validator checks consistency, not independent correctness of tax or accounting semantics.
4. **Compare exact outcomes.** Retain both canonical baskets and independent validation results. Evaluate the same financial limits and ranking on both. Exclude incompatible or out-of-domain results from exact denominators and report how many were excluded.

### What to publish

- **Missed feasibility:** among complete comparable cases with a feasible reference, count cases with no validated feasible production result in the domain.
- **Missed improvement:** among complete comparable cases with both an exact reference optimum and a feasible production result in the domain, count strictly worse production results. Ties are not misses. Report numerator and denominator; no denominator means unavailable.
- **Economic gaps:** show signed production-minus-reference differences for band gap, stock retired, incremental tax, estimated benefit, gross gains, trading cost, maximum sleeve, ticker and sector drift, orders and lots. Give raw case values, sample counts, nearest-rank 95th percentile and maximum absolute gaps by unit. Never combine dollars and percentages into one unexplained score.
- **Performance:** report timing distributions and stress coverage separately from financial outcomes. Do not turn benchmark timings into application deadlines or test gates.

## Inspecting saved decision diagnostics

In the app, reopen **Activity → Optimizer run** to inspect frozen assumptions. See [read-only API instructions](../../../README.md#review-recent-optimizer-runs). For private diagnostics, generate isolated synthetic databases from `backend/`:

```sh
scratch=$(mktemp -d)
uv run pytest tests/test_optimizer_api_integration.py -k optimizer_diagnostics --basetemp "$scratch"
find "$scratch" -name optimizer-diagnostics.sqlite3
```

Open only these synthetic databases read-only. Inspect the saved publication with:

```sql
SELECT id, json_extract(metrics, '$._decision_diagnostics') AS evidence
FROM optimizer_run;
```

- A successful selection replaces the saved evidence; a rejected selection does not. Older rows may lack it. Revision metadata is not proof of a clean checkout. Diagnostics are not an API or extra solve.
- Read `screening`, each variant's `sell_pass` and `winning_shortlist_final_counts`. SELL counts are lots; BUY counts are ranked candidates. Ticker counts are distinct within a row, not additive across stages. Use untyped subtotals because types overlap.
- A pruning reason describes the first failed check for a trigger and its clearances. It cannot prove that relaxing that check would select the trade. Distinguish rank choice from lack of order capacity.
- Trace `winning_region.solver_quantities` through repair and final validation. Samples are bounded: check truncation and skipped-region counts separately. A truncated sample is not necessarily an incomplete search.

## Checking IVV coverage

For an offline synthetic check run `uv run pytest tests/test_ivv_transition.py` from `backend/`. It exercises provider parsing, cache publication, optimization and reopening without live calls.

**Owner only:** For a current-schema local database, the [alignment report](../../../backend/scripts/report_us_alignment.py) reads aggregate gaps without migrating, refreshing or creating runs:

```sh
uv run --offline python -m scripts.report_us_alignment "${XDG_DATA_HOME:-$HOME/.local/share}/portfolio-optimizer/portfolio.sqlite3"
```

A null comparison is not a zero gap. Real provider and broker verification requires a human.
