# Phase C integration verification — t-0244

**Phase C independently reviewed and accepted. Not a release or activation.** The owner reported t-0234 human review complete and separately authorized Phase C in t-0257 (`d-0090`). This check integrates the accepted t-0258 lifecycle and t-0259 search under [the approved plan](optimizer_phase_c_implementation_plan.md). The normal fresh and selection controls remain disabled in the API and UI; only explicit isolated `AppOverrides` exercise planning. Current-format saved baskets can still be read and exported.

## Acceptance

Independent GPT-6.3-Astra High review (`ctx_c20ffe6cf115`, task `task_0237d0735260`) accepted the integrated Phase C paths and supplied verification evidence with no blocking findings. The coordinator accepted t-0244 after the accepted t-0258 lifecycle and t-0259 search. The reviewer inspected source, regressions and the final test transcript; it did not rerun suites or perform live verification. Backlog t-0244 records the durable completion handoff. This acceptance does not authorize Phase D, normal optimizer activation, milestone closure or release.

## Integrated path

1. Both HTTP starts go through `OptimizerOperations`. Admission deduplicates the UUID, reserves the account slot, and pins the mode, proposed date, and current source versions. A read-only preparation process freezes the inputs and checks the pinned versions. Selection checks the saved fingerprint and expected revision, then uses the original frozen inputs, date and mode. Empty intent means no SELLs, not a fresh run.
2. The existing finite solver searches the requested mode, with one additional funded no-gain comparison on fresh runs. Independent validation checks actual rounded legs, exact SELL lots and canonical funding links, and compares checked outcomes on identical inputs. Gains require usable loss-first evidence, at least $1,000 additional retirement or positive progress finishing the exit, and both financial ceilings. If the stronger comparison disqualifies gains, the checked no-gain basket itself can publish. Fixed selections cannot take that substitution. Protected funds, rank/wash, settled cash, exact quantities/tax, drift and advisory-only IVV behavior remain binding.
3. Publication rechecks generation, prices, policy, exposure revisions and basket revision. Basket, revision, Activity and terminal outcome commit together. Cancellation, stale input, supersession, rollback and restart keep their accepted ownership and reap behavior. Completed search, eligible partial fresh results, completed no improvement, inconclusive work and proven scoped infeasibility are distinct from failures and cancellation. Missing comparisons are disclosed; unproven or incomplete selections cannot replace a basket.
4. Result-specific reads and both export formats check the expected revision in one SQLite read transaction; a generic saved reopen reads the latest confirmed revision in one snapshot. Exact marks, policy settings and comparisons come from the saved snapshot. Round-trip coverage includes explicit exposure publication identity in the metrics; CSV metadata now carries the frozen price timestamp, effective batch settings, status, validation flag and no-trade reason alongside existing counts and review evidence. Terminal operation details retain the named comparison outcomes even when no basket is written.

## Concrete offline evidence

- [`test_optimizer_phase_c_roundtrip.py`](../backend/tests/test_optimizer_phase_c_roundtrip.py) uses the real worker, validator and writer on a 20-stock temporary book. **20 orders** produces 19 consolidated SELLs and one shared BUY; **Full portfolio** produces 20 SELLs and one BUY. A split holding keeps both exact lot quantities in one SELL; the protected completion fund stays held. After newer synthetic prices, exposure publication and policy, a new app lifespan **without** a planning override reopens the exact prior basket and exports its frozen facts.
- [`test_stock_exit.py`](../backend/tests/test_stock_exit.py) persists and reopens the independently selected A/C/ITOT fallback instead of the displaced gain winner. Both exports retain selected lot IDs, zero gross gain, checked funded/loss-first economics and both SELL links on the shared BUY.
- [`test_optimizer_api_integration.py`](../backend/tests/test_optimizer_api_integration.py) interleaves an export read with an actual selection commit. The guarded export returns the original revision, including its old legs. The Full-mode empty selection/retry regression checks atomic revision advancement, unchanged frozen mode/date/fingerprint, and conflicts on stale reads and exports. Existing tests cover exact nonempty/empty intent, missing evidence, independently rejected candidates, wash notices, stale source changes, cancellation/shutdown, recovery, Activity reset, rollback and preservation of the last confirmed basket. The runtime tests cover reaping before capacity reuse.

These are functional checks of the C4 decisions (`d-0084`–`d-0086`), not a repeat of the [search](optimizer_search_results.md), [order sweep](optimizer_order_sweep.md) or [batch sequence](optimizer_order_sequence.md) studies. The sweep showed that SELL caps could bind even at the same consolidated order limit, and that stronger funded no-gain work could disqualify an apparent gain result. The sequence showed why smaller baskets must be re-solved rather than sliced. The synthetic checks exercise those decisions; they do not reproduce the studies’ quantities, timing or tax deltas. There is no numerical-equivalence, integer-optimality, fixed-speed or live-account claim. The deployment assumptions remain local Linux with one backend owning the SQLite file. OSQP 1.1.3 retains its untouched vendor `time_limit=1e10` under `d-0085`; the app adds no optimizer elapsed limit, reserve, sentinel or timing telemetry. Reverting this integration is not a permissible way to restore the prototype start path or old financial permissions.

## Checks

Backend commands used `PORTFOLIO_DATABASE_URL=sqlite:///:memory:` and pytest used a fresh `--basetemp $(mktemp -d)` for isolated test databases.

| Check | Result |
| --- | --- |
| `mise run --output summary format`; `mise run --output summary typecheck` | Passed (canonical Pyrefly and Vue) |
| `cd backend && uv run pytest -q --tb=short --basetemp $(mktemp -d)` | 668 passed; 300 Alembic/SQLite deprecation warnings |
| Focused backend round-trip, validation, revision and activation tests | 13 passed |
| `cd backend && uv run python scripts/generate_api_contract.py --check` | Passed; routes and schemas unchanged |
| `cd frontend && npm test`; `npm run build` | 99 passed across 21 files; production build passed |
| `git diff --check`; d-0091 manifest and pinned research diff | Passed; 12 archive hashes match and the five research-only pytest modules remain excluded |

No browser/E2E, live provider, real brokerage, benchmark or archived study run. Phase C is complete; **work stops here**. Phase D policy/history retirement, final mode UI and activation require separate authority. YTD reconciliation, tax-year/assumption changes, corrections/reversals, disputed sync matches and evidence of settlement/confirmed lot identity remain owner decisions before transition/fill storage.
