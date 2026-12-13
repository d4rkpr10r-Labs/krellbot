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

## Profiling the 100,000-bar case

Read the compute, poll and summary-render entries together. Compute
contains the nominal backtest and the zero-cost and stressed runs. Each
backtest retains its own ledger. Only the nominal run builds the visible
explanation. The poll interval includes the server's retrieval of the
published result before JSON rendering. Python consumers continue to
receive independent editable copies. A new result rebuilds its charts.
Selecting a bar retains them and loads its own detail and simulated fills.

The profile identified three avoidable operations. In the same 5,000-bar
prefix of the synthetic CSV, instrumenting the shared builder counted
three full traces before the change and one afterward. Receipt, fill,
ordered trace and cost hashes matched. Two HTTP reads previously requested
two mutable snapshots and now request zero. A row selection no longer
recomputes price markers. [ADR 1101](../docs/adr/1101-research-hot-paths.md)
records the lifetime rules. These checks measure work removed. The full
matched benchmark is required to establish latency.

On dense charts the renderer can otherwise mount tens of thousands of
marker nodes. Above 640 markers it combines paths by side and source
within four SVG units. Each timestamp and triangle remains present at
its original close. Within each dense column the color on top can change
where triangles overlap. This bounds the number of elements touched during
selection without changing the trace, the displayed line or the timer.

## Repeated navigation through 100,000 bars

Run `python -m bench.navigation /tmp/history.json` with the browser
prerequisites above. Choose a fresh output path. This runs a normal NS20
pair, checks its receipt against the control and visits 30 distinct offsets
on the same warm result. The timer begins at the click command with the
target already on screen. It ends when that button is pressed and the
visible detail matches the timestamp and formatted CSV close. The report
retains every duration, number of mounted buttons, environment and four
evidence hashes. The command fails if nearest-rank p95 reaches 250 ms.
This diagnostic has its own workload ID and does not replace the cold/warm
comparison. [ADR 1106](../docs/adr/1106-large-history-lines.md) describes
how dense price and equity lines preserve extrema and restore detail.
