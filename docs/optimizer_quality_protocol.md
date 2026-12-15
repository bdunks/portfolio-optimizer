# Offline optimizer quality-reference protocol

This protocol defines how offline optimizer quality comparisons are recorded and measured. The small fixtures in `backend/tests/test_optimizer_quality_reference.py` verify the reference enumerator's mechanics; representative comparisons run via `backend/tests/optimizer_representative_reference.py` and `backend/tests/test_optimizer_quality_comparison.py`. Synthetic case results remain distinct from live user portfolio distributions.

## Reference boundary

`backend/tests/optimizer_quality_reference.py` enumerates only whole-share SELL allocations and BUY quantities in the caller-supplied finite `CandidateUniverse`, including the no-trade vector. It consolidates selected lots into one canonical SELL leg per ticker and records explicit assignment, canonical-basket, and feasible-basket counts. The assignment and time limits are mandatory; a cutoff means `complete: false`, and a best observed basket is not an optimum. An exact optimum is claimed only after every distinct basket in that finite universe was owner-validated.


This legacy reference domain is narrower than t-0180 production quantities: BUYs may use 0.01-share increments and SELLs may use exact partial-lot quantities. A complete whole-share enumeration therefore does not establish quality coverage for fractional baskets. Keep fractional behavior evidence separate and bounded in focused production tests; benchmark coverage checks only verify a positive dependent BUY lies on the 0.01-share grid.

The reference uses the owner's `validate_candidate` for feasibility and exact Decimal financial evaluation/objective scoring. This avoids production search reuse, but the validator is shared with production and therefore is not an independent proof that the tax, accounting, or other financial semantics are correct. The reference does not establish an optimum outside its explicit universe. Larger reference searches, if later added, must be labeled best-known unless complete enumeration proves otherwise.


If a later production search uses a disclosed convex surrogate for nested soft-allocation terms or fixed fees, record that surrogate and its scope. Such search approximations remain provisional until broader quality results are reviewed; exact owner-validator financial scoring and all final feasibility/tax gates are mandatory for evaluated candidates.
## Comparison records

For every later production/reference comparison, retain the case ID and fixture version, input checksum, policy and validator/reference versions, explicit SELL-lot/BUY-ticker bounds, theoretical assignment count, assignments and canonical baskets examined, completion/stop reason, wall-time and assignment limits, and any source-generator seed (or explicitly record that the case is deterministic and has no random seed). Store the production candidate and its independently revalidated common-owner result. Keep synthetic fixtures distinct from captured user inputs; synthetic case frequencies are not estimates of user or market probabilities.

Only cases with a complete reference search and comparable frozen inputs enter exact small-case denominators. Report larger/incomplete reference runs separately as best-known evidence. Do not select or tune acceptance thresholds from the tiny hand-built fixtures.

## Planned measures

- **Missed feasibility:** numerator is comparable cases where production yields no owner-validated feasible basket in the comparison domain but complete reference enumeration finds at least one. Denominator is complete reference cases with at least one feasible basket. Also publish raw numerator and denominator; cases with no feasible reference basket are reported separately, not counted as misses.
- **Missed improvement:** among complete reference cases with a feasible optimum and an owner-validated feasible production basket in the same domain, numerator is cases where the production objective is strictly worse than the reference objective. Denominator is that comparable subset. Use exact Decimal comparison; equal objectives are ties. Report missed-feasibility cases separately rather than mixing them into this denominator.
- **Objective gap:** report the absolute Decimal difference `production_objective - reference_objective` (lower is better). Never publish an objective-gap percentage for a zero or negative reference objective; prefer absolute gaps for all cases and suppress the percentage when its denominator is nonpositive.
- **Economic gaps:** retain signed per-case deltas for incremental tax cost, estimated tax benefit, and estimated trading cost (production minus reference; positive cost deltas are worse, while benefit deltas must be interpreted with their sign). For allocation and sector dimensions, compare maximum absolute post-trade target drift in percentage points under the same frozen policy and denominator. Report raw per-case values plus the nearest-rank 95th percentile of absolute deltas and the worst absolute delta for each measure; state sample counts and the nearest-rank rule. Do not combine dollars and drift into an unlabelled score.

These are measurement definitions, not success thresholds. Publish actual data only after the broader, representative comparison harness has run and its inputs, bounds, versions, completion counts, and limitations have been reviewed.

