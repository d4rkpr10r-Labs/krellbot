# Research benchmark

See the [fixed-runner procedure](fixed-runner.md) for matched measurements and regression checks on one machine.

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

## Public engine tape

Run the separate offline replay from the repository root with a fresh
output filename. The command refuses to overwrite an existing result.

```sh
uv run --no-sync python -m bench.tape spot-v1-report.json
```

The [v1 tape](tapes/spot-v1) is a synthetic MIT-licensed example.
`hourly.csv` contains 24 hourly bars starting at 2024-01-01 UTC. Prices
and volumes are invented. The market identifier selects the simulation
contract. No network or account is involved. The pack uses a two-bar
simple moving average. A crossing signal at a close orders at the next
open, with a 10% stop and the costs in `scenario.json`. The trade list
includes both a buy and a stop on the same bar. Volume does not establish
executable size.

The report contains 30 independent simulations in one process. Each
`engine_ns` interval covers `Backtester.run()`, including signals and
ledger updates. Input parsing and evidence derivation occur outside that
interval. Each sample carries its machine fingerprint and all reference
hashes. The public tape uses a different workload from the 100k browser
test. It cannot establish browser latency or another engine's performance.

The [reference](tapes/spot-v1/reference.json) uses the same compact JSON
hashing convention as NS20. The workload binds the `pack` and `scenario`
objects plus `csv_sha256`, the SHA-256 of the LF-terminated CSV bytes.
The ordered events are the full research trace. Decision rows contain
timestamp, long target, reason and stop price or null. Cash history rows
contain timestamp, cash, position and marked equity. The final ledger
contains the last three amounts without a timestamp. Ledger and stop
values use Python Decimal strings. The fills hash includes every leg
under its timestamp. The receipt hash covers the complete v1 receipt.
[ADR 1102](../docs/adr/1102-public-engine-tape.md) defines when to publish
a new reference. Any mismatch stops the report before output.

## Compare the public spot tape across engines

[The checked report](tapes/spot-v1/conformance.json) compares the current
Krellbot simulator with an independently implemented standard-library
interpreter. Reproduce it offline from the repository root.

```sh
python -I -S bench/independent_spot.py
uv run --no-sync python -m bench.conformance
```

The first command runs without site packages. The second prints both sets
of hashes and exits with an error on disagreement. It also checks the
native receipt against the original public fixture. Neither command makes
a speed comparison.

The [strategy](tapes/spot-v1/strategy.json) compares the close with the
two-close mean. A move from at or below to above buys, and a move from at
or above to below sells. The first two bars cannot form a cross. The next
open executes an order. Entry spends up to the cash balance including the
10 bp fee and 5 bp adverse slippage, rounding quantity down to eight decimal
places. A low reaching the stop 10% below the signal close sells at the
lower of the open and stop before slippage. This includes an entry-bar
stop and a later gap through a resting stop. A stopped bar cannot queue a
new order. The last entry signal has no following open.

This tape does not test every one of those rules. No close equals the
mean, and no low equals a stop. The open after each signal equals that
signal's close. No stopped bar carries an entry
signal, and no queued sale meets a stop on its own bar. The report is not
evidence for those cases.

For an adapter, use the exact input bytes and field layouts emitted by
`bench.independent_spot.replay`. Compute SHA-256 over UTF-8 compact JSON
with sorted object keys and ordered arrays. The digests cover exact text,
so equal values written differently do not match. Money strings are
Python `str(Decimal)` results, where trailing zeros count (`89.955000`).
Event numbers are Python float text (`103.0`).
Compare ordered events, decisions, fills, cash history, ending cash,
quantity and equity, plus event and fill counts. A missing field or
different workload cannot support an agreement or speed claim. See
[ADR 1104](../docs/adr/1104-public-spot-conformance.md).
