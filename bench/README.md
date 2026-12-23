# Research benchmark

Use the repository's frozen Python 3.13 environment, Node 24, the frontend
lockfile and Playwright Chromium. Run from the repository root on a fixed
runner with power and concurrency settings held constant. Never use a live
home. The browser harness creates a fresh temporary home, runs with the
fake keyring and restricts the Python workstation to loopback.

```sh
uv sync --frozen --group dev --python 3.13
(cd frontend && npm ci --include=dev)
uv run --no-sync python -m bench.runner baseline.json
# After applying the change on the same machine
uv run --no-sync python -m bench.runner candidate.json --against baseline.json
```

Each invocation rebuilds the frontend. The [paired workload](../docs/adr/0032-benchmark-pairs.md)
uses 30 cold starts and 30 warm repeats. The input is the NS20 seed,
100,000 synthetic hourly bars, SMA(2), Kraken SUIUSD and 10 basis points.
This is simulation timing only. The result omits home paths and job IDs.

## Recorded control

[Baseline](baseline.json) contains every serial v2 observation on the
shared Cloud computer. The application under test was 19cf7ca. Each
population has 30 samples. The raw records include the machine fingerprint.
These timings describe this machine under shared load. They cannot
establish the fixed self-hosted runner's release gate.

| Submission | Median visible | Median bottom | Median middle | p95 detail |
| --- | ---: | ---: | ---: | ---: |
| Cold | 41,418.0 ms | 832.0 ms | 419.0 ms | 4,368 ms |
| Warm | 40,706.0 ms | 502.5 ms | 432.0 ms | 4,568 ms |

## Interpreting the results

Read the cold and warm summaries separately. Each row contains the time to
visible result, bottom and middle scroll checks and time from selecting
the middle row to its own visible detail. Workload v2 measures navigation
through the exact destination. Bottom waits for row 99,999. Middle waits
for the button for row 50,000 without a fixed sleep. Detail clicks that
same button, checks its selected state and waits for the close unique to
that row in the visible panel. The measurement records the actual selected
timestamp and displayed close. A mismatched identity invalidates the run.
Never compare these samples with v1. The event hash covers the trace in order. Separate
digests cover the complete fee-bearing fill sidecar, receipt and final
Decimal cash, quantity and equity. Missing or disagreeing evidence aborts
comparison. Every digest uses SHA-256 over sorted-key compact JSON.

For smoke checks add `--smoke` to both commands. Pull-request CI runs
one pair on the base and one on the candidate using the same harness,
on the same runner. Any digest difference or greater than 20% regression
in median time to visible result fails this gate. A smoke comparison is
insufficient for a performance claim. The full comparison requires both
medians to fall by at least 25%, no median scroll regression, and nearest-rank
p95 detail latency under 250 ms in each population.

## Where the time went

Each measured submission records `first_summary_ms` and `stages_ms`.
The browser's click to the first visible total-return value is partitioned
into the following elapsed milliseconds.

| Stage | Boundaries |
| --- | --- |
| queue | First job persistence through worker dispatch |
| load | Worker start through the nominal data checkpoint, including pack validation |
| compute | Data checkpoint through the completed runner, including cost reruns |
| store | Completion through persisted result |
| poll | Stored result through the start of the response render |
| serialization | JSON response rendering |
| dispatch_and_transfer | Click through completed body less the server interval, including launch and browser delivery |
| parse | Browser resource completion through resolution of the native JSON reader |
| summary_render | JSON readiness through the first visible result metric |

The durations must add up within 0.01 ms after rounding. The independent
`run_ms` timer includes the Playwright click command and its wait for a
visible result. [ADR 0045](../docs/adr/0045-research-stage-clocks.md) records
the measurement definitions and limitations. No timing enters a receipt.
