# Phase C implementation gate — m-020 / t-0257

**Owner authorized Phase C only at t-0257.** The owner explicitly approved this contract and implementation of `t-0258` → `t-0259` → `t-0244`, including Phase C task promotion. Normal optimizer activation remains held until separately authorized coordinated Phase D retirement. Human review of `t-0234` was separately reported complete.

Canonical lifecycle and delivery decision: `d-0090`. The detailed contract below is approved; completion and activation still require the stated gates.

## Review and authority

The owner reports that human review of `t-0234` is complete. Record that separately from implementation authorization; no additional review findings or live-provider verification were supplied. The applicable review is the corrected Phase B behavior: all direct stocks versus cached IVV, advisory concentration warnings, and sync-time-only omission warnings (`d-0081`, `d-0082`). Older whole-US coverage vetoes do not apply.

C4 adopts the already recorded `d-0084`–`d-0089` disposition. Existing studies and their limitations remain untouched. No new experiments, solver family, exhaustive search or exact-boundary repair research. The separate funded comparison can improve retirement and disqualify gains, but may increase work, reduce harvested losses or leave a more concentrated residual stock book. No speed or optimality promise.

## Delivery order and stop boundary

1. **t-0243:** close the search decision using existing evidence and the reconciled specifications; preserve every research artifact.
2. **t-0257:** obtain explicit agreement to this lifecycle/API contract and authorize only `t-0258`, `t-0259`, and `t-0244`. Record approval in Backlog and reconcile the approved contract with both specifications before code. Promote only the explicitly authorized Phase C tasks as needed.
3. **t-0258:** implement operation ownership, progress, cancellation and cleanup for fresh and selection solves; remove optimizer elapsed limits through the client, HTTP owner, process supervisor, native solve, repair and validation. Preserve unrelated network/database protections. Wire progress and Cancel into the existing frontend review lifecycle.
4. **t-0259:** implement the two-mode solver input and one funded, grouped no-gain comparison on fresh requests; preserve exact fixed-group and empty-group intent.
5. **t-0244:** integrate owner validation, currentness, persisted results, review/export contracts and focused offline verification; obtain an independent Astra review and resolve blocking findings.
6. **Stop after Phase C.** Do not start `t-0245`, `t-0246`, or any later task; do not close the milestone or release the app.

**Non-release integration boundary:** Phase C delivers the new search/lifecycle and verifies both modes through synthetic API and service clients. Phase D still owns removal of prototype policy storage/controls and the final shared mode selector and review presentation. Do not quietly ignore, translate or hide old settings to make an intermediate app appear complete. Reject obsolete sizing inputs at the new contract. Until the coordinated Phase D retirement is complete and separately authorized for activation, normal fresh/selection API starts and their UI actions remain explicitly unavailable; only the isolated synthetic test composition exercises the new path. Saved current-format reads/exports remain available. Phase C is not independently deployable: no mixed-contract app release, automatic feature activation, legacy compatibility layer or private database upgrade. Progress/cancel components and typed client wiring are verified offline before final activation.

## Approved lifecycle contract

### Start, observe and reconnect

- Keep the existing fresh-run and selection POST paths, but acknowledge accepted work with **HTTP 202**, an operation ID and a status URL instead of keeping one HTTP request open for the solve.
- Fresh input: `request_id` (client-generated UUID, also the operation ID), `mode` (`orders_20` by default or `full_portfolio`), and optional proposed trade date. The client remembers the UUID before POST. No numeric sizing, time or reserve parameters.
- Selection input: `request_id`, expected confirmed `basket_revision`, and a required explicit list of unique optimizer-produced `selected_group_ids`; omission is invalid. The frozen run supplies mode, date and financial inputs. An explicitly empty group list means no SELLs, not a fresh search. Remove the unrelated 100-group ceiling so Full portfolio is not silently truncated; validate membership and input size against the actual run.
- Proposed read/cancel paths: `GET /api/v1/optimizer/operations/{operation_id}` and `POST /api/v1/optimizer/operations/{operation_id}/cancel`. The remembered client UUID retrieves active or terminal outcomes even if the acceptance response was lost. `GET /api/v1/optimizer/operations/active` discovers the account's active operation on reconnect. Status reads are local only; unknown/deleted requests never trigger automatic reposting.
- Poll status using the typed client. Show stage, not percentage, elapsed time, countdown or ETA: preparing inputs, comparing baskets, sizing/repair, independently validating, publishing, or stopping. Ordinary HTTP polling cadence is not a solve deadline.
- The backend owns work after acceptance. Navigating away, closing the page or losing the connection does not mean Cancel. Reconnect finds and observes the same operation; never automatically starts it again. Show “connection lost; operation state unknown” rather than claiming cancellation.
- Atomically deduplicate by `request_id` and canonical kind/run/revision/body before busy or currentness checks: identical retries return the original operation even after successful selection advanced the basket revision; reuse with different input is a conflict. For a new accepted request reserve the sole operation slot and freeze the source version and effective trade date once. Later retries never repin inputs or resolve an omitted date again. After explicit Activity cleanup, forgotten requests are not automatically retried.
- A small persisted operation record tracks request identity, kind, status/stage, frozen source/date/selection identity, result reference and terminal reason. It is planning history, not transition or execution state. Publish successful terminal status, run ID, resulting basket revision, basket and Activity event in one transaction so a crash cannot mark a committed result interrupted. On backend restart, unfinished operations become interrupted failures; never resume or rerun automatically, and ensure their native children cannot survive for later publication or slot reuse. Preserve completed run references. Any schema addition uses Alembic with one populated upgrade test against a temporary database.

