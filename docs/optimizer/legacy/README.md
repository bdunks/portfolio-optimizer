# How the optimizer chooses trades

**Use cash to rebalance. Harvest losses that save tax. When you opt in, move out of individual stocks tax-efficiently.** The optimizer proposes a basket for one account and trade date. It never places orders.

## What can fund a purchase?

| Source | Rule |
| --- | --- |
| Spendable cash | Use available balances, including deposits and dividends already received. Respect the cash allocation and settlement limits. |
| Strategic ETF | Sell only a qualifying loss lot with a demonstrated tax benefit. Normally, replace the exposure in the same sleeve. Hold gains and flat lots. |
| Completion ETF, including VB and VXF | Hold, even at a loss. |
| Direct-indexing (DI) stock | Hold by default. With **full exit** enabled, prefer loss and flat lots. Gains must pass the progress test and both financial limits. |

**A drift band tells the optimizer where to put money, not what it may sell.** After funding required replacements, DI proceeds join available cash. They need not stay in US equities. Purchases follow the saved ETF order in each sleeve, subject to wash-sale restrictions.

## What wins when goals conflict?

First discard baskets that violate a rule, including wash restrictions, funding, allocation bounds or the separate ceilings on gross gains and added tax. Then compare the remaining baskets **in order**:

1. **Reduce the total gap outside allocation bands.** Fixing a breach matters more than moving an in-band sleeve closer to its target.
2. **Retire more individual-stock dollars.** Buying ETFs with new cash can change the portfolio mix, but earns no exit credit.
3. **Prefer lower added tax, then lower gross gains.** Harvesting the biggest loss is not a goal in itself.
4. **Break ties with alignment and simplicity.** Consider the largest remaining stock-weight gap versus IVV, then distance from sleeve targets, then fewer orders, lots and partial sales.

**Gain test:** Compared with the best validated no-gain basket, realizing gains must retire at least $1,000 more stock or finish the exit with positive additional progress.

The optimizer compares doing nothing, using cash alone and eligible trades. If nothing improves the result, **no trade is a valid recommendation**. The search finds the best eligible basket it examined, not a guaranteed global optimum.

## How to read a recommendation

- **An allocation is still outside its band.** If a sleeve needs $5,000 and only $2,000 is available, the plan can leave a $3,000 shortfall. It cannot sell a profitable ETF just to close the gap.
- **A stock sale widens an IVV gap.** IVV measures the mix of the remaining individual stocks, not the entire US sleeve. A worsening gap can trigger a warning without blocking a sale.
- **A gain costs no added tax.** An offsetting loss may explain that result. The gain still uses gross-gain allowance.

## Read more

- [Financial rules and examples](functional_specification.md) — sale permissions, gain hurdle, funding and IVV warnings.
- [Search and validation](technical_specification.md) — calculations, comparison order and safeguards.
- [Assessing recommendation quality](quality_assessment.md) — how to investigate surprising results and compare alternatives.
- [Application workflow](../../01_functional_specification.md#4-application-screens) — review, replan and track provisional budgets.