## Inspecting saved decision diagnostics (t-0213)

From `backend/`, run `uv run pytest tests/test_optimizer_api_integration.py -k optimizer_diagnostics --basetemp <fresh-scratch-directory>`. The two synthetic databases cover a recent wash conflict and a tight lot cap. Open **only those synthetic SQLite databases** read-only. For t-0205, inspect `screening`, each variant's `sell_pass` and `shortlist_capacity_used`, and `winning_shortlist_final_counts`. For t-0210, start with the bounded positive `winning_region.solver_quantities` sample, then read the winning repair attempt's `before`, `steps`, and `after`, and compare `final_objective` with `no_trade_objective`.

```sql
SELECT id, json_extract(metrics, '$._decision_diagnostics') AS evidence
FROM optimizer_run;
```

- Evidence version 1 describes the **currently saved basket publication** (an authorized successful subset solve replaces it; a rejected selection does not). Older rows may have no record. A supervisor timeout cannot supply unreturned worker data. Git revision is the checkout's `HEAD`, not proof of a clean working tree; it is `unknown` when unavailable. The record is not an API, export, warning source, or an additional solve.
- In screening counts, one SELL event means one lot and one BUY event means one configured ranked candidate. Tickers are distinct **within** a stage/side/sleeve/type row. `null` sleeve/type is a subtotal, not an unknown sleeve; `unassigned` denotes a missing sleeve. Types can overlap; use untyped rows for totals rather than summing types. Stages are observations along a pipeline, not disjoint portfolio populations. A wash rejection counts once even if it has multiple reasons. `clearance_lot_cap` is capacity pruning of a required bundle, not a history exclusion.
- A SELL pass reports the first pruning condition reached by each **unit** (one trigger with any required clearance lots), not a counterfactual list of lots that would have traded under looser caps. A trigger may appear elsewhere as clearance. BUY rank picks are distinct from BUY order-slot pruning. `shortlisted_not_selected` is relative to the winning shortlist; on `no_trade`, none of the variant shortlists were published. Final slack and shortlist fullness do not establish causality.
- Variant status counts and skipped regions distinguish a sampled detail cutoff from an incomplete search. Up to 12 rows per ordinary sample, four detailed regions per variant plus the winner, and eight repair validation observations per attempt are retained. Grouped count maps stop adding new breakdowns at the 256-row budget (aggregate totals remain), and report omitted increments. `omitted` is null when the tail is deliberately not counted; `truncated` still indicates a sampled tail. Exact objective/score strings are rational numbers, and oversized values are null. Final minus no-trade uses the same exact validation objective; continuous solver values are relaxation evidence, not directly comparable.

The [t-0205 cross-sleeve comparison](optimizer_candidate_starvation.md) uses the same worker evidence and exact owner checks to distinguish lot-cap pruning from preference on a fixed synthetic input.

### Instrumentation baseline

The t-0213 before/after run used baseline `b73698d` and the initial instrumented worktree (before the peer-review payload cleanup) with the same synthetic inputs and installed solvers:

| Check | Result |
| --- | --- |
| Five small quality cases, seeds 20261113–20261117, 512 assignments / 2 s per reference | Matching frozen checksums, exact production legs and lot quantities, independently validated outcomes, and warnings in all five pairs. All references exhausted 48 assignments each. All five production baskets fell outside the whole-share reference domain, so missed-feasibility and missed-improvement denominators are both 0. |
| Five actual-process baseline trials, seeds 4602500–4602504 (460 positions, 2,500 lots; 10 SELL tickers, 20 SELL lots, 12 orders) | All trials independently accepted before and after; each emitted 11 legs (one BUY, 20 SELL lots). Total including worker startup and owner validation p50 2.614 → 2.631 s; nearest-rank p95 2.868 → 2.970 s. Screening p50 1.132 → 1.207 s. Five sequential trials are a timing sample, not a regression threshold. |
| Serialization | 52,082–64,898 worker JSON bytes across the five large trials; JSON encoding took 0.25–0.34 ms per trial, measured separately from solve/validation (not SQLite write latency). SQLite's compact extraction of the saved tight-cap and history-gap records was 24,695 and 9,065 bytes, respectively. |

No live inputs, live broker calls, or claims about the quality of fractional recommendations are part of this comparison.
