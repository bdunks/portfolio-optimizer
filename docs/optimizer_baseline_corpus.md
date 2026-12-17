# m-018 synthetic baseline corpus and measurement plan (t-0216)

> **Historical preparation plan:** Measurements and owner acceptance are now recorded in [t-0217](optimizer_baseline_t0217.md), pinned to `adea056`. The original preparation instructions and evidence below are preserved; current assessment scope and readiness are governed by Backlog `m-019`/`t-0194`.

Preparation only. This is **not** the integrated measurement, an acceptance threshold, or authorization to start t-0217/m-019. Runtime settings for preparation were confirmed from `PI_PROVIDER`, `PI_MODEL`, `PI_REASONING_LEVEL`: `openai-codex/gpt-6.2-sol`, **Medium**, as requested. Starting checkout: clean `optimizer-baseline-improvements` at `f7838c29fe8e7082a510f5e79290234093c10caf`. P0 `2ee8ff3`, t-0205 `8ca1fcc`, t-0206 `2a656ae`, spec clarifications `63f84d3`, and corrections `8085d1f`, `33e8d3d`, `f7838c2` were verified ancestors. The last four were not ancestors of cached `main` (`9005b66`); do not choose `main` by name. Pin and verify the exact clean integrated revision before measuring. No merge, policy change, production search change, live inputs or broker access.

Read [the quality protocol](optimizer_quality_protocol.md) and decisions `d-0002` (exact tax and final validation), `d-0003` (one 10 s deadline), `d-0004` (broker boundary), `d-0056` (existing bounded search), `d-0057` (verified date gaps review-only, independent blockers prevail), and `d-0062` (unchanged loss, gain-cap and tiny BUY rules). `d-0020`/`d-0052`/`d-0054` govern the flat policy, fractional quantities and saved ETF rank. `d-0060` is historical approval for the offline t-0206 experiment only.

## Corpus and pins

[`optimizer_baseline_corpus.jsonl`](optimizer_baseline_corpus.jsonl) is the frozen inventory (57 rows, SHA-256 `167a11784627ce0a788fc4ee29a634a080d8c96a175c0b771b7b750a02e3d144`). It pins case IDs, policy revision IDs, generation, trade date, seeds (`null` = deterministic construction), sizes, caps and checksums. `source_checksum` preserves existing fixture provenance for the small, 21-case and t-0205 inputs. The historic scale source hashes cover the lot ID/unit basis/quantity sequence (or its hash plus scenario name), **not** every policy/market value. `canonical_sha256` is SHA-256 of sorted compact UTF-8 `FinancialInputs.to_provenance()` with `source_checksum=None`; use this digest for matched-input identity. New cases use that canonical digest as the request checksum. The test-support placeholder `test-checksum` is not provenance. The recorder at `backend/tests/optimizer_baseline_corpus.py` only builds offline fixtures and captures output from the existing `ProcessSupervisor`, `optimize_worker` and `validate_candidate`.

