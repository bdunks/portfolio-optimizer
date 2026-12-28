# Recommendations redesign — H2 verification (m-022 / t-0284)

Synthetic verification only. This is evidence for the independent Astra checkpoint, **not final acceptance**. No private data, provider connections, broker orders, new optimizer timeout, or API/persistence changes. Boundaries: `d-0004`, `d-0057`, `d-0085`, `d-0090`, `d-0100`.

## Review at both sizes

Use the [A1 guide](review-design.md#reproduce-the-review-examples-locally-a2--t-0267) to start the dev-only preview. In Orca on Linux, open `?case=orders-20` and `?case=full-portfolio&view=saved`. Reset disclosures and scroll to top. These are viewport-relative CSS pixels (the gutter accounts for the narrower document width):

| Viewport | First order, current / saved y | Document client / scroll width at normal size |
| --- | --- | --- |
| 1440 × 900 | 756–825 / 784–853 | 1425 / 1425 |
| 1024 × 768 | 1072–1141 / 1100–1169 | 1009 / 1009 |
| 390 × 844 | 1588–1741 / 1660–1813 | 375 / 375 |

Both start with identity, outcome, and warnings. At desktop, first order tops match the owner-approved D4 reference. At the two smaller widths, order #1 takes vertical scrolling, not a horizontal pan. No order-review modal on either scale: the milestone's old >4,000 px table and 672 px-wide, ~27,000 px-tall dialog are historical baseline evidence, not remeasured here. Recent plans, comparison and the short count confirmation are separate actions, not alternative order lists.

- Open **Why this plan?** and **Show all original comparison rows** (two grouped and five original rows), search QXAA and expand its 13 lots. Both scales held their widths with those disclosures open. For the shared case use `?case=shared-buy&checklist`: real Tab from **Find ticker** through Clear search and Expand visible lots to QXAA, Space expands and keeps focus. Both exact lot IDs and independently named reminders appear. Search QXFU, Enter its funding disclosure: focus stays on the expander, one BUY reminder, two dependencies. A no-match search reports `0 of 3` in the status region rather than changing the basket.
- **G3 correction, repeated at 390 × 844:** the prior synthetic matching pair used two different A2 opening stock totals ($1,045 vs $1,785), so that run is not positive comparison evidence. The replacement comparison-only proposals use the same 61 opening positions ($2,830), $0 cash and $0 settled buying power, with distinct SELL sets and $995 vs $1,640 proposed reduction. Enter/Space selected and opened both revisions; the forward labels showed **Full portfolio minus 20-order maximum** with +$645.00, +27 orders, +63 SELL lots and +8 full exits. Keyboard Swap reference reversed signs and direction and retained the 60.7% share of the larger proposal (not the portfolio). The dialog was 341 px client/scroll width; Back to review closed it and restored focus to Recent plans at the original scroll position. The separate $7,810 / $10,000 (78.1%) illustration remains a focused test. Matching source identity with contradictory reported opening direct stock, cash or buying power now shows Unknown with a reason and no scope-only deltas or ratio.
- Tested sampled heading, search label, buttons, comparison labels and status/IVV text using computed colors and WCAG luminance in both themes; the lowest stable sample was 6.95:1, not a full contrast audit. Orca's Chromium accessibility snapshots exposed headings, named controls, expanded states, table/row/column headers and live status text. No screen reader ran: its spoken timing and phrasing were not verified. No native text zoom was exercised. Setting `document.documentElement.style.fontSize = '200%'` in Orca doubled the computed base from 16 to 32 px (e.g. heading 24→48 and status 14→28). With comparisons, frozen assumptions, technical details and QXAA lots expanded, both plans measured equal client/scroll widths of 1428, 1012 and 378 px at 1440, 1024 and 390 px respectively. This is a CSS text-size/reflow surrogate, not native page zoom or a device/accessibility certification.
- Fixed the reproduced 390 px enlarged-text overflow (378 px client / 462 px scroll before) by letting the page heading wrap and bounding the frozen assumption columns. In the actual shell on the isolated backend at 390 × 844, Review plan focused the current heading. The 356 × 356 px count dialog focused **Back without counting**; Escape restored **Continue to confirmation**. After keyboard submission the disappearing trigger previously dropped focus to the document; now focus lands on **Advance with the frozen basket estimate** when it would otherwise be lost. Orca and the connected Playwright journey both confirmed the fix. Receipt and stale/read-only status remained visible; the narrow document did not pan.

## Exact data: what was connected

**A2 component inputs, not persisted runs:** `recommendationReviewFixture` produces typed API-shaped responses. The exact check enumerated every `REVIEW-<ticker>-<n>` ID and allocated quantity, order sequence, sums in integer thousandths, group links, funding and warning/revision fields. Each is revision **1**. QXAA `REVIEW-QXAA-1` is **4.125** shares, not a rounded 4.13; trimmed positions have exactly **0.125** shares remaining. The fixture results were:

| Case | SELL + BUY / SELL lots / exits | Exact BUY shares / dependencies per BUY | Notice evidence |
| --- | --- | --- | --- |
| `synthetic-orders-20` | 17 + 2 / 92 / 7 | QXFU 11.94, QXFI 7.96 / all 17 SELL IDs | No group gaps; IVV unavailable |
| `synthetic-full-portfolio` | 44 + 2 / 155 / 15 | QXFU 19.68, QXFI 13.12 / all 44 SELL IDs | No group gaps; IVV unavailable and incomplete search, not a claim of optimality |
| `synthetic-shared-buy` | 2 + 1 / 3 / 1 | One QXFU 3.60 / `sell-QXAA` and `sell-QXAB`, both linked groups | One QXAA loss-SELL notice for `REVIEW-QXAA-1` and `REVIEW-QXAA-2`; one BUY notice linked to each group. Verified Jun 5–Jul 5, 2026; missing Jul 6–10. Conditional QXAA restriction through Aug 9, eligible Aug 10, is separate. |

**Persisted API on disposable synthetic databases:**

- The loopback `create_transition_browser_app` fixture published both modes with **2 orders / 2 SELL lots** each, revision 1. Both had `opening-one` and `opening-two` at **6** shares each and ITOT at **119.76** shares with exactly the returned AAPL SELL ID as dependency. Neither carried a group gap.
- The partial and wash fixtures exercised FastAPI routes through TestClient. Partial revision 1 retained `gain-lt` **10 of 12**, `loss-st` **1 of 12**, and dependent ITOT **110.06**. The wash-gap revision 1 included VTI `synthetic-loss` **0.5** and dependent ITOT **5.1**, with distinct acquisition/executed-loss notices. A rejected recalculation left the old recommendations intact.
- Current/saved/stale and incomplete-search wording were observed in Orca; completed no-improvement, pending and failed adjustments are covered by focused frontend state/operation tests, with rejection/reopen additionally exercised at the API as above. The connected journey verifies temporary reminder isolation/reset, explicit count despite unchecked reminders, status after counting, advisory-only sync, explicit next batch, Recent/Activity reopen, adjusted comparison fallback and history reset. Its exact write list and Orca's local request capture show no `/orders` or unexpected `/portfolio/sync` request during review, comparison or count; independent sync and price-refresh tests exercise only their intentional actions.

**Open evidence gap:** The 19/92 and 46/155 A2 payloads are deliberately not backend runs. That page does not simulate recomputation or count. No validated persisted generator for those exact A2 baskets exists in the isolated harness used here.

## Reproduce checks and review entry

- **G3 correction rerun:** focused comparison/render specs **14 passed**; frontend **208 passed in 25 files** (same `--localstorage-file` warning); isolated `npm run test:e2e -- e2e/transition.spec.ts` **3 passed** (58.8 s); build, format, strict typecheck and whitespace checks passed. The full 11-test E2E suite below is the earlier H2 run, not a repeat for this correction.

- Frontend `npm test`: **203 passed in 25 files** (`--localstorage-file` warning, not a failure). `npm run test:e2e`: **11 passed** (1.8 min), including the new focus assertion in the existing journey. An initial focus fix failed that assertion (10 pass / 1 fail); the final rerun passed. `npm run build`: passed.
- Root `mise run --output summary format`, `mise run typecheck` (backend 0 diagnostics, 2 suppressed), `git diff --check`, and whitespace check for untracked files: passed. Backend and generated contract files unchanged, so no full backend suite or API regeneration/check. The three existing focused backend cases in `test_optimizer_api_integration.py` and `test_optimizer_coherent_groups.py` passed (Alembic `path_separator` deprecation warnings only).
- Optional local evidence in `/tmp/portfolio-m022-h2-evidence/`: normal/long browser and reflow logs, final `confirmation-focus.log` and comparison, `typed.ts` inventory.
- H2 changed only `frontend/src/pages/RecommendationsPage.vue`, `frontend/src/components/TransitionEstimateReview.vue`, `frontend/e2e/transition.spec.ts`, `docs/01_functional_specification.md`, this report and its link/notes in `docs/recommendations/review-design.md`. No staging, commits, or Backlog writes; `t-0103` and `t-0175` remain separate.

Independent Astra checkpoint: start with the focus/reflow diff and this evidence, then review G/H integration. Owner-only live E*TRADE/provider checks and any broker release remain outside H2. Native zoom and a spoken screen-reader pass remain unverified.
