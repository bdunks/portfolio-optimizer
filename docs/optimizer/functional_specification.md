# Trading and portfolio rules

[Optimizer guide](README.md) · [Net gains and added tax](gains_and_tax.md) · [Choosing and comparing plans](choosing_a_plan.md)

A plan covers one managed account and one proposed trade date. It identifies the exact lots and quantities to sell and the purchases those sales and available cash support. A full portfolio review considers all eligible holdings. It does not authorize liquidation or place trades.

## What belongs in the portfolio?

Each sleeve represents one part of the allocation. Its policy sets the target, the permitted distance on either side of the target and the preferred ETFs in order. Targets including cash add up to exactly 100%. An ETF belongs to at most one sleeve's purchase list.

Individual US stocks and completion funds both contribute to the US allocation. Only the individual stocks count toward the stock exit. An unclassified holding still contributes to total account value. The plan waits for unresolved noncash holdings to be classified before recommending trades.

## Which lots can be sold?

The optimizer selects lots individually. For the same ticker it can sell one lot in full, take part of another and leave a third untouched. The total quantity alone does not describe the sale.

| Holding | Sale rule |
| --- | --- |
| Individual stock | Hold unless the full-exit goal is active. With that goal, all directly held stocks are candidates, including underweights and stocks outside the index. A sale at a gain also needs to pass the progress test. |
| Strategic ETF | Sell only lots that qualify for tax-loss harvesting. Add the proceeds to the shared cash pool. Never sell lots at a gain.                                                                                      |
| Completion fund, including VB and VXF | Keep the holding regardless of gain or loss. These funds are ineligible for purchases. |

A sale needs permission for the holding and for the particular lot. An underweight elsewhere in the portfolio does not grant permission to sell. A gain covered by losses still counts as a gain when deciding whether the sale qualifies.

The broker’s remaining shares, adjusted basis and adjusted acquisition date govern each lot. A full sale uses all remaining basis. A partial sale takes the same proportion of basis as the proportion of shares sold. The adjusted acquisition date determines the holding period on the proposed trade date. A short-term holding becomes long-term on the day after its first anniversary.

The plan uses the full remaining balance for a full sale and rounds a partial sale to the nearest 0.001 share within that balance. Purchases use 0.001-share increments. There is no minimum sale value. Zero quantities drop out. The same last-trade prices value opening holdings and proposed sales. All eligibility, funding and tax checks apply to the actual proposed quantities.

## When does an ETF loss qualify?

All three conditions apply to the proposed harvest.

1. **The sale is large enough.** The loss on the shares actually sold meets both enabled minimums for that lot, measured in dollars and as a percentage of their sale value. Zero disables the corresponding test. Neither minimum applies to individual stocks.
2. **The loss saves tax.** Compare estimated tax with and without this harvest while keeping the other sales fixed. The harvest must lower the estimate. Offsetting a stock gain can make a harvest worthwhile even when the combined plan adds no tax.
3. **The whole plan fits the allocation rules.** Check every sleeve after all sales and purchases, including cash. The plan can redirect some or all of the proceeds to other sleeves. A harvest has no required ETF pair, triplet or matching purchase.

For example, suppose the dollar minimum is $100. A proposed half-lot sale with an $80 loss fails even if selling the entire lot realizes a $160 loss. Another lot's $300 loss cannot make the smaller sale qualify.

## How do wash restrictions affect the choice?

The policy assumes dividend reinvestment is off and the managed account contains all relevant activity. It treats distinct approved ETF tickers as different investments for planning purposes.

- **Before a loss sale**, check the prior 30 calendar days of purchases of the same security. Every share acquired in that window must also be sold in full in the same trade group. If any required sale fails its own eligibility rule, the harvest cannot proceed.
- **On the loss-sale date and for the next 30 calendar days**, exclude purchases of that security. The restriction applies to proposed and executed losses. Show the triggering sale and the first eligible purchase date, day 31.
- **When history is incomplete**, apply known restrictions and flag affected trades for manual verification. A missing date alone neither proves a conflict nor clears the trade.

### Harvesting the same ETF over several weeks

The restriction applies to buying the ETF. Another eligible loss sale can occur during the restriction. Each sale starts its own window. For example, a loss sale on May 1 makes June 1 the first eligible purchase date. A second loss sale of the same ETF on May 8 moves that date to June 8.

If US equities remain overweight and emerging markets remain underweight, several separate plans can sell qualifying US ETF lots and direct cash to emerging markets. That leaves the sold ETF out of the purchases. Each plan uses the holdings, prices, tax benefit and wash history available on its trade date. A price trend alone never authorizes a sale or commits the account to another trade.

## When is a stock gain worthwhile?

Full exit is an explicit goal of eventually holding no individual stocks. It allows partial sales and deferral. Until that goal is selected, individual stocks stay on hold.

