# Choosing and comparing plans

[Optimizer guide](README.md) · [Trading and portfolio rules](functional_specification.md) · [Net gains and added tax](gains_and_tax.md)

The optimizer recommends one plan and shows up to three alternatives. The recommendation reflects your priorities. The alternatives show what you can gain by accepting a different trade-off.

## Which plans qualify?

A plan competes only after it meets every trading rule and financial limit. Plans use the same holdings, prices, trade date, policy, available cash and review size. A better result on one measure cannot compensate for an ineligible sale.

Each plan stands on its own. You can inspect any choice, but you cannot combine their proceeds, gains or tax savings.

## Optimization priorities

| Priority | Best outcome | Default tolerance | Which plans stay in consideration? |
| --- | --- | ---: | --- |
| 1. Allocation | Smallest total gap outside the sleeve bands | 0.10 percentage points | Plans within the allocation tolerance of that minimum |
| 2. Stock exit | Largest percentage of opening individual stock value retired | 1.00 percentage point | Plans within the exit tolerance of that maximum |
| 3. Added tax | Smallest increase in estimated tax, including any savings | $50 | Plans within the dollar tolerance of that minimum |
| 4. Index adherence | Smallest absolute difference for the most misaligned remaining stock or index constituent | None | The closest match among the remaining plans |

## How much difference matters?

The first three tolerances are configurable in Allocation Policy. The stock exit tolerance uses percentage points of the opening individual stock portfolio. The tax tolerance uses dollars of estimated tax, even when the best plan produces a saving.

A **sleeve band** defines the acceptable range for one allocation. A **ranking tolerance** defines how close two eligible plans are on total distance outside all bands.

For a sleeve with a 30% target and a band from 27% to 33%, a weight of 25% leaves a gap of 2 percentage points. A weight of 34% leaves a gap of 1 point. Every weight inside the band contributes zero. The optimizer adds the gaps across sleeves. An overweight in one sleeve cannot cancel an underweight in another.

The $50 tolerance is measured from the best remaining tax result, never from the policy ceiling. If the best result saves $120, a plan saving at least $70 stays in consideration. If the best result costs $980 and the tax ceiling is $1,000, a $1,010 plan is already ineligible.

## Selecting the recommendation

The optimizer compares one outcome at a time. At each step it finds the best result **among the plans still in consideration**. It keeps every plan within the allowed difference from that result, including one exactly on the boundary. A plan outside that range cannot win the recommendation.

A zero tolerance keeps only exact ties at that step. The comparison uses the underlying amounts even when two displayed figures round to the same value. There is no combined score. An earlier tolerance applies once, so several small differences cannot gradually widen it.

Moving closer to a target inside its band, realizing fewer gross gains, submitting fewer orders, selling fewer lots or avoiding partial lots earns no preference. An order limit still determines whether a plan fits the chosen review size. Economically equivalent results have a consistent presentation order so an unchanged comparison has a stable recommendation.

## Selecting review alternatives

Every alternative meets the same hard limits and the same allocation tolerance as the recommendation. The review then asks a wider question about stock exit. **How much progress am I willing to give up to see a lower tax cost or a closer index match?**

The review exit tolerance is configurable separately in Allocation Policy. It defaults to **5 percentage points below the best exit rate** among plans that pass the allocation comparison. The reference is the best exit, even when the recommended plan retires less. A plan exactly on the boundary qualifies.

The recommendation tolerances for exit and added tax (by default, one point and $50) do not restrict the alternatives. A higher-tax alternative must still respect both tax ceilings. Changing the review tolerance changes which comparisons appear, without changing the recommendation.

| Alternative | Question |
| --- | --- |
| **Maximum exit** | How much more individual stock can I retire, and what does that cost? |
| **Minimum tax** | How much tax can I save while still making meaningful exit progress? |
| **Best index adherence** | How closely can the remaining stock holdings match the index while still making meaningful progress? |

### Which choices offer a real advantage?

Suppose two eligible plans retire the same stock value, leave the same band gap and have the same largest index gap. One costs $300 in added tax and the other costs $500. The $500 plan drops out because it costs more and offers no advantage.

