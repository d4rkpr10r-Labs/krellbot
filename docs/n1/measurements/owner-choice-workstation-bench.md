# Shared workstation checks after the GuidedWatch choice

These checks used synthetic inputs on a shared Linux instance. The
benchmark gates still require the designated fixed machine and the
reviewed integrated revision. See the [runner package](../fixed-runner/README.md).

The local checkout at `1f24d99e215e50ac29dd4de1a3e7240b1253a668` adds
the inverse GuidedWatch regression from #933 to the archived
`45e0c930837e1a0a5b22ea90af2820054cc5dadb` candidate. The change matches
the committed diff of `905ccff4c2caeccf14325bd76870c0030701b63f`
byte-for-byte. The combined tree is
`36c6a6d92d8e1bfd530271629c6c4a5a778373a1`.

## Harness tests

With a fresh synthetic home, Python 3.13 and live access disabled, this
selection ran once and passed all **59** cases.

```sh
python -m pytest -p no:cacheprovider -q tests/test_fixed_host_benchmark.py \
  tests/test_benchmark_stages.py tests/test_history_navigation.py \
  tests/test_navigation_output.py tests/test_expanded_walk_forward.py \
  tests/test_walk_forward_benchmark.py tests/test_walk_forward_publication.py
```

## X-07 full walk-forward

```sh
python -m bench.walk_forward ../walk-forward.json
```

| Workers | Measured processes | Trials | Held-out scores | Fills | Shared-host elapsed |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 1 | 4,096 | 16 | 41,024 | 90.288 s |
| 2 | 2 | 4,096 | 16 | 41,024 | 85.899 s |

Each run used 16 folds and 256 trials per fold. The workload, ordered
events, final ledger, fills, receipt and study digests matched for both
worker counts and matched the checked-in reference. The shared machine
ran other work. Treat elapsed times as observations for these runs.
The fixed-host trial still needs its own measurements.

[Walk-forward JSON](walk-forward-1f24d99e.json) · SHA-256
`ef4de0d890b3c3bbfd747111ebf07e485cac07e441327a818713472363bd5b92`.

## F-02, P-02 and P-04 browser dry run

```sh
python -m bench.navigation ../navigation.json
```

The original 100,000-row Chromium case passed on this checkout. The one
cold submission reached the result in 37.861 s and its warm repeat in
62.672 s. All 30 warm detail selections matched the expected price and
preserved the reference ordered events, receipt, fills and final ledger
digests. The navigation wrapper exited 1 because p95 was **1,336 ms**
against the strict 250 ms limit. Median was 276.5 ms and maximum was
1,930 ms. The shared-host run establishes neither a candidate speedup
nor a fixed-host outcome. Both output files retain every observation.
No trial was repeated.

- [Cold and warm smoke JSON](smoke-1f24d99e.json) · SHA-256
  `29965dc3d1402d91048b9c55c2a8d2e0d3cc29f07eb21d6d45e994bb5e980e27`.
- [Thirty navigation observations](navigation-1f24d99e.json) · SHA-256
  `0e47f338b5f755c04e2d70a23153f4ae66387b04fddc751ef8691acdcf2cd38f`.

The current run reports the same machine fingerprint and 37 mounted trace
buttons per selection as [the 741 ms result](navigation-ab2b099e.json).
Its slowest selections occur at different rows. The new #933 patch
changes one GuidedWatch test. Since the 741 ms result, the Research view
edits affect its separate Batch panel. The single-run trace and its
100,000-row driver have the same source bytes. Different shared-host
loads can still affect the product and driver. We did not collect a new
event trace or static control in this run.

The [prior event trace](trace-e8dd7090.json) measured 8.6 ms p95 from
click capture until the matching detail appeared in the DOM. Its separate
[static browser control](static-e8dd7090.json) reached 841 ms p95 with no
application code. The endpoints and run conditions differ. These
observations do not isolate a new code bottleneck or explain the 1,336
ms result. The new failed gate remains part of the evidence.

On the designated idle Linux workstation, use the same reviewed
integrated commit and pinned dependencies for both commands. From the
trusted collector run `python3.13 -m bench.fixed_host ../matched-results
--candidate "$CANDIDATE"` for the full matched populations. From the
candidate run `.venv/bin/python -m bench.navigation ../navigation.json`
for 30 warm selections. Keep the complete outputs and any failures.
If navigation misses there, collect the click-to-DOM trace and
static-driver diagnostic separately under the same machine allocation
to isolate app time from driver scheduling.
