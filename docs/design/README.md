# Portfolio Optimizer · Visual design

The app reads like an investment report. The page title identifies the work. The first sentence states the finding. Numbers line up for comparison, and the evidence sits beside the decision it informs. Space, type and thin rules separate related information; color calls attention to an action or a condition.

This is the visual standard for all six routes, their menus and their dialogs. The [functional](../01_functional_specification.md) and [technical](../02_technical_specification.md) specifications govern behavior and financial meaning. Illustrative numbers, controls and omissions in a drawing do not define product rules.

## Page anatomy

The workspace navigation frames one main surface. Its heading, section titles, first metric and table edge share a left margin. The last action and last numeric column share a right margin. Navigation stays outside these margins.

1. **Header.** One page title sits on the left. Page actions sit on the right, with the most prominent action last. A thin rule separates the header from the work. The route name appears once, without a category label or a paragraph of instructions.
2. **Context.** A short line identifies the subject, state and relevant dates. A saved result names its frozen scope and revision; live status and controls for a new calculation have their own labels.
3. **Finding.** On a report, the headline states the material change in plain language. A short supporting sentence explains its consequence. A row of labeled figures gives the evidence. Material limitations remain visible beside them.
4. **Work.** A section heading and count introduce the list, table or form. Search, filters and local actions sit beside this heading. Supporting analysis opens in place. The page scrolls as one document.

Independent tasks have their own sections. Related facts share a surface rather than separate cards. Side-by-side columns compare peers with aligned rows; a short action panel does not sit alongside a long report.

| Route | Organizing question | Primary arrangement |
| --- | --- | --- |
| Overview | Where does the portfolio stand? | Portfolio and data context, allocation comparisons, then related actions |
| Recommendations | What would this plan change? | Plan identity, outcome, figures, cautions, analysis, then orders with inline evidence |
| Tax Lots | Which holding and lot am I inspecting? | Filtered holdings and aligned, read-only lot detail |
| Policy | Which rules apply? | Named field groups, units and validation in place, one save scope |
| Wash Sales | What is restricted, and when? | Security, restriction and date range together, with the source of the restriction |
| Activity | What happened, and when? | Chronological rows with timestamp, event, result and contextual action |

## Geometry and type

Dimensions below are CSS pixels at the default text size. Type and line boxes scale with the reader's settings. Widths refer to **available space after navigation**, not the device model.

| Available width | Surface and insets | Content |
| --- | --- | --- |
| Wide · 1,024 and up | Centered report up to 1,200 wide, 24–32 inner padding | Four summary figures, actions beside headings, shared table headings |
| Compact · 680–1,023 | Fluid surface, 20–24 inner padding | Two figures across, wrapped actions, secondary detail below its subject |
| Narrow · below 680 | Edge-to-edge surface, 16 inner padding, no outer border or radius | Two figures across while they fit, then one; labeled rows and stacked detail |

Data grids that need more room use the available workspace width. Prose stays near 65–75 characters per line. Controls wrap before they collide; long amounts, identifiers, zoom and translated browser controls can trigger a simpler layout earlier. At 320 px wide the page has no horizontal pan. A genuinely two-dimensional grid scrolls locally with a visible label and keyboard access; the subject and essential actions remain reachable.

The spacing unit is **4 px**. A label sits 4 px from its value, related controls 8–12 px apart, and distinct groups 16–24 px apart. Major sections have 24–32 px of separation. Rules are 1 px. Control corners use 6 px, standalone surfaces and dialogs 8–10 px. Shadows distinguish floating menus and dialogs, not sections of a page.

| Role | Wide size / line height | Narrow size / line height | Weight |
| --- | --- | --- | --- |
| Page title | 24 / 30 | 20 / 26 | 650 |
| Report finding | 28 / 34 | 22 / 28 | 600 |
| Primary figure | 21 / 28 | 18 / 24 | 600 |
| Section title | 18 / 24 | 16 / 22 | 650 |
| Body and controls | 14 / 20 | 14 / 20 | 400 body, 500–600 action |
| Labels, timestamps, dense detail | 13 / 18 | 12–13 / 18 | 400–500 |

System sans is the reading face. Technical identifiers alone use monospace where it helps distinguish characters. Headings use sentence case. The page title is the single `h1`; semantic heading levels follow the document, even when the finding is visually larger. Bold marks the subject or value, not an entire paragraph.

## Color and emphasis

[Theme tokens](../../frontend/src/styles/globals.css) supply the colors. Both themes use the same roles and emphasis. The dark theme uses layered navy surfaces and light text, not an inversion of the light page.

| Role | Tokens | Light / dark appearance and use |
| --- | --- | --- |
| Frame and work | `background`, `card`, `card-foreground` | Cool gray around white / deep navy around lighter navy. Most reading happens on the work surface. |
| Text and rules | `foreground`, `muted-foreground`, `border` | Ink and slate / off-white and softer slate. Muted text is readable context, not disabled text. |
| Action | `primary`, `primary-foreground` | Deep teal with light text / light teal with dark text. Text actions use teal on the surface, with a non-color cue. |
| Inspection | `muted`, `accent`, `accent-foreground` | Quiet hover, then a pale / deep teal tint on an open or selected row. A chevron, label or check also shows its state. |
| Controls | `input`, `ring`, `popover`, `popover-foreground` | Control boundaries, keyboard focus and floating content remain distinct from section rules. |
| Attention | `warning`, `negative`, `destructive` | Amber identifies a review condition; red identifies failure, blocking conditions or destructive intent. |
| Status | `info`, `positive` | Information and confirmed success use short, labeled messages. Routine completion needs no banner. |