| Group | Inputs and coverage | Freeze repeats |
| --- | --- | --- |
| `small` (5) | `backend/tests/optimizer_quality_cases.py`, `offline-small-cases-v3`, seeds `20261113`–`20261117`, 2026-11-13, 2 positions/3 lots each. Fee-consolidation (legacy name, no positive-fee policy), reserve-repair, loss/gain offset, tiny replacement BUY and sector look-through. Use existing comparator; no second measurement in the recorder. | 2 serial passes, reference 512 assignments / 2 s per case |
| `scale21` (21) | `backend/tests/optimizer_benchmark_fixture.py::build_optimizer_benchmark_inputs`, 2026-11-05, 460 positions/2,500 lots each. Seven basis seeds `4602500`–`4602506` in **each** of `baseline`, `replacement_buy`, `recent_loss`. Baseline caps 10/20/12; the controlled paths use 1/2/2, required acquisitions/clearance tested separately from same-sleeve ETF rank. Treat the three scenarios as separate regimes. | 2 serial passes; 14 outcomes per scenario, 2 per ID |
| `controls` (4) | `medium-40`: first 40 held positions and their 240 lots/transactions from baseline seed `4602500`, same quotes/candidates/exposures and policy. t-0205 starvation, t-0206 municipal-preferred policy control, and `starvation-gap-7d`: 3 positions/6 lots each, 2026-12-01. t-0205 already blocks `MUNI` BUY via verified past loss; gap adds missing dates after that sale while retaining it, not a claim of clearance. | 2 per ID; additionally reproduce the t-0205 finite reference once outside timed series |
| `caps` (3) | Identical t-0205 positions, lots, marks, coverage, tax and scoring; from 2 SELL tickers / 2 SELL lots / 3 total orders change exactly one cap at a time: 1/2/3, 2/1/3, 2/2/1. Count actual shortlist pruning and published use independently; a different cap being slack does not establish absence of displacement. | 2 per ID; compare paired to t-0205, not a pooled rate |
| `tiny` (3) | [t-0210](optimizer_tiny_buys.md) fixtures B (beneficial optional), D (avoidable optional), R (mandatory positive replacement); 2026-11-13, 0–1 positions/lots. Each is its own policy/fixture; same-input omission is the comparison. The documented C/S/E control/subset checks are functional, not timed cases. | 2 per ID; run documented assertions once; D additionally records fixed owner rechecks even if the native result changes |
| `di` (18) | 1 DI stock/2 lots at $100 and preferred ETF, 2026-11-13. Terms and per-share P/L match gain brief A/B: +$60 ST and −$80 LT (`offset`) or −$20 LT (`cost`). 100% within-US ETF target, 90% US sleeve target, same account/prices/weights within profile. Cross $0/$60/unset gross gain budget with $0/$12/unset incremental tax-cost cap **within each frozen profile**. Exact fixed one-share-per-lot A and B probes separate feasibility from solver discovery. | 2 per ID; 9 regimes per profile, no cross-regime search-quality rate |
| `tlh` (2) | t-0205 losses qualify at 10%/$1 in both; retained-loss target $4,000. YTD LT −$5 (headroom) versus −$4,000 (saturated), all other economic inputs fixed. Report lost modeled credit separately from eligibility, dollars harvested and cleanup. Also run [t-0208](optimizer_tlh_objective.md) matched threshold/zero-rate/replacement probes once. | 2 per ID; compare as distinct tax profiles |
| `stress` (1 input) | t-0206 exit-sleeve pressure on scale seed `4602500`: move held `VB` and `VXF` to a 0%-target/0-band exit sleeve; canonical hash matches historic input. Current greedy only, 3.8 s and 2.3 s overall, each with 0.6 s reserve. Neither is a production timeout or a timing comparison to historic experimental tiers. | 5 per stress budget; keep separate from 10 s series |

### Prior evidence and unsupported legacy cases