The remaining choices form the **Pareto frontier**. A plan belongs on it if no other eligible plan is at least as good on all four outcomes and better on at least one. Use the actual outcomes for this comparison. A tolerance can keep two plans in consideration even when one offers no advantage.

A place on the frontier does not guarantee a separate choice. When the same plan delivers the maximum exit and the closest index match, show it once with both distinctions. Omit variations that change only lot details or the number of orders without changing the economic decision. If the recommendation already covers every worthwhile choice, it stands alone.

## A worked example

Assume $100,000 in individual stocks at the start of the plan. The example uses the default tolerances. Each plan below meets the hard limits.

| Plan | Total band gap | Stock exit | Added tax | Largest absolute index gap |
| --- | ---: | ---: | ---: | ---: |
| A | 0.00 pp | 85.0% | $1,000 | 2.00 pp |
| B | 0.00 pp | 84.8% | $600 | 1.50 pp |
| C | 0.00 pp | 84.5% | $625 | 0.40 pp |
| D | 0.00 pp | 80.0% | $100 | 0.60 pp |
| E | 0.00 pp | 82.0% | $500 | 0.10 pp |
| F | 0.12 pp | 89.0% | $500 | 0.20 pp |

Here “pp” means percentage points. One percentage point of exit progress represents $1,000 of the opening stock value.

### Why C wins

1. **Allocation.** A through E close every gap. F falls outside the 0.10 point range, so its 89% exit does not set the next threshold.
2. **Stock exit.** A retires 85%. The cutoff is 84%. D and E drop out of the recommendation even though D has the lowest tax cost and E has the smallest index gap.
3. **Added tax.** B costs $600. The cutoff is $650. C stays in consideration and A drops out.
4. **Index adherence.** C leaves a 0.40 point gap versus B's 1.50 points. **C is the recommendation.**

Compared with B, C retires $300 less stock and costs $25 more in estimated tax. In return, it reduces the largest index gap by 1.10 percentage points.

### Why A, D and E appear alongside C

A sets the best eligible exit rate at 85%. The one-point recommendation tolerance keeps plans retiring at least 84%. The five-point review tolerance reaches down to **80%**, including D. F misses the allocation cutoff, so its 89% exit never sets either threshold.

B qualifies for review and helps set the tax cutoff for the recommendation. It does not lead on exit, tax or index adherence across the wider review range. It therefore takes no separate slot.

## Reviewing the trade-offs

The recommendation stays selected by default. Compare each alternative directly with it. A adds $1,000 of tax compared with doing nothing, but only $375 compared with C.

| Alternative | Stock retired vs. C | Added tax vs. C | Largest index gap vs. C |
| --- | ---: | ---: | --- |
| A · Maximum exit | $500 more | $375 more | 1.60 points wider |
| D · Minimum tax | $4,500 less | $525 less | 0.20 points wider |
| E · Best index adherence | $2,500 less | $125 less | 0.30 points narrower |

A review includes the following for each choice.

- **Allocation.** Show the sleeves outside their bands and the gap for each, even when two plans have the same total gap.
- **Exit.** Show stock dollars retired, exit rate, remaining stock value and the names fully exited.
- **Tax.** Show gross gains and losses, net gain or loss, short-term and long-term results, incremental tax and the remaining allowances.
- **Index.** Identify the largest gaps, their direction and any limits on the comparison.
- **Trades.** Show the selected lots and quantities, how the pooled proceeds fund purchases across sleeves, the amount left in cash, consolidated order count and any restrictions requiring review.

## What is saved?

The saved comparison includes the recommendation and up to three materially different alternatives, with enough detail to review each as a complete plan. It summarizes how many choices remain at each priority and why the recommendation wins. Passing one stage of the comparison does not create a separate saved plan.

Selecting an alternative selects the whole plan. Removing a sale can remove a loss offset or the proceeds for a purchase. A changed selection requires a fresh check of funding, eligibility, exposure and both financial limits before its figures can be relied on.