Status text on a tinted surface uses its matching `*-foreground` and `*-surface` pair. Charts use `chart-*` for series identity, with labels, values and units available independently of hue. A BUY, SELL, gain or loss has **no intrinsic success or error color**. Direction is explicit in the text or sign.

## Financial typography

- Numbers use tabular digits. Labels and identifiers align left; comparable amounts and their headings align right. The sign, currency symbol and amount read as one value. Units appear in the label or with each value, not only in a tooltip.
- USD uses grouped dollars and cents (`$12,340.00`). Changes show direction (`+$18.00`, `−$18.00`); zero is `$0.00`. Percentages and percentage-point differences are distinct (`12.50%`, `+0.25 pp`). Approximate values and nonzero sub-cent amounts remain identifiable (`≈ $3.33`, `<$0.01`). Rounding is display-only.
- Show exact reported shares for both sides. Keep full broker IDs copyable in details. Show acquisition dates and cost per share in the sale table.
- `Unavailable` means unknown, `Not provided` means omitted, `Uncapped` means no limit, and `—` means not applicable. None means zero. Estimates, actual holdings, proposed changes and counted amounts have distinct labels.
- Calendar dates keep their original day (`2026-04-06`). Instants use `America/New_York` with `ET` (`Apr 6, 2026, 10:29 AM ET`). Labels distinguish trade date, price time, portfolio sync and calculation time.

## Controls and states

**Actions.** A task area has at most one filled primary action. In a result header, for example, **Recent plans** is a text action and **New plan** is secondary. An action that changes a particular group sits with that group. Destructive actions are separated from routine ones. A disabled action has a nearby reason. Icons convey behavior, not decoration.

**Tables.** A shared heading names each column and stays in view on long lists. Ordinary rows start at 44–48 px, dense nested rows at 36–40 px. These are resting sizes, not clipping heights. The parent remains visible above its detail; a small inset and quiet tint connect the two. Shared facts appear once with their exact scope. A narrow row keeps identity and value first, then labeled quantities, changes and actions. Narrow comparisons repeat the subject labels for each measure.

**Forms.** Persistent labels sit above fields; units, examples and constraints sit with the input. Only closely related fields share a row. Validation describes the problem and the correction next to the field, with a programmatic association. Placeholder text is not a label. Unsaved changes and the action that commits them share a visible scope.

**Disclosure and feedback.** A chevron and specific verb or question identify expandable content. The trigger exposes its state. A concise warning has a leading rule, a named condition and its consequence or next step. Blocking failures remain visible. Progress names the operation; an empty result explains why, while a filter miss offers a way back. A failed refresh never presents an older result as new.

**Dialogs.** A titled dialog asks for one decision. It states the scope and consequence before the actions. Initial focus lands on the heading or safe return action, not the consequential choice. Modal focus stays inside; Escape dismisses before submission. Closing returns focus to the trigger or its logical successor. Long reports stay on the page.

**Access.** Reading, focus and visual order agree. Native or equivalent accessible controls support the keyboard, visible focus and named states. A 2 px focus ring with separation stays clear of sticky content. Controls are typically 36–40 px high with 44 px touch targets; dense targets have at least 24 px or equivalent spacing. Normal text reaches 4.5:1 contrast, large text and meaningful control boundaries 3:1. Status changes are announced without moving focus. Information remains available without hover, motion or color perception.

## Layout references

[Overview · portfolio and policy ranges](overview.html) shows the approved report, data and connection details, planning controls and narrow allocation rows. Use the scenario, width and theme controls above the drawing. The [Overview guide](overview.md) identifies the reference data, interactions and verification requirements.

[Allocation policy · targets, permissions and limits](policy.html) shows the approved editor, ETF preferences, tax facts and managed transition. Try the first-use, editing, restricted ETF and locked states in both themes. The [Policy guide](policy.md) gives the reference data, interaction rules and side-by-side acceptance checks.

[Recommendations · results and expanded sale](recommendations.html) is the scale reference for hierarchy, spacing, color and density. The file opens directly in a browser. **13 lots** expands QXAA. The theme switch below the report belongs to the drawing. Other actions are illustrations. The 19 orders and all identifiers are synthetic.

[Reconciliation](gain-reconciliation.html) shows unresolved orders and realized gain differences for an active Direct Index transition. Expand an order to verify a receipt or inspect a hold. Choose **Before upload** to try the expanded CSV, then accept selected differences. All data and actions are simulated.

[Original manual order study](order-execution.html) illustrates fictional orders and recovery states. The current flow uses the single preview and inline status actions in the [execution plan](../transaction_execution_plan.md), not the study’s earlier inline ticket.

[Saved-plan comparison](saved-plan-comparison.html) shows two Full portfolio proposals with different historical gross-gain limits. For current limits use [net gains and added tax](../optimizer/gains_and_tax.md). The finding leads, the reference and direction stay explicit, and each disclosure answers one question. The allocation example separates the proposed weight from its gap to target. Open the file locally, expand the sections and use **Dark theme** below the report.

The [review guide](../recommendations/review-design.md) describes interactions. Its six annotated studies cover [plan states](../recommendations/review-mockups.html#results), [orders and funding](../recommendations/review-mockups.html#orders), [adjustments](../recommendations/review-mockups.html#adjust), [estimate confirmation](../recommendations/review-mockups.html#confirmation), [narrow review](../recommendations/review-mockups.html#narrow) and [comparison](../recommendations/review-mockups.html#compare). Captions and reviewer controls are outside the app's visual hierarchy.