- **t-0205 (`8ca1fcc`):** [`optimizer_candidate_starvation.md`](optimizer_candidate_starvation.md) and `backend/tests/test_optimizer_candidate_starvation.py` are in the tree. Current regeneration exhausted **448/448 assignments and canonical baskets, 106 feasible**; six one-share lots × `US_ETF` bounds 0–6 whole shares; 5 s limit. Historical/current pilot baskets: `MUNI-1`+`MUNI-2` + BUY 4 `US_ETF` exact `−397/18000`; same proceeds and BUY size, `DI_A-1` replaces `MUNI-2`: `−359/6000` (improves `17/450`); resized mixed BUY 5: `−1297/18000`; both DI lots + BUY 5: `−207/2000`. The latter wins only the finite whole-share search and increases max sleeve drift from 20 to 40 pp versus native. The executed-loss restriction and both qualified DI omissions matter; not an argument that the economic weight or risk preference should change.
- **t-0206 (`2a656ae`, d-0060):** the same relative brief stores the historical 100-trial table, input recipes and limits. Git commit is docs-only: it **does not** carry raw JSONL, runner, scratch cores/patch or assertions. The Backlog archive at `/home/quest/.cache/portfolio-optimizer-t0206.2mz9pA/t0206-offline-benchmark.tar.gz` existed here and matched `5bb047fc442fbc943e8fca428de23ab009615e02c9de6ee3d6cd38a06182a0eb`. After listing and extracting to scratch, `verify_results.py` checked 100 trials; `summarize.py` reproduced `summary.txt` byte for byte (SHA-256 `762933e39733e66d857fba65256c746d9f53c59f87ab5a6921c48e6fde1ab45b`). The bundled baseline core blob is `3419951d858aa7fbb24964e6bbb976f8da1b0cb0`, matching `8ca1fcc:backend/app/optimizer/core.py`. The separate `/tmp/t0206-review-v1.patch` was absent (the archive includes its experimental production patch, not the historical review patch). All three input canonical digests regenerate from the tree. Raw history requires the checked archive; neither measured reruns of alternate tiers nor local archive availability is required for this corpus. Only the six-lot exact witnesses and recorded results carry forward, not the experimental code. No 100-trial rerun here.
- **21-case lineage (t-0184/t-0190, 8f52d2dd → 863833c):** `etf0182-benchmark-inputs.pkl` had SHA-256 `a4a647ec2ad16b947cf121464a10831903d9331c3e45b94428d6f2a1a7e122e7`. All four local `scratch/evidence/SHA256SUMS` entries checked. A fresh pickle from the in-tree generator, seed outer/scenario inner, CPython 3.14.10 highest protocol, matched this hash **and** the local file byte for byte. No pickle was loaded. The clean-checkout measurement uses the generator, not the historical pickle or runner. Historical 21/21 exact ties lack same-sleeve ETF harvest/rank-fallback coverage; their p95/max is historical, not the integrated result. The four historical feature inputs (`harvest_replacement`, executed-loss day +30/+31, `two_same_sleeve_losses`) were added at `03e5acc`, fixture code removed at `fc0cab2`; not 21-case rows. Current focused rank/wash regressions and `tiny` R cover applicable behavior; do not claim matched replay of those feature arms.
- **Legacy control set** (`fixtures.pkl`, historical SHA-256 `ec2c064e20cbb885c15afc947ad33a0f76da4a18a87e7a128a24aa0d16fc7281`): local file and manifest verified, but the builder imports experimental helpers not in the integrated corpus. Historical `no_trade` vs witness scores: `ten_stock_52` `99611/500000` vs `70511/500000` (SRC SELL 1 + DESTETF BUY 0.01); `one_tiny_control` `67391/500000` vs `38291/500000`; `scale_2499` `5728981/50000000` vs `5628981/50000000` (explicit empty SELL subset, DESTETF BUY 0.01). Not clean-checkout comparators here. Likewise, t-0045/t-0088/t-0089/t-0091's legacy miss rates are historical leads, not expected results; the present five families, supported fees, funding mechanics and fractional domain differ. Do not recreate old fee assumptions, load old pickles, or open an experiment to close these gaps.
- **d-0062 omission witness:** validate 90 `NEWETF` + 0.01 `SATETF` on D: `625499999/312500000000000`; omit only the latter at unchanged size: `1274499951/1250000000000000` (less is better; two → one order, $999 → $1,000 cash); omit and put $1 into the main BUY: `1269499961/1250000000000000`. Accepted independently on identical frozen inputs, no SELL or dependency changes. B is a control where the $1 is beneficial (`1/625000000` vs `49/2500000000` omitting); R's replacement-only omission is rejected (`etf_tlh_replacement_missing:SATETF:SATALT`). Omitting the entire R harvest also clears the dependent main BUY's SELL ID before exact revalidation. Report actual current production separately from these fixed witnesses; no minimum order size or deletion heuristic.

## Reproduction and measurement commands

Run in a clean checkout with the pinned toolchain and dependencies already available offline (from `backend/`, `uv sync --locked --offline --group dev` if needed and caches are populated). Use one quiet host, no parallel workers, same environment for every arm. Record full SHA, clean status, artifact file/source hashes, Python/OS/CPU/library and solver versions, seed order, timing definitions and any failed setup; hash result files, not timestamps as comparison keys. From repo root, pin generator, runner, validator/reference, docs and dependency bytes with `git rev-parse HEAD`, `git status --porcelain`, and:

```sh
sha256sum backend/uv.lock backend/tests/optimizer_baseline_corpus.py \
  backend/tests/{optimizer_benchmark_fixture,optimizer_quality_cases,optimizer_quality_reference,optimizer_representative_reference,optimizer_test_support,test_optimizer_candidate_starvation}.py \
  backend/scripts/{compare_optimizer_quality,benchmark_optimizer}.py \
  backend/app/optimizer/{core,runtime,validation}.py docs/optimizer_{baseline_corpus.jsonl,quality_protocol.md,tiny_buys.md,gain_budget.md,tlh_objective.md,candidate_starvation.md}
cd backend
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
out=$(mktemp -d /tmp/optimizer-baseline.XXXXXX)
uv run --offline --no-sync python -m tests.optimizer_baseline_corpus > "$out/manifest.jsonl"
cmp "$out/manifest.jsonl" ../docs/optimizer_baseline_corpus.jsonl
wc -l "$out/manifest.jsonl"
sha256sum "$out/manifest.jsonl"
```

To regenerate historical pickle **bytes only**, without loading them or using local files, run from `backend/`:

```sh
uv run --offline --no-sync python - "$out/regenerated21.pkl" <<'PY'
import pickle
import sys
from pathlib import Path
from tests.optimizer_benchmark_fixture import build_optimizer_benchmark_inputs

rows = []
for seed in range(4602500, 4602507):
    for scenario in ("baseline", "replacement_buy", "recent_loss"):
        inputs = build_optimizer_benchmark_inputs(seed, scenario)
        rows.append({"case_id": f"seed-{seed}:{scenario}", "checksum": inputs.source_checksum, "inputs": inputs})
Path(sys.argv[1]).write_bytes(pickle.dumps(rows, protocol=pickle.HIGHEST_PROTOCOL))
PY
sha256sum "$out/regenerated21.pkl"
```

Run bounded witness and diagnostics checks (not samples for production latency):

```sh
uv run --offline --no-sync pytest -q -s tests/test_optimizer_candidate_starvation.py > "$out/starvation.log"
for stem in tiny_buys tlh_objective gain_budget; do
    awk '/^```python$/{p=1;next} p && /^```$/{exit} p' "../docs/optimizer_$stem.md" > "$out/$stem.py"
    PYTHONPATH=. uv run --offline --no-sync python -B "$out/$stem.py" > "$out/$stem.log"
done
uv run --offline --no-sync pytest -q tests/test_optimizer_api_integration.py -k optimizer_diagnostics --basetemp "$out/api"
```

**For the later freeze only** (two passes in the same order, no outcome-dependent retries or extra searches), from `backend/`:

```sh
for rep in 1 2; do
    uv run --offline --no-sync python -m scripts.compare_optimizer_quality \
        --case-count 5 --seed 20261113 --max-reference-assignments 512 \
        --reference-time-limit-seconds 2 --production-timeout-seconds 10 \
        --validation-reserve-seconds 2 --output "$out/small.$rep.json" > "$out/small.$rep.log"
    for group in scale21 controls caps tiny di tlh; do
        uv run --offline --no-sync python -m tests.optimizer_baseline_corpus \
            --group "$group" --measure > "$out/$group.$rep.jsonl"
    done
done
for budget in 3.8 2.3; do
    for rep in 1 2 3 4 5; do
        uv run --offline --no-sync python -m tests.optimizer_baseline_corpus \
            --case-id t-0206-large-with-exit-v1 --measure --stress "$budget" > "$out/stress.$budget.$rep.jsonl"
    done
done
```