### Ownership, concurrency and cancellation

- One active optimizer operation for the managed account, covering search, independent validation and cleanup; no backend or frontend mutation queue. A different request while busy returns a conflict naming the active operation. The UI offers Observe or Cancel, not an implicit restart. Duplicate requests are handled idempotently. A terminal display state does not free capacity until the old workers are reaped.
- Cancel is idempotent. Mark the operation non-publishable before stopping native search or validation; terminate and reap the owned process and release capacity before reporting terminal cancellation. Repeated cancellation shares the same cleanup owner. A cleanup escalation grace is a process-safety mechanism, never an optimizer completion limit.
- A short atomic publication boundary decides cancellation races. If cancellation wins, no result publishes. If commit already won, cancellation reports the completed result rather than claiming it was cancelled. No provisional candidate becomes a confirmed basket.
- Generation, accepted prices, policy, exposure publication and confirmed basket revision must still match at publication. Activity deletion fences active work, clears its operation/idempotency records along with planning history, and prevents late results or cleanup from recreating deleted rows. Keep capacity reserved until cleanup finishes; never delete financial facts. Any operation that loses ownership is superseded and cannot publish. No database session/write transaction spans a solve.
- Shutdown stops/reaps search and validation, releases capacity and prevents publication. A crash is recovered as interrupted, not as completion. Client response sequencing also prevents a late status or result replacing a newer displayed state.
- Preserve the last confirmed basket while fresh or selection work is pending, cancelled, rejected or failed. Mark it read-only when its inputs have become stale. Do not optimistically overwrite confirmed group choices.

### Outcomes and saved results

- Keep lifecycle status distinct from financial/search outcome. Active/stopping ends as completed, cancelled, failed, superseded or stale; interrupted is an explicit failure reason.
- Completed work distinguishes: validated result with all scheduled comparisons; validated best found with disclosed omissions; no beneficial trades in completed comparisons; inconclusive with no eligible validated result; and genuinely established infeasibility within the stated scope. Missing work does not establish no improvement or infeasibility. Never claim global integer optimality.
- Only a current, independently validated result with all comparisons required for its eligibility can replace a confirmed basket. Incomplete, inconclusive, infeasible or rejected selections leave the old basket unchanged; a partial fresh-run result is not permission to publish an incomplete selection. Record terminal diagnostics without inventing actionable legs.
- Successful publication freezes mode, effective order limit (20 or none), actual consolidated order/lot counts, source provenance, financial assumptions, comparison identities/results, funding/dependencies, warnings, omissions and stop/validation evidence. Reads and CSV/JSON export use those frozen facts, never newer prices or cache data. Responses include `basket_revision`; a result-specific read or export supplies its expected revision and either returns that confirmed basket or a revision conflict, never silently a later selection. Read metadata and legs from one consistent snapshot. No historical revision archive is added.
- A successful selection changes the confirmed basket atomically and advances `basket_revision`; selected group identity, original frozen inputs and mode remain stable. Stale revisions are rejected. Preserve the existing canonical run-level legs and shared BUY references (`d-0005`).

## Search and financial contract

