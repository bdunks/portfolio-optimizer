# E*TRADE specific-lot SELLs below one share

Research note · December 30, 2026 · Read-only review of eight saved sessions

**All four recorded SELLs with any explicit lot size below 1.000 passed preview and failed placement. All four with every requested lot size at least 1.000 received placement receipts.** Three rejected orders had whole-share totals. Two were full exits and one was a partial exit.

The published API contract supplies no one-share minimum per lot. Both orderings of mixed fractional lots have now failed. Sorting larger lots first is insufficient as a workaround.

## Follow-up on a larger-first partial exit

The eighth recording was an `F-MIX-MULTI-PART` SELL. The first allocation exceeded one share and the second was below one. Together they equaled the whole-share order quantity. Both exactly exhausted the selected lots and left other lots untouched. The recorded preview and placement instructions matched. Preview returned HTTP 200 with reminder 1078 and the correct total. Placement returned HTTP 400 with code 101 and the same missing-share message. The local history records two rejections for that allocation and no receipt. Count this as one scenario.

Both attempts were after 4 p.m. ET with regular-session terms. The three earlier sub-share failures occurred during regular hours. The mixed cases differed in security, coverage and timing, so they cannot isolate the broker's validation logic. Keep explicit allocations on partial exits. The website accepted a separate owner-entered sub-share sale, but the API's handling of these allocations remains unresolved.

## Follow-up on full exits · t-0336

The owner confirmed E*TRADE accepted two previously rejected full exits after the app omitted lot instructions. One combined only sub-share lots and the other combined sub-share and larger lots. Both orders showed Open with FIFO on the website. This verifies placement for those cases. Execution and final lot assignment remain unverified (d-0128, d-0115). Partial exits still require explicit allocations.

## What the original seven recordings show

Each label classifies the quantity requested from each tax lot. The total is a separate diagnostic. Coverage was checked against the saved plan's original lot inventory. Every selected lot was requested in full. No recording tested a partial withdrawal from a lot.

| Session | Lot sizes in request order | Order total | Preview | Placement |
|---|---|---|---|---|
| `W-MULTI-ALL` | Both exactly one | Whole, above one | 200 | 200 · 1026 |
| `W-MULTI-PART` | One, then above one | Whole, above one | 200 · 1078 | 200 · 1026 |
| `F-LT1-SINGLE-PART` | Below one | Below one | 200 · 1078 | 400 · 101 |
| `F-GT1-MULTI-ALL` | Both above one | Whole, above one | 200 | 200 · 1026 |
| `F-GT1-MULTI-PART` | Both above one | Whole, above one | 200 · 1078 | 200 · 1026 |
| `F-MIX-MULTI-ALL` | Below one, then above one | Whole, above one | 200 | 400 · 101 |
| `F-LT1-MULTI-ALL` | Both below one | Exactly one | 200 | 400 · 101 |

### Checks against the saved data

- All seven used the same equity SELL terms, regular-session market orders good for the day, with `quantityType=QUANTITY`. The aggregate was a decimal string. The individual `Instrument.Lots.Lot[].size` entries were JSON numbers. The [local serializer](../backend/app/broker/etrade_order.py) writes decimal lot sizes without a binary floating-point conversion.
- For every session the recorded preview and placement order bodies matched, including lot order, IDs and sizes. IDs were distinct within each order. Exact decimal sums matched the requested totals and each preview echoed the correct total. All previews returned a single preview ID. The recorder masks identifiers used to link requests, so this comparison cannot independently authenticate that link.
- Every placement followed preview within about 11 seconds. The three errors all described a missing share quantity. No response echoed the selected lots. Code 1078 appeared on every partial-position preview, including two accepted placements. It did not predict rejection.
- The saved plan and local submission records corroborate each classification. Outside these seven sessions the local history also includes an accepted single fractional lot above one with a fractional total, and an earlier rejection of the same two-small-lot allocation. The repeat does not add an independent scenario.
- The only order below one share also had a preview value below $5. Both rejected full exits were above $5. A simple order-value threshold cannot explain the set.

A receipt with 1026 establishes order entry. Only later broker evidence can establish fills and final lot attribution. No broker calls or order retries were made for this review.

## Public evidence

### Official documentation