This is 112 nominal workers plus 10 stress workers, apart from the witness/functional checks. The existing `uv run --offline --no-sync python -m scripts.benchmark_optimizer --trials 7 --seed 4602500 --scenario {baseline|replacement_buy|recent_loss} --output FILE` is an alternate **operational** report, not an extra planned pass or source of economics; it includes fixture construction in total time and uses a stricter ready-only acceptance counter. Do not mix its timing with recorder samples. `backend/tests/optimizer_representative_reference.py::search_representative_best_known` is an existing seeded heuristic (generated whole-share candidates, supplied exact incumbent retained), **not** an enumerator; not invoked on scale in this freeze. Any separately authorized probe needs its own seed, candidate/time budget, comparator version, stop reason, and best-known label.

## Comparison and reporting rules

1. **Pairing:** match by case ID, canonical input hash, policy/validator scope and repeat. Same-lot fixed witnesses are matched-basket evidence, not search optima. For cap, coverage, TLH and DI changes, pair only the explicit controls; compare progress within the policy series, not objective/search gaps across different objectives or constraints. Record any changed semantics and recompute matched evidence, never attribute them to search. Raw history, the current comparable-policy cohorts, and stress get separate tables. No rate is a live probability.
2. **Reference accounting:** follow the quality protocol: only complete reference searches under fixed, explicit whole-share SELL-lot and BUY ticker bounds qualify for exact rates. Report theoretical/examined/unique/feasible counts, limits and stop reasons. The five small universes each have 48 assignments (three one-share lots × `ETF_A` 0–1 × `ETF_B` 0–2), including no trade. Never clip fractional/out-of-universe legs; exclude those from exact denominators and show exclusions, failures and any cutoff separately. Complete reference with feasible result but no feasible production result counts as missed feasibility if comparable; separate owner-valid/in-domain but strictly worse objective as missed improvement. Report numerators/denominators by unique case per pass, not pooled repeats. The legacy small comparator ranks and exports the owner's reported Decimal `objective_value`; label its ties at that precision, not as exact rational ties. Use exact fractions for the recorder and fixed-witness comparisons; no round-to-cents ranking. A signed absolute gap is `J_native − J_reference`; no percentages needed. A completed tax-region loop does not imply quantity-grid or shortlist completeness; complete whole-share reference is **not** a fractional or global optimum, and the validator shared by both sides is not an independent tax model.
3. **Economics:** preserve exact legs, ticker, lot IDs, shares, marks, dependencies/order sequence and owner reasons. Compare exact weighted band/allocation/tax/cleanup components, improvement from independently validated no trade, exact signed ST/LT realized P/L, gross positive per-lot gain and gross losses from signed lot effects (not signed term totals), remaining gain budget, applicable modeled loss-credit headroom and qualifying versus realized loss dollars. Report incremental tax cost and benefit (negative of modeled tax delta), trading costs, proceeds, buying notional and cash/settled funding left, separately. Tax unavailable stays unavailable. For fixed witnesses use the same marks, denominator, wash assumptions and exact dependency state. Report raw signed deltas and absolute p95/max with sample counts for each economic and drift measure, not one composite number.
4. **Allocation, transition and materiality:** use exact pre/post portfolio and sleeve dollar values, sleeve weight `100 × value / portfolio value`, signed target residual in pp and max absolute drift across comparable sleeves. Report sector look-through drift only with complete comparable exposures/targets (the small comparator calculates it against ITOT; elsewhere null when unsupported), within-US ETF and DI levels in dollars and share of US, change toward target in pp, DI remaining basis/shares/value and positions/lots exited. Note zero US denominator as undefined. Per BUY report shares, exact notional and replacement dependency; the 0.01-share order is a sizing observation, not a $ threshold or omitted-order pass rule. Show whether validated omission/redistribution changes drift, score, economics and cash. For each SELL ticker, SELL lot and total order cap report used/limit/slack, including distinct consolidated SELL tickers and BUYs; identify binding and pruned capacity separately. If a comparison loses economics or worsens drift, say which measure despite the lower total objective.
5. **Diagnostics and status:** keep worker metadata and bounded decision diagnostics (v1) with per-stage eligible/qualified/wash-blocked/review counts, pruning reason/cap/near misses, shortage of BUY capacity, selected vs omitted, planned/retained/attempted/skipped variants and regions, solver/fallback/stop reasons, winning quantities/repair and exact score vs no trade. `ready`, `no_trade`, feasible `search_incomplete`, rejected/malformed, deadline/validation/capacity errors and supervisor timeout stay separate; no worker metadata on a supervisor timeout. Independent no-trade valuation is a comparator, not fallback permission. Reserve and deadline checks use monotonic wall; reject a result for measurement eligibility if accepted too late. The synthetic API test proves only saved diagnostic persistence/review behavior; use the quality protocol's read-only SQL on scratch DBs, never a local brokerage DB.
6. **Latency:** serial actual process, from supervisor call (includes process start/return/reap) through final owner revalidation, with 10 s overall / 2 s reserve in nominal lanes; no-trade comparator and serialization run after the recorded interval. For timeouts retain wall to exception/reap and report timeout numerator/attempted, not invented worker duration, score or diagnostic state. Publish count, p50, nearest-rank p95 (`ceil(.95*n)`), max for all attempts and separately accepted-on-time attempts; report worker, supervisor and owner-validation components when available. For fewer than 20 samples p95 is max; no statistical SLA claim. The small comparator timings have their own schema and reference time is separate. No persistence/HTTP overhead is in these durations; if measured separately label it and do not add unrelated per-stage percentiles. No acceptance threshold learned from this corpus.

