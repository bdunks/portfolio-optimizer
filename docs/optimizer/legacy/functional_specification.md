# Optimizer financial rules

[Overview](README.md) · [Technical specification](technical_specification.md) · [Application policy](../../01_functional_specification.md#2-configurable-allocation-and-tax-policy)

A recommendation is a funded set of trades for a single date. **Check permission first, then compare outcomes.** These rules apply to the actual quantities in the final basket, including recalculations after you change groups.

## Which lots can be sold?

| Holding | Permission |
| --- | --- |
| Strategic ETF at a gain or breakeven | Hold, even outside its band, at zero target, after a rank change or when losses would offset the gain. |
| Strategic ETF at a loss | Require a material loss, positive marginal tax benefit and a valid replacement unless the target is zero. |
| Completion fund, including VB or VXF | Hold regardless of gain or loss. Count its exposure in the US allocation, not as direct stock. |
| Individual stock | Hold unless **full exit** is explicitly saved. Then every directly held stock is in scope, including underweights and off-index names. Partial sales and deferral are allowed. |

Check **each lot**, not the order total. A loss on one lot cannot make a protected gain lot eligible. Apply the [wash-sale rules](../../01_functional_specification.md#3-wash-sale-and-cost-basis-semantics) to every required sale. If clearing a recent purchase would violate a protection, skip the entire harvest.

Prefer exact full-lot exits when financial outcomes are otherwise comparable. Round partial sales to the nearest **0.001 share** per broker lot without exceeding its remaining balance. Omit zero sales and empty groups. There is no minimum SELL notional. Fund BUYs in **0.001-share** increments from actual proceeds and available cash. Repair and recheck all constraints before comparing baskets; never use finer SELL quantities to make a trade fit.

### Is the ETF loss worth harvesting?

1. Test the loss on the quantity actually sold against **both** enabled minimums: dollars and percentage of marked sale value. Zero disables that test. These minimums do not apply to DI sales.
2. Compare modeled tax with and without this harvest, keeping all other sales fixed. Require a saving. An ETF loss can offset a stock gain even when the basket adds no tax. A loss with no further modeled benefit is not enough.
3. For a nonzero target, restore the sold exposure with a funded replacement in the same sleeve, allowing only BUY rounding. A token purchase does not qualify. A qualifying zero-target loss exit needs no buyback.

The retained-loss target caps discounted credit for future losses carried forward. It is neither a harvesting quota nor a limit on losses realized.

## Where does cash go?

- Start with spendable balances. Count deposits and dividends once, never forecast receipts. Respect the cash sleeve and settled purchasing power throughout the proposed order sequence.
- Reserve required replacements first. Pool remaining cash and DI proceeds across sleeves. Repair breached bands before fine-tuning underweights. Report any remaining shortfall rather than forcing a sale.
- Buy at most one ETF per sleeve: the first saved candidate not excluded by an executed or proposed wash restriction. Never skip a rank for price availability, tradability, score, funding or rounding. When a restriction ends, resume the preferred ticker without selling the retained fund merely because its rank changed.

**Example:** A sleeve targets 40% with a ±2 percentage point band. At 39% it may move anywhere from 38% to 42%. At 36% it may stay at 36% or improve up to 42%, but not fall further. No point in this range grants permission to sell.

## When is a stock gain worthwhile?

Full exit means an eventual balance of zero individual stocks. It does not require liquidation today. There is no separate gain switch. Compare the gain-enabled basket against the **best validated no-gain basket** on the same inputs, not simply against doing nothing.

| Additional direct stock retired | Gain decision |
| --- | --- |
| $1,000 or more | Passes the progress test. |
| Less than $1,000, but positive and finishes the exit | Also passes. |
| Anything else, or no valid no-gain comparison | Reject the gain. |

Both [financial ceilings](../../01_functional_specification.md#22-tax-transition-and-review-settings) still apply, including remaining transition allowances. Spending unused allowance is not an objective.

**Example:** If a loss-first basket retires $800 and a funded no-gain alternative retires $1,300 with the same band result, compare against $1,300. Retiring $1,800 adds only $500. Unless that completes the exit, the gain fails.

## How is progress measured?

Report stock dollars sold at frozen prices, their share of opening stock value, remaining stock dollars and names fully exited. New cash, ETF swaps and fund appreciation do not count. Report approved ETF share, completion funds and net transfers out of US equities separately.

### Reading IVV gaps

Use **Refresh ETF Look-Through** in Overview to update the cached comparison. In Recommendations compare no trade, cash only, loss-first and the proposed basket. The date is the fund holdings date, not the download date.

- Compare each ticker and sector with IVV using **all remaining individual stocks** as the denominator. Exclude cash and every ETF, including new purchases. Keep share classes separate. Positive gaps are overweights; negative gaps are underweights.
- Favor tax-efficient trims of overweights. Warn only if an absolute gap grows **and** ends above 1 percentage point for a ticker or 2 points for a sector. Never veto a sale on this basis.
- Show unknown-sector dollars and flag partial or stale coverage. Missing IVV data does not block an otherwise valid sale. At zero stocks report completion, not percentages.

**Example:** A $7,000 stock in a $100,000 direct book weighs 7%. If IVV holds 5%, the gap is +2 points. Selling $10,000 of other stocks raises the weight to 7.78% and the gap to +2.78 points. The warning concerns concentration, not a failed exit.

## Which basket is recommended?

Compare no trade, cash only, loss-first and joint gain/loss alternatives. Prefer less drift outside bands, then more stock retired, lower added tax, lower gross gains, better alignment and fewer trades. See the [exact comparison order](technical_specification.md#ranking-valid-baskets).

Recommend the best permitted result found. Report what was skipped and distinguish **no improvement** from an inconclusive search. Changing selected groups requests a recalculation for those sales, not a new unrestricted recommendation. See [review and batching](../../01_functional_specification.md#41-trade-groups-batching-and-review).
