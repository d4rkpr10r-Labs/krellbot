# X-07d exact-head verification

On `5a7294e5b4fe6c26114a75ae7dc984f309570bc8`, tree
`f347f12ff66375aa05e6171fda4a559849f205cf`, 71 specialized checks passed
in a clean local checkout with Python 3.13 and frozen offline dependencies.

```sh
python -m pytest -p no:cacheprovider -q tests/test_ordered_trial_workers.py \
  tests/test_expanded_walk_forward.py tests/test_research_walk_forward.py \
  tests/test_walk_forward_benchmark.py
python -m bench.walk_forward ../walk-forward.json
```

Both modes ran the full 16-fold, 256-trial workload with synthetic inputs
and private paper homes. All six digests, including the workload, ordered
events, ledger, fills, receipt and study, matched the checked-in
`6203beac` reference and [the prior integration](walk-forward-1f24d99e.json).

| Workers | Measured processes | Trials | Held-out scores | Fills | Shared-host elapsed |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 1 | 4,096 | 16 | 41,024 | 47.832 s |
| 2 | 2 | 4,096 | 16 | 41,024 | 48.071 s |

[Exact-head walk-forward JSON](walk-forward-1023-5a7294e5.json) · SHA-256
`ba4f912a3f817b35a13f5c61f147d5b79654139c05d4bdfc0c2b62924722847d`.
These shared-host timings leave fixed-host qualification open.

## Hosted frontend cancellation retained

The [hosted frontend job](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49303980556/job/151703396198)
on the same head passed all 5,355 Vitest cases. Chromium dependency
installation began at 15:10:30 UTC on December 14, 2026. Playwright
started its 168 cases at 15:25:42 UTC. The job cancelled the browser step
at 15:30:12 UTC. The log records 92 passes and three existing inactive
demo captures among the first 95 listed cases. The 100,000-row browser
case passed with zero page errors, zero bad responses and one result
route request. The other 73 cases have no recorded outcome.

The hosted frontend job stays cancelled. The exact-branch walk-forward
check establishes the benchmark correctness evidence separately without
substituting for the unfinished browser suite. Finishing the existing
hosted check requires the runner's dependency setup and browser cases
to complete within the configured 25-minute job limit.
