# Net gains and added tax

[Optimizer guide](README.md)

Two plans can realize the same net gain and add very different amounts of tax. The allocation policy gives each question its own limit.

| Policy setting | Question it answers | What zero permits |
| --- | --- | --- |
| **Net gains allowed** | How much net gain can this plan and the active transition each realize? | Gains fully covered by available losses, or a net loss |
| **Maximum added tax** | How much more estimated tax can the trades create? | No increase in estimated tax, including a tax saving |

Leaving either limit blank removes that limit alone. The optimizer has no reason to spend an unused allowance.

## Count every sale in the plan

For each sale, compare the proceeds with the adjusted cost basis of the shares sold. Add the signed results across **all lots, orders and securities**. A loss on an ETF can offset a gain on an individual stock. Neither the order in which trades appear nor the way they are grouped changes the plan total.

| Plan | Gross gains | Gross losses | Net gain |
| --- | ---: | ---: | ---: |
| A | $10,000 | $0 | $10,000 |
| B | $30,000 | −$20,000 | $10,000 |
| C | $8,000 | −$12,000 | −$4,000 |

With $10,000 of room, both A and B use the same allowance. B can retire more stock if its additional sales qualify. C realizes a net loss. All three still have to pass the tax and trading rules.

Gross gains and losses remain visible so you can see what produced the result. A smaller gross gain earns no preference. Neither does a larger loss by itself.

## Apply both net gain ceilings

Each plan must pass two tests. First, the plan's own net gain must fit the current allowance. Second, the signed total of all counted results plus this plan must fit the cumulative allowance. Whichever leaves less room governs the next plan.

**Earlier losses restore cumulative room. They never increase the ceiling for a single plan.** Losses inside the proposed plan still offset its gains in full.

For both net gains and added tax, the cumulative ceiling is the tighter of the opening and current limits. If only one is set, that one applies. If both are blank, the cumulative amount is uncapped. The current setting governs the individual plan.

### Follow a $10,000 allowance across sales

The active transition keeps a signed total of the gains and losses already counted. Subtract that total from the transition ceiling to find the remaining room. A net loss can bring the signed total below zero. Clipping it to zero discards the value of that loss.

| Activity | Cumulative net gain or loss | Cumulative room | Maximum net gain in the next plan |
| --- | ---: | ---: | ---: |
| Start | $0 | $10,000 | $10,000 |
| Confirm a $4,000 loss | −$4,000 | $14,000 | $10,000 |
| Confirm a $9,000 gain | $5,000 | $5,000 | $5,000 |
| Confirm another $2,000 loss | $3,000 | $7,000 | $7,000 |

After the first loss, a plan with a $12,000 net gain fails despite $14,000 of cumulative room. A plan with $12,000 of gains and $2,000 of losses of its own passes both gain checks. Its net gain is $10,000.

The transition measures additional realized results since it began. Losses already present in the opening year-to-date figures and prior-year carryforwards affect estimated tax. They do not enter this running total a second time.

## Measure the change in tax

The tax comparison starts with the same account and the same tax assumptions for every plan. It uses the configured short-term and long-term rates, year-to-date results, carryforwards and sales already counted in the active transition. It compares estimated tax with the proposed sales against estimated tax without them.

Short-term and long-term results stay separate for this calculation. For example, a plan that realizes $10,000 entirely in short-term gains and one that realizes $10,000 entirely in long-term gains use identical net gain room. Different rates or available offsets can give them different tax costs.

The retained-loss target limits how much credit the estimate gives to losses carried forward. It sets neither a required harvest nor a ceiling on realized losses. The estimate applies the ordinary loss deduction limit once and discounts the value of eligible remaining losses.

The plan must satisfy both tax checks.

- **This plan.** Compare estimated tax after the plan with estimated tax immediately before it. Earlier savings do not raise this plan's tax ceiling.
- **The active transition.** Compare estimated tax after all counted sales and this plan with estimated tax at the start of the transition. Apply the original tax facts once. Adding up separate plans' tax estimates can count the same offsets more than once.

If either tax rate is missing, the review still reports short-term and long-term results. A missing tax estimate is never a zero. Sales at a gain require a complete tax profile. A plan that cannot demonstrate compliance with a required tax limit is ineligible.

## From a plan to actual sales

The plan can pair a gain with a loss anywhere in the same plan. Trades can fill separately, so an intended loss cannot fund a gain during execution until the loss is confirmed.

For example, suppose the account has $2,000 of gain room. A proposed $5,000 gain and a $3,000 loss fit together. If the gain fills first and the loss never fills, the account exceeds the allowance by $3,000. The gain therefore waits until enough of the loss is confirmed. If the confirmed loss is only $2,800, the available room is $4,800 and the $5,000 gain still does not fit.

Pending gains reserve room so that two orders cannot both rely on the same allowance. Confirmed results replace the corresponding estimates. A sale counts once. The tax check also applies to the sales as they proceed, since an offset that works in dollars may have a different effect on estimated tax.

Reviewing another plan, changing the order limit or recalculating a selection does not reset the active transition's allowances.
