# Archived optimizer research sources

Under `d-0091` these 12 files are revision-pinned historical research, not maintained application entry points. The following SHA-256 digests identify the preserved source at `57b208d89fdd5eb492664c89a00aa9367e3327fe` (paths relative to the repository root).

```text
57683de5816e92365031707856bbcdf086cfb55e77d8078480576f33994b36a3  backend/scripts/benchmark_optimizer.py
fdd61cf1f3bdc821b3b987c24dc38133678c55b73f7908affcd4b59c8af96c84  backend/scripts/compare_optimizer_quality.py
9e0f169314db7f73634409fa3109687df80b810e9e0adf928bb6107b7636da67  backend/tests/optimizer_baseline_corpus.py
1a882c1a919d03783c402e765a45c6d6c08476af3492906e78625c53eb00ee8c  backend/tests/optimizer_order_sweep.py
25e97bf52972406bd1cf66c82d033ef35d36993c3c0455c4b46efe39666e6edd  backend/tests/optimizer_quality_reference.py
030cc6f0eb97b07a248eac18206f99813e888a15af2bea866ec7f63107a21b0f  backend/tests/optimizer_representative_reference.py
51384f9a92a34f1df938734e470c1ab85da5db138f210a0d5b12dc8d0d62bb86  backend/tests/optimizer_search_trial.py
bfc593e3545f6de41018ac99a1ff9774935b436456a0364b51927856d9a79449  backend/tests/test_optimizer_benchmark_harness.py
eee51ab7a356d7b575812af716680f29c8cfb6f44a377e988ea16b2aa678227f  backend/tests/test_optimizer_candidate_starvation.py
3b8f7f535fe9b0573d0bb0c557333d3018bff17df03c3ded75499966427e9fe0  backend/tests/test_optimizer_quality_comparison.py
e39e77fdf237b1d1277777e85dfaac1a2d56d685030609a4445daa99ce30e591  backend/tests/test_optimizer_quality_reference.py
14e0af744d117a5309d674eebec30083d9dd888468664970688e5ff7c9f0449b  backend/tests/test_optimizer_representative_reference.py
```

`backend/pyproject.toml` excludes these 12 files from Pyrefly and the five `test_*.py` entries above from default pytest collection. Do not run the archived experiments against current application code. Benchmark fixtures shared with maintained tests, including `test_optimizer_benchmark_fixture.py`, stay in the normal checks.

## C1 manifest builder (`d-0092`)

The C1 manifest builder is pinned separately at `75247b79eca5b7ccf5bd3153cb1aaa7708a78716`. It uses historical custom order limits retired in D1. Exclude only this additional file from Pyrefly; pytest collection and all other checks are unchanged.

```text
d6a21539087417df313fd70d861d536f89297d98157692eeede769ee740a8cda  backend/tests/optimizer_search_cases.py
```

These are preservation pins, not measurement pins. For the original measured revisions and artifact hashes use the existing [baseline corpus](optimizer_baseline_corpus.md), [baseline t-0217](optimizer_baseline_t0217.md), [candidate-starvation report](optimizer_candidate_starvation.md), [search results](optimizer_search_results.md), [order sweep](optimizer_order_sweep.md), and [order sequence](optimizer_order_sequence.md). For the comparison methodology see the [quality protocol](optimizer_quality_protocol.md). No study was rerun to produce this manifest.
