# Allocation policy · Targets, permissions and limits

**Which rules apply?** An investor should be able to check the allocation, see what may be sold, and understand the limits on a plan before changing anything. Use the [interactive reference](policy.html) for layout and emphasis. Historical examples of gross limits or required buybacks do not define policy. Follow the [app-wide standard](README.md) and inspect the implemented Recommendations report for shared patterns. The [functional](../01_functional_specification.md) and [technical](../02_technical_specification.md) specifications govern application behavior and precision. The [optimizer guide](../optimizer/README.md) governs all financial rules, including where an illustration differs.

Open `policy.html` directly in a browser. The scenario, width, theme and reset controls are for reviewers only. The drawing uses synthetic data, illustrates selected interactions and makes no requests. It does not implement persistence, eligibility, a complete validator or transition accounting. Do not ship its script, hard-code its examples or treat a missing state as permission to omit a safeguard.

## One editor, one save

Use the existing workspace frame, navigation, skip link and no-submission reminder. Inside it, use one centered report surface with thin rules and aligned edges. No eyebrow, introductory instructions, summary cards, second table of sleeves or implementation notes. The first work is **Allocation targets**. A policy is a form, not an investment performance report.

- **Allocation policy** appears once. Show **Saved**, **Not yet saved**, **Unsaved changes**, progress or an actionable correction beside **Save policy**. On phones, the clean state can show just **Saved**. Keep the action reachable as the page scrolls during edits. Never obscure focused content. Saving commits the whole policy, not a row or one section. It does not start a transition, run a plan, refresh broker data or place orders.
- On first use, backend defaults are unsaved. **Set your first allocation** and **Add sleeve** replace the empty grid. No preselected stock exit, sample allocations, validation alarm for an untouched empty list, or invented zero weights. Report unavailable wash evidence independently.
- Preserve in-memory edits across navigation, refresh and failed saves, and the existing leave-page protection. Distinguish a rejected save from a successful save followed by a failed refresh. Do not claim stale data is current or silently replace changed tax facts. Freeze historical plan assumptions as before.
- Explain errors in the user's units next to the field. Link a concise summary to the correction, reveal the affected detail and associate the message programmatically. Keep diagnostic codes and correlation IDs available outside the primary message. Do not substitute raw field names, API fractions or “decimal strings” for instructions. Announce changes without stealing focus.

## Layout and interaction contract

### Allocation targets

Show sleeve count, **Sleeve roles** and **Add sleeve** with the section title. Wide rows share these headings: **Sleeve · Current · Target · Band (±) · Range · Status · ETF preference**. Use aligned tabular numbers, right-aligned numeric headings, `%` for portfolio weights and `pp` for the band. Keep target and band directly editable. Show the inclusive target minus/plus band, not a trading instruction. Place **Total target** below the rows; give the exact shortfall or excess and correction instead of a green success banner.

- Use the saved order and confirmed current allocation. For saved ranges use the signed `current_sleeves.outside_band_usd` evidence for **Above / Within / Below**, never rounded weight comparisons. Show the edited range and **Edited** instead of applying the old status to a changed range. Do not attach saved weights to changed holding assignments. Distinguish missing evidence from a genuine zero. Preserve stale, omitted and unassigned holding notices and recovery.
- Open the sleeve in place using its named chevron. Keep the parent visible, tint the open row and inset the detail. Rename, reorder and manage ETF preference there. Separate removal from routine actions, state its consequences and require confirmation. Focus the new name on add and restore focus logically after moving, closing or removing. Keep exactly one US role and at most one distinct cash role; protect the sole US sleeve. Include explicit cash in the exact 100% total. No automatic redistribution.
- Show actual ranks, not “Pair” or “Triplet.” Keep keyboard-operable moves, addition and removal, ticker-specific corrections, visible restrictions and available dates. Only a wash exclusion changes which rank can be used. Missing quotes do not justify skipping a rank. An approved substitute is not a tax safe harbor; incomplete history is not clearance. Prevent duplicate assignments and reserved completion funds; preserve server checks on securities and unresolved holdings. Retain the existing replacement-list deep link and focus behavior.
- In compact space, put preferences underneath the corresponding sleeve. On phones lead with name and current weight, pair labeled target and band, then show range, status and ranked funds. Do not send an investor sideways to find the editable numbers. Long names, tickers, exact inputs and messages wrap or reflow before colliding.

### Stock sales and limits

Place **Individual stocks** (**Hold** / **Exit all over time**), **Net gains allowed** and **Maximum added tax** together. On compact layouts keep the two limits paired where possible. An ETF target never opts into selling stocks. A full exit targets zero individual stocks over time, not forced liquidation. Use the supplied benchmark, thresholds and minimum, not constants copied from the drawing.

Keep plan limits, the gain comparison, IVV warnings and protected holdings visible. Compare stock sales at a gain with the **best validated no-gain plan**, not merely loss-first. Require the extra stock retirement minimum or a positive smaller increase that finishes the exit. No valid comparison means no gain permission. IVV guides trims; worsening absolute gaps beyond the warning thresholds do not veto sales. Hold completion funds and strategic ETF lots at gains or breakeven, including at a zero target.

For **How do the two limits interact?**, a $500 gain and a $500 loss use zero net gain room. The added tax depends on holding periods and the starting tax position. Blank removes the corresponding limit. Zero remains binding. Apply both plan and transition checks. Show [ranking and review tolerances](../optimizer/choosing_a_plan.md) separately from financial limits.

### Tax facts and ETF loss harvesting

