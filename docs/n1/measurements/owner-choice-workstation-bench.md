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
