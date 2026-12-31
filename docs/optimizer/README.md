# How the optimizer chooses trades

The optimizer answers one question for a single brokerage account and a single proposed trade date. **Which trades make worthwhile progress toward the portfolio I want, within the gains and tax costs I accept?**

The result is one recommended plan and up to three alternatives worth comparing. Each plan stands on its own. Choosing one does not commit you to the others, and reviewing a plan places no orders.

## What makes a plan better?

1. **Bring the portfolio within its allocation bands.** A sleeve with a 30% target and a three percentage point tolerance can hold anywhere from 27% to 33%. Moving from 26% to 27% closes a gap. Moving from 27% to 30% earns no extra preference.
2. **Make progress toward the stock exit.** When full exit is the goal, progress means reducing the value held in individual stocks. Selling one large position can accomplish more than closing ten small ones.
3. **Keep added tax low.** The optimizer considers the gains and losses together. It measures how much the plan changes estimated tax given the account's starting tax position.
4. **Keep the remaining stocks close to the index.** Two plans can sell the same dollar amount yet leave very different concentrations in the remaining stocks.

The priorities matter in that order. A tolerance sets how much ground a plan can give up on one priority to do better on the next. **A tolerance never relaxes a trading restriction or a financial ceiling.**

## Where do harvest proceeds go?

A qualifying ETF sale adds its proceeds to the same cash pool as stock sales and available cash. An overweight US equity sleeve can fund a purchase in underweight emerging markets. The [allocation bands after all trades](functional_specification.md#how-much-can-leave-the-selling-sleeve) determine how much can move. Repeated sales of the same ETF can qualify while purchases of that ETF remain restricted.

## A common decision

Suppose you hold $100,000 in individual stocks. Two plans bring every sleeve inside its band. One sells $85,000 of stock for $1,000 in added tax. The other sells $84,800 for $600 in added tax.

The extra $200 of stock sold improves the exit rate by just 0.20 percentage points. With the default one-point exit tolerance, both plans stay in the running. The $400 difference in tax exceeds the $50 tax tolerance, so the cheaper plan wins this comparison.

The review can still show a plan that retires more stock. By default it looks up to five percentage points below the best exit rate for worthwhile alternatives. That wider range leaves the recommendation unchanged.

The same principle applies to index alignment. A closer match can justify a small tax difference within the tax tolerance. It cannot justify exceeding the tax budget.

## Read the rules

| If you want to know… | Start here |
| --- | --- |
| Which trades qualify and what counts as progress | [Trading and portfolio rules](functional_specification.md) |
| How a loss in one holding creates room for a gain in another | [Net gains and added tax](gains_and_tax.md) |
| Why a plan wins and which alternatives are worth reviewing | [Choosing and comparing plans](choosing_a_plan.md) |