- **20 orders** means at most 20 distinct consolidated BUY and SELL legs together. A multi-lot ticker SELL is one order; a shared BUY counts once. **Full portfolio** has no order, SELL-ticker or lot-count cap. Neither changes sale permission, financial ceilings, explicit full-exit consent or broker authority.
- Consider eligible opportunities beyond the review size. Keep the existing finite tax-region solver, bounded harvest variants and bounded repair; no elapsed limit, sentinel timeout, endless retry or speculative plateau loop. Preserve no trade, cash only, no harvest, loss-first and joint comparisons.
- **Owner clarification at t-0258:** keep OSQP's untouched vendor-default `time_limit=1e10`; no application time-limit override, sentinel or custom solver build. `d-0085` now explicitly permits this native dependency limitation. Cancellation/reaping and finite work remain mandatory.
- On fresh runs add exactly one funded alternative: group eligible loss/flat direct-stock lots by ticker, prioritize marked dollars, and leave room for required/useful ranked purchases. Use existing sizing, repair, accounting and validation machinery—not the offline driver in production. Consolidate and validate the actual rounded basket rather than slicing a larger result.
- Independently validate the available no-gain comparisons from identical frozen inputs and intent, select the strongest under the approved outcome priorities, then test gains against it. Gains need at least $1,000 extra stock retirement, inclusive, or strictly positive extra retirement completing the exit. Both financial ceilings remain binding. Missing required loss-first evidence forbids gains; unavailable optional work is disclosed, never counted as zero. If stronger no-gain evidence disqualifies the apparent gain winner, retain and consider the strongest eligible validated no-gain basket itself, not merely use it as a veto.
- Preserve exact remaining lot IDs/basis/partial quantities, 0.01-share BUYs, protected funds, meaningful ETF harvest value and replacement notional, rank, wash rules, settled funding, pooled DI proceeds, cash/drift priorities, independent tax/gain caps and advisory IVV warnings. No age-only sync gate, live read or automatic next batch.
- Fixed group re-solves require exact equality between requested and emitted SELL-lot sets: no added or silently dropped lots. Reject an unfulfilled or incomplete selection rather than substituting no trade or a fresh basket. Recompute BUY sizes and dependencies for the exact selected intent, including empty intent. Keep the existing selected-scope loss-first/cash counterfactuals needed to evaluate gains; they are comparison evidence only and cannot replace the selected set. Do not invoke the new unrestricted funded alternative on a selection.

## Verification and worker plan

Use sequential GPT-6.2-Sol workers at Medium for the authorized implementation tasks, with narrow file ownership and explicit handoffs. Use GPT-6.3-Astra for independent review of lifecycle/publication safety and the final integrated change. Only the three owner-approved model families may be used. Do not fan out financially coupled implementation before prerequisite contracts settle.

Test public outcomes at their owning layers:

- Deterministically controlled process tests for cancellation during native work and validation, repeated cancellation, shutdown, cleanup/capacity reuse and cancellation/publication races; no sleep-based speed assertions.
- API/client tests for accept/status/cancel, lost-response deduplication, reconnect, busy rejection, interrupted restart, stale inputs/revisions, Activity cleanup fencing and preservation of the last confirmed basket.
- Focused synthetic financial regressions for consolidated order counting, Full portfolio beyond 20, funded BUY room, stronger-baseline gain rejection, exact $1,000/final-exit rules, missing comparison, protected funds, wash/rank/funding and fixed/empty intent.
- Save/reopen/export round trips for new frozen evidence. A populated upgrade test for each migration. Vitest for UI state; real local Playwright flows only where warranted, using an isolated synthetic database, never API-mocked E2E or a private database.
- Run repository formatting, strict typecheck, relevant/full backend and frontend tests, generated API contract verification and frontend build; report actual results and remaining gaps. No research drivers, benchmark reruns, app elapsed-time telemetry or speed qualification.

## Deferred financial questions — block Phase D, not Phase C

Before transition/fill storage, obtain owner choices for:

- YTD edits and reconciliation: how to distinguish amounts already included in saved tax totals from newly confirmed fills (`t-0260`, `t-0261`).
- Tax-year rollover and tax-assumption changes during an open transition, preserving opening/current comparisons without inventing projections (`t-0260`).
- Corrections/reversals after partial fills or broker reconciliation, retaining exact basis, fees and one-time effects (`t-0261`, `t-0262`).
- Ambiguous or materially discrepant voluntary sync results and their explicit resolution (`t-0262`).
- Evidence required to treat proceeds as settled/spendable and to recognize locally recorded BUY lots (`t-0261`, `t-0262`).

No transition schema, fill workflow, settlement assumptions, shared-budget reset behavior or reconciliation UI is implemented in Phase C. Existing per-basket protections remain; Phase C is not advertised as the completed repeated-planning workflow.

## Pre-authorization review

GPT-6.3-Astra (High), Orca dispatch `ctx_35b1df5abe07`, completed a read-only review. This proposal incorporates its corrections for terminal recovery/deduplication, pinned inputs, atomic status/result publication, reset/cleanup fencing, revision-safe reads/exports, exact selected intent and scoped comparisons, retaining the eligible no-gain fallback, and API as well as UI activation hold. The reviewer ran no tests and granted no owner authorization. The coordinator checked the corrections; implementation and its independent acceptance review were pending at that checkpoint. Phase C is now implemented and independently accepted; see [the verification record](optimizer_phase_c_verification.md). Normal activation, Phase D, milestone closure and release remain held.