The [E*TRADE Order API](https://apisb.etrade.com/docs/api/order/api-order-v1.html) distinguishes instrument quantity from each lot's numeric `size` and integer `id`. It lists no per-lot minimum and gives no worked sub-share specific-lot placement. Several messages help narrow the diagnosis.

| Code | Meaning for this investigation |
|---|---|
| 1066 | Published wording matches the missing-share complaint. The recorded error code was **101**. The reference does not establish a mapping between the two. |
| 1031 | A separate error concerns a mismatch between lots and order size. The recorded quantities reconcile exactly. |
| 8509 | Concerns fractional quantities exceeding three decimal places. All requests stayed within three places, including accepted fractional allocations. |
| 1026 / 1078 | Successful entry during market hours / reminder about default lot selection when no lots are chosen. |
| 7086 / 7087 | The broker may fall back to FIFO if selected lots are unavailable or apply account preferences to residual shares. Neither message occurred in these recordings. |

The [fractional-share FAQ](https://us.etrade.com/what-we-offer/investment-choices/fractional-shares) describes a $5 minimum for purchases and buys to cover. It does not establish a corresponding SELL lot minimum. [Order handling](https://us.etrade.com/l/f/disclosure-library/order-handling) describes execution of the fractional component of a liquidating order. That concerns routing after order entry. Both rejected full exits had no fractional component at the aggregate level.

### Independent reports and implementations

| Source | What it contributes | Limit |
|---|---|---|
| [E*TRADE user combining 0.999 and 0.001](https://www.reddit.com/r/etrade/comments/1ej96eh/how_to_sell_a_fractional_share_on_etrade/) | The ticket would not advance beyond preview despite a one-share sum. This resembles the two-small-lot failure. | UI report, no recorded API request or error code. |
| [E*TRADE user entering 40.001 and 0.999](https://www.reddit.com/r/etrade/comments/rxhbvp/comment/m2r3sa6/) | Reports placing a 41-share sale with a smaller second allocation. This makes the order of entries worth investigating. | UI sequence may differ from serialized order. The second lot may have been partially consumed. No final allocation evidence. |
| [Older Close Lot report](https://www.reddit.com/r/etrade/comments/1c0lzud/how_to_close_lot_with_a_fractional_share_due_to_a/) and [2026 rollout notice reproduced by users](https://www.reddit.com/r/etrade/comments/1uiyxde/) | Older tickets could require the entire fractional remainder. The newer notice describes three-decimal order entry on eligible securities. | Product rules changed over time. Neither describes validation of each API lot. A remainder restriction alone fails to explain both full exits. |
| [Independent Go client's lot model](https://github.com/bvk/tradebot/blob/9c6b63e74c1e24c49a281b634137e4229f401a09/etrade/client.go#L174-L191) and [allocation mapping](https://github.com/bvk/tradebot/blob/9c6b63e74c1e24c49a281b634137e4229f401a09/etrade/product.go#L400-L416) | Also uses nested `Lots.Lot`, decimal sizes, position lot IDs and a check against the total. | Its [quantity increment](https://github.com/bvk/tradebot/blob/9c6b63e74c1e24c49a281b634137e4229f401a09/etrade/account_product.go#L40-L42) is one share. The model alone cannot demonstrate broker support. |
| [Pyetrade issue 23](https://github.com/jessecooper/pyetrade/issues/23) and [Stack Overflow developer report](https://stackoverflow.com/questions/77675715/pyetrade-problem-with-placing-buy-orders-any-maybe-sell-orders) | Code 101 appears with invalid preview IDs and timeouts too. | Interpret 101 with the endpoint and message. It cannot reliably identify a fractional-lot rejection on its own. |

I found no independently documented successful public v1 API placement with an explicit sub-share lot and confirmed final allocation. Changing casing, quoting lot sizes, switching to XML or using `ALL_I_OWN` has no verified support as a remedy for this failure.

## What would distinguish the explanations

A placement check that treats the integer part of a positive sub-share size as zero would fit the missing-quantity message. A deliberate minimum or an issue specific to small remaining balances would also fit. The recordings do not distinguish an allocation below one taken from a larger lot from the sale of an entire sub-share lot. There is no controlled comparison holding the security and total fixed while varying allocations.

The most useful next step is a broker-side comparison using synthetic examples, with identical eligible security, lot IDs, terms and total throughout. Assume both source lots have sufficient balance. Keep each size attached to its own ID when reversing array order.

| Synthetic case | First array item | Second array item | Purpose |
|---|---|---|---|
| Control | A 1.000 | B 1.000 | Check the boundary with the same two-share total |
| Small first | A 0.999 | B 1.001 | Test a sub-share allocation from a larger available lot |
| Small last | B 1.001 | A 0.999 | Isolate array order without altering either allocation |

If only the small-first case fails, ordering matters. If both fail while the two-share control succeeds, a check on each allocation becomes more likely. If both succeed, compare against full consumption of a lot with less than one remaining. Ask the broker to verify the final assigned lots as well as acceptance. More previews alone cannot settle a placement-only problem. The [sandbox uses stored responses](https://developer.etrade.com/getting-started/developer-guides).

### Suggested question for E*TRADE Developer Support

[Developer Support](https://developer.etrade.com/support) lists **1-800-387-2331** and asks callers to mention the E*TRADE API.

> For a v1 equity market DAY SELL with explicit tax lots, preview accepts the exact total but placement returns HTTP 400, code 101, saying the share quantity is missing. This happens even for whole-share totals with a sub-share allocation in either array position. Is there a minimum on each Lot.size? Can you reproduce the two-share cases above internally, compare full consumption of a sub-share lot with partial consumption of a larger lot, and provide a supported example that preserves the requested lot IDs and sizes?

Explicit sub-share allocations on partial exits remain an open question. Preserve their exact lot instructions. Omitting lots on a partial exit could change which shares are sold. Never automatically resize or retry an order. See the [quantity rules](optimizer/functional_specification.md#which-lots-can-be-sold) and d-0004, d-0124 and d-0128.