Realizing a stock gain must deliver meaningful additional stock retirement. Compare the plan with the best eligible plan that sells no lots at a gain, using the same prices, available cash, trade date and limits. This comparison includes useful loss sales and funded purchases. Simply comparing with doing nothing can overstate the benefit of taking a gain.

The additional retirement must reach the configured threshold (default $1,000), or it must be positive and finish the entire stock exit. Without a valid comparison, the gain does not qualify.

For example, a plan with gains retires $12,000 of stock. A plan without gains already retires $11,800. The progress attributable to allowing gains is only $200. Unless that finishes the exit, the gain fails. Even if the plan's losses cover every dollar of gains, the same progress test applies.

## Where does cash go?

A plan pays for its purchases from eligible cash and the proceeds of its own sales. Each dollar is available once. The plan respects the cash allocation and settled buying power throughout. A plan that needs proceeds from a different alternative cannot stand on its own.

**All qualifying harvest proceeds join the cash pool** alongside individual stock sale proceeds, spendable balances, deposits and dividends already received. Direct purchases first toward sleeves below their bands. Cash can also fund an eligible purchase in the selling sleeve or remain as cash within its allocation limits. Report any remaining shortfall.

For each sleeve receiving a purchase, buy at most one ETF. Use the first preferred ticker free of wash restrictions. A missing price, trading restriction, insufficient funds or rounding issue does not authorize skipping to a lower preference. When a restriction expires, the preferred ticker is available for new purchases without triggering a sale of the current fund.

A sleeve inside its allocation band stays inside. A sleeve below its band can stay where it is or move closer to the band, but it cannot fall further or overshoot the upper bound. The same rule applies in reverse above the band. A ranking tolerance never permits a breach of these limits.

### How much can leave the selling sleeve?

Suppose US equities target 40% with a 38–42% band. The table assumes the receiving sleeves can accept the proceeds. The limits apply to the **final weight after all trades**.

| Opening US weight | Lowest permitted closing weight | How much can move elsewhere? |
| --- | ---: | --- |
| 45% | 38% | Up to 7 percentage points, even if that takes the sleeve below its target |
| 40% | 38% | Up to 2 percentage points |
| 38% | 38% | None. Any sales need enough eligible US purchases to maintain the lower bound. |
| 36% | 36% | None. The plan cannot deepen an existing shortfall. |

At 45%, a $100,000 portfolio can redirect up to $7,000 from US equities. If qualifying sales total $9,000 and there are no other US trades, at least $2,000 must go back into eligible US holdings. If no eligible purchase is available, reduce or omit the sale and recheck the loss thresholds on the shares actually sold.

## How is progress measured?

**Stock exit** measures the portion of the opening individual stock holdings sold. If the plan starts with $200,000 in individual stocks and leaves $150,000 at the same prices, it retires $50,000, or 25%. This is a percentage of the individual stock holdings, even if they account for only a small part of the portfolio.

ETF sales, ETF purchases, deposits and changes in market price earn no exit credit. Closing a name is useful information, but the dollars retired determine progress. With no individual stocks left, the exit is complete.

### Reading IVV gaps

The index comparison asks how closely the **remaining individual stocks** resemble IVV. Cash and ETFs do not enter the stock weights. The comparison keeps share classes separate and includes missing index constituents and off-index stocks.

For example, a stock worth $7,000 in a $100,000 stock portfolio weighs 7%. If it represents 5% of the index, its gap is +2 percentage points. Selling $10,000 of other stocks increases this holding's weight to about 7.78%. Its gap grows to about +2.78 points even though the plan sells none of it.

A positive gap is an overweight and a negative gap is an underweight. The largest gap by absolute size determines index adherence. A missing constituent with a 4% index weight therefore matters more than a holding that is 3 percentage points overweight.

The review flags a ticker or sector gap only when its absolute size grows and ends above the configured warning level. The starting levels are 1 percentage point for a ticker and 2 for a sector. Sector warnings provide context. They do not determine the ranking or prohibit a sale.

Show the index holdings date, any partial or stale coverage and the value of stocks with unknown sectors. Missing comparison data does not disqualify a sale or earn credit for perfect alignment. With no individual stocks left, show exit complete instead of a percentage gap.

## Which basket is recommended?

The comparison includes doing nothing, using only available cash, selling eligible loss or flat lots, and combining gains and losses. When no eligible choice improves the outcome, the recommendation is no trade. An inconclusive comparison is identified separately.

The standard review allows up to 20 consolidated orders. Full portfolio removes that order limit. A purchase shared by multiple groups counts once. Each choice fits the selected scope on its own, including every purchase needed to respect the bands.

The limit covers buys and sells together. All lots sold for a ticker count as one order. Each still contributes its own gain or loss. Order count, lot count and partial sales do not determine which eligible plan wins.

See [how the recommendation is chosen](choosing_a_plan.md#selecting-the-recommendation) and [which alternatives appear for review](choosing_a_plan.md#selecting-review-alternatives).