## Preparation verification

On the starting integrated code with Python 3.14.10, CVXPY 1.9.3, OSQP 1.1.3, CLARABEL 0.11.1, NumPy 2.5.4, SciPy 1.18.1 and HiGHS 1.16.0 (Linux x86-64):

- Manifest regenerated twice byte-identically (57 rows); 21-case pickle byte-identical to checked historical artifact. Recovered t-0205/t-0206 checks are above. For t-0206 archive validation, after `sha256sum` and `tar -tzf`, use `tar -xzf "$archive" -C "$scratch"`, then `backend/.venv/bin/python "$scratch/verify_results.py"` and `backend/.venv/bin/python "$scratch/summarize.py" "$scratch" | cmp - "$scratch/summary.txt"`. This checks recorded trials, not alternate search on current code.
- `tests/test_optimizer_candidate_starvation.py`: 1 passed, complete 448-assignment reference. Python blocks for tiny BUY, TLH and gain-budget all completed; gain budget checked 48 exact baskets/regimes, tiny D omissions revalidated. API diagnostic pytest: 2 passed, 7 deselected (8 existing Alembic warnings).
- `uv run --offline --no-sync pytest -q -p no:cacheprovider tests/test_optimizer_quality_reference.py tests/test_optimizer_representative_reference.py tests/test_optimizer_quality_comparison.py tests/test_optimizer_benchmark_fixture.py tests/test_optimizer_benchmark_harness.py`: 32 passed (2 existing solver warnings).
- Individual recorder smokes (`--measure --case-id ID`): scale `seed-4602500:baseline` owner accepted 11 legs; `starvation-gap-7d` owner accepted with three review records; `t-0210-D` preserved the avoidable BUY; `di-offset-gain-60-tax-0` owner accepted +$60 gross gain, −$102 tax delta; `di-cost-gain-None-tax-0` accepted no trade vs `di-cost-gain-None-tax-None` closing both lots with $60 tax cost. Smoke observations are not full cohort results or tail latency estimates.
- Single-case comparator smoke (`--case-count 1` with all other freeze flags unchanged): exhaustive 48/48; production `ready` but fractional/out of reference domain, excluded from exact-rate denominators. Cap smokes (`--measure --group caps`) owner-accepted all three; respectively used 1/2/2, 1/1/2 and 1/2/1 (SELL tickers/lots/orders). One 2.3 s stress smoke returned `WorkerTimeoutError` without worker metadata or owner output. Fixed D recorder rechecks exactly matched all three independently accepted scores above.
- `mise run --output summary format`, `mise run --output summary typecheck` and `git diff --check` passed.

No entire freeze pass, archived alternate-support replay, broad suite, live integration, or owner acceptance in t-0216.