Align short-term and long-term marginal rates, loss carryforwards and actual realized results this year. Repeat term labels on narrow layouts. Show missing rates as **Not provided** and tax estimates as **Unavailable**, not zero. Accept percentage inputs and preserve the lossless rate conversion. Present signed realized losses distinctly from nonnegative carryforwards. Keep edited values lossless; formatting on blur is for display only. For 120% say **Enter a percentage from 0 to 100.** Preserve the rate-order check.

The **Retained-loss target** limits discounted credit, not losses harvested. Distinguish the fixed deduction and discount assumptions. Pair the two minimum losses for the ETF lot quantity sold, using sale value for the percentage. Both enabled tests must pass; zero disables only that test. Neither governs a stock exit. Under **When can an ETF be sold?**, explain the marginal tax benefit, wash restrictions and allocation bounds after pooling the proceeds.

### Managed transition

Keep this lifecycle separate from the save action. Link to its status from the limits section. **Review saved facts and limits** reveals the saved opening reference, never unsaved edits. Preserve start eligibility, explicit review, year and revision checks. A transition is not consent to sell stocks. Keep recovery and unverified states visible without exposing locked edits.

Show locked facts as legible read-only values while active **and paused**, including the retained-loss assumption. Leave eligible allocation, ETF, harvest and ceiling edits available. Reconcile **Opening limit · Saved limit per plan · Shared limit · Counted to date · Remaining** for net gains and cumulative modeled tax, with signed counted results and limitations. Use verified budget evidence matching the saved policy. Never sum independent tax estimates, hide an overage or credit proposed trades as counted. Preserve unavailable, uncapped and exhausted states.

**Pause** does not unlock facts or reset usage. **Finish managed transition?** names the consequence and focuses **Keep transition** first. Finishing unlocks facts without posting estimates to actuals. Keep finished estimates historical. Preserve changed-facts and year-rollover recovery, explicit restart and review. Counting a frozen estimate remains a separate action in Recommendations.

## Reproducing the reference

The synthetic $1,250,000.00 account uses the [Overview](overview.md) allocation values and US mix, with different policy limits and ranked lists. No example is a product default.

| Sleeve | Current | Target | Band | Range | Status | ETF preference, first to last |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| US equities | 63.60% | 60.00% | ±2.00 pp | 58.00–62.00% | Above | ITOT, VTI, SCHB |
| Developed markets | 18.00% | 21.00% | ±2.00 pp | 19.00–23.00% | Below | VEA, IEFA |
| Emerging markets | 5.40% | 6.00% | ±1.00 pp | 5.00–7.00% | Within | VWO, IEMG |
| Municipal bonds | 10.00% | 10.00% | ±1.00 pp | 9.00–11.00% | Within | VTEB, MUB |
| Cash | 3.00% | 3.00% | ±1.00 pp | 2.00–4.00% | Within | None |

Saved: exit all over time; net gain allowance $12,500.00, added tax $0.00. Short/long rates 37.00% / 20.00%; carryforwards $1,250.00 / $0.00; actual realized −$450.75 / +$6,840.20. Retained-loss target $3,000.00. Harvest thresholds 3.00% and $100.00.

| Scenario (`state`) | What to inspect |
| --- | --- |
| `saved` | Clean editor, five rows, exact total, limits, both explanatory disclosures and opening review. |
| `short` | US target 59.75%, total 99.75%; **Add 0.25 pp to reach 100%.** Change developed markets to 21.25% to recover. |
| `etfs` | Open US detail. ITOT restricted through 2027-01-07, next eligible 2027-01-08. Move VTI up; try adding VEA or VB. |
| `invalid` | Short-term rate 120%; follow the correction to the field and restore 37%. |
| `first` | No saved policy or sleeves. Show the supplied unsaved defaults, including Hold stocks and missing rates. Never reinterpret an older gross allowance as a saved net limit. |
| `active`, `paused` | 2026 opening limits $7,500.00 / $1,500.00. Counted gross $500.00, short/long −$500.00 / +$500.00, cumulative tax $0.00. Remaining $7,000.00 / $0.00. Inspect lock, pause/resume and finish/cancel. |

## Acceptance evidence

Compare the actual working route and `policy.html?raw=1&state=saved` **side by side** at the same CSS scale. Add `&dark=1` for dark. The drawing omits navigation and the 56 px workspace header; measure the actual available workspace and account for scrollbars exactly once. The review controls cap width to the available panel. Use equivalent synthetic inputs, policy, state and disclosure positions. Record any necessary date substitutions.

| App viewport | Reference work area in the audit | Expected first view |
| --- | --- | --- |
| 1440 × 960 | 1169 × 904 | All five rows, exact total, stock choice and both limits together |
| 1024 × 850 | 753 × 794 | Shared numeric columns, preferences beneath each sleeve, no disconnected second table |
| 390 × 844 | 390 × 788 | First sleeve, editable target and band, range and ETF order without panning |

Capture all three in both themes, plus representative expanded, invalid, first-use and locked comparisons. Inspect 320 px, zoom, long identifiers, high precision, keyboard order, touch targets, focus visibility and return, announcements and contrast. Include real save/reload, rejected save and unavailable-data recovery on isolated local inputs. Do not treat the drawing as a working backend or use real account evidence.

Review hierarchy, margins, alignment, density, spacing, typography, units, wording, color roles and action emphasis. Record paired evidence, actual findings, corrections and the rationale for every intentional deviation. Never adjust the reference to excuse drift. Passing tests and avoiding overflow are not visual acceptance.

Independent reviewers must inspect the rendered result and copy as well as correctness, safety and maintainability. **Stop for the owner's explicit visual acceptance of the working page before propagation or milestone completion.** Design approval is not that acceptance. Material changes after acceptance require renewed review.
