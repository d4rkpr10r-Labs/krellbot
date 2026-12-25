# Research benchmark

See the [fixed-runner procedure](fixed-runner.md) for matched measurements and regression checks on one machine.

Use the repository's frozen Python 3.13 environment, Node 24, the frontend
lockfile and Playwright Chromium. Run from the repository root on a fixed
runner with power and concurrency settings held constant. Never use a live
home. The browser harness creates a fresh temporary home, runs with the
fake keyring and restricts the Python workstation to loopback.

For a full repeat from the repository root, prepare two detached
worktrees. The control predates the observers. Copy only the candidate's
measurement files onto the original application. Keep the two raw result
files outside the worktrees and retain any failed comparison.

```sh
set -eu
run_dir=$(mktemp -d)
git worktree add --detach "$run_dir/control" 19cf7caeca5fe41788a93a7069b1444061490a49
git worktree add --detach "$run_dir/candidate" HEAD
mkdir -p "$run_dir/control/bench"
cp "$run_dir/candidate"/bench/*.py "$run_dir/control/bench/"
cp "$run_dir/candidate/frontend/e2e/ns20-100k-rows.spec.ts" "$run_dir/control/frontend/e2e/"
for tree in control candidate
do
    (cd "$run_dir/$tree" && uv sync --frozen --group dev --python 3.13 &&
        cd frontend && npm ci --include=dev)
done
echo "$run_dir"
(cd "$run_dir/control" && uv run --no-sync python -m bench.runner "$run_dir/control.json")
(cd "$run_dir/candidate" && uv run --no-sync python -m bench.runner "$run_dir/candidate.json" --against "$run_dir/control.json")
```

After saving both results, remove the two temporary worktrees with
`git worktree remove` from the original checkout. The copied control
harness is untracked or modified in that worktree. Remove the temporary
copies and restore its original browser spec before removing the worktree.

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

## Profiling the 100,000-bar case

Read the compute, poll and summary-render entries together. Compute
contains the nominal backtest and the zero-cost and stressed runs. Each
backtest retains its own ledger. Only the nominal run builds the visible
explanation. The poll interval includes the server's retrieval of the
published result, and of its fill-model rows when the browser asks for
them, before JSON rendering. Python consumers continue to
receive independent editable copies. A new result rebuilds its charts.
Selecting a bar retains them and loads its own detail and simulated fills.
Choosing a row, and the fills read it starts, render nothing above the
charts: the summary, provenance, result panels and setup form stay as
drawn. This removes work from each selection. It has not been timed.

The profile identified three avoidable operations. In the same 5,000-bar
prefix of the synthetic CSV, instrumenting the shared builder counted
three full traces before the change and one afterward. Receipt, fill,
ordered trace and cost hashes matched. Two HTTP reads previously requested
two mutable snapshots and now request zero. A row selection no longer
recomputes price markers. [ADR 1101](../docs/adr/1101-research-hot-paths.md)
records the lifetime rules. These checks measure work removed. The full
matched benchmark is required to establish latency.

On dense charts the renderer can otherwise mount tens of thousands of
marker nodes. Above 640 markers it combines paths by side, source and
symbol within four SVG units, so a hollow diamond around a signal stays
in its own path. Each timestamp and symbol remains present at its
original close. Within each dense column the color on top can change
where symbols overlap. This bounds the number of elements touched during
selection without changing the trace or timer. On a dense line the
display retains the first, minimum, maximum and last value per plot column
in chronological order. A zoom applies that rule to the original closes in
its window, and shows every close once the window has at most four per
plot unit. Pinned inputs, raw export and source data remain
complete. The gross and stressed runs each reread the CSV. Identical
bytes, pack and ordered bar objects allow reuse of their parsed values
and immutable decisions within this one submission. Each simulation
executes its own ledger, entry protections and cost checks.

The first matched candidate also exposed repeated scans during detail
navigation. The workstation now checks once that bar timestamps are
numeric and strictly ordered. It uses binary search on that trace, with
the prior exact first-match lookup for other saved results. It folds
ordered fill legs into end-of-bar positions once per loaded fill response.
A backward selection therefore reads the last state at or before that
bar. The selected row still shows all of its original legs, including a
buy and stop in the same bar.

### Initial candidate missed the detail target

The complete [first matched measurement](history/cad0f36.json) at
`cad0f36` ran on the same shared Cloud CPU as the control. All 60 rows
matched the evidence and selected detail. The 30 cold runs had a
17,382.5 ms median and 316 ms detail p95. The 30 warm runs had a
20,653 ms median and 231 ms detail p95. The **cold p95 failed** the
strict 250 ms threshold. This population remains separate from any
subsequent run. Its measurements are provisional until repeated on
fixed hardware. The next renderer shares its parsed close series,
avoids the timestamp join table when there are no receipt trades and
uses relative triangle edges to reduce SVG parsing.

### Indexed results on the shared Cloud machine

The [complete candidate](candidate.json) at `2f5530cf` and
[control](baseline.json) at `19cf7cae` each contain 30 cold
and 30 warm runs of NS20 v2. Times are milliseconds. Reductions use
the corresponding control median.

| Population | Control median | Candidate median | Reduction | Bottom median | Middle median | Detail p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Cold | 41,418 | 14,988 | 63.8% | 64 | 31 | 232 |
| Warm | 40,706 | 18,269 | 55.1% | 34.5 | 23 | 143 |

All four hashes match across the 120 submissions. Each navigation
selected bar 50,000 and displayed 69.6489. Each candidate stage total
reconciles to its first visible summary within 0.01 ms. Both populations
passed the median, scroll and p95 checks on this computer. Neither
measured revision, `2f5530cf` or `cad0f36`, is in this repository. A
later separate run of 30 selections missed the 250 ms detail target at
1,011 ms. Its record is not in `bench/`. The current code has not been
timed. The shared CPU also ran intermittent low-priority work. These
measurements are provisional. The fixed self-hosted runner must repeat
the full comparison before a release claim.

Both P-02 records predate this branch's merge with later main changes,
including protection evidence in the trace and fill-model rows on the
result route. The figures above describe only the revisions they name.

## Repeated navigation through 100,000 bars

Run this separate check from the root of a clean checkout with the browser
prerequisites above. The report names the commit, so the command refuses to
start while Git sees any change, untracked file, assume-unchanged or
skip-worktree entry. Write the report outside the checkout under a fresh
name: one left inside it is an untracked file that stops the next run. The
command refuses to overwrite an existing result.

```sh
uv run --no-sync python -m bench.navigation ../navigation-report.json
```

It runs one unchanged NS20 smoke pair through `bench.runner --smoke`. After
the warm row is recorded, it selects 30 bars on the same warm result, from
bar 1,000 to bar 96,700, 3,300 apart. Each timer starts at the click, with
the row already on screen. It stops when that row is pressed and the detail
panel shows the row's own timestamp and its close from the seeded CSV. The
result route must still have been read only once.
[ADR 1106](../docs/adr/1106-large-history-lines.md) records the design.

The command refuses a selection that is missing, extra, out of order, or
wrong in its bar, timestamp, close, type or number of mounted rows (under
500). It also refuses a pair whose four simulation digests differ from
[the recorded control](smoke.json). It recomputes the nearest-rank p95 from
the 30 timings and writes the report once. The output ends with the pair's
evidence line and summary, then the report's `[bench-evidence]` line and
`{"p95_detail_ms": …, "limit_ms": 250}`. At 250 ms or more the command
exits with an error and keeps the report. The report holds each selection
with the pair's digests and machine fingerprint, and the whole smoke pair.

Check a saved report again from the repository root. It prints the p95
recomputed from the report's own selections and pair, or refuses.

```sh
uv run --no-sync python - <<'PYTHON'
import json
from pathlib import Path
from bench.navigation import validate

print(validate(json.loads(Path("../navigation-report.json").read_bytes())))
PYTHON
```

A consistent edit to a single timing passes that check. Compare the file's
SHA-256 with the `artifact_sha256` the run printed. CI and the fixed-host
collection never run the selections. No navigation result for the current
code is recorded here. A result measures this software on the computer it
names. It is not market performance and does not replace the matched
30-pair comparison on the fixed runner.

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

## Expanded walk-forward

Run the paired study from the repository root with a fresh output
filename. The command refuses to overwrite an existing result.

```sh
uv run --no-sync python -m bench.walk_forward walk-forward-report.json
```

It creates isolated temporary homes, 144 synthetic hourly bars and the
same SMA(2) study for one and two workers. Each of 16 folds trains on 16
bars and tests on the next eight. Eight account fractions × eight stops ×
four fee/slippage pairs give 256 trials per fold and 4,096 trials in all.

Each study is a production job, run by `JobManager` with
`KRELLBOT_RESEARCH_WORKERS` set to 1 and then 2. With two, the job scores
each fold's in-sample trials in two spawned processes and records them in
the planned order ([ADR 0711](../docs/adr/0711-ordered-trial-workers.md)).
The harness wraps the trial scorer, the receipt builder and the research
run in observers that pass every value through unchanged. In the job's
process it also swaps `trial_workers.score`, the function the job sends to
its processes, for one that installs the same observers in each process
and then calls the real scorer.

The observer reads each trace, fill leg and cash/quantity/equity path in
order. It matches every receipt to the stored trial or selected run. With
one worker every trial must run in the job's own process, and with two
none may, so a trial the processes failed to return cannot count as
parallel work. The comparison orders those hashes by fold, trial and
selected run, and includes all 16 out-of-sample scores. The study hash
covers the walk-forward answer the job serves, without the experiment ID
in its trial records, after checking that each record names its own job.
The job's own record, with its times and progress, is not part of it. The
harness rejects incomplete studies, evidence for a run the study does not
hold, fewer than two scoring processes on the parallel side, a changed
machine fingerprint or any hash mismatch.

Before it writes a report, the runner also checks both runs against
[the recorded pair](walk-forward.json): its 41,024 fill legs and its
workload, ordered event, final ledger, fills, receipt and study hashes. A
change that both workers share fails, even though they agree with each
other. The computer, source revision and elapsed time are not compared. The
expected values live in `bench/walk_forward.py`, so replacing the recorded
file cannot change them. CI checks that the recorded pair passes. Each
receipt names the engine version, so the receipt and study hashes are those
of Krellbot 0.9.7. A release that changes the version changes both without
any model change. The study hash also covers the labels, notes and rule text
the study returns, so rewording those changes it alone. The runner then
refuses, printing the value it got and the one it expected, until a reviewed
change updates the values in `bench/walk_forward.py`. See [ADR 1122](../docs/adr/1122-walk-forward-reference.md).

Check a saved report again from the repository root. A refusal for shared
drift names the first field that differs from the reference.

```sh
uv run --no-sync python - <<'PYTHON'
import json
from pathlib import Path
from bench.walk_forward import validate_for_publication

validate_for_publication(json.loads(Path("walk-forward-report.json").read_bytes()))
PYTHON
```

Elapsed time starts at production job submission and ends when the
terminal state is visible. It includes process launch, persistence,
digest instrumentation and polling.

[The recorded pair](walk-forward.json) ran on a shared 4-CPU Linux
computer with Python 3.13, at reduced priority beside other work.
`revision` names the commit whose application code ran. The harness and
this report were added on top of it. Both runs completed 4,096 trials and
16 out-of-sample runs with 41,024 fill legs, and every hash matched. One
worker took 24.7 s and two took 32.7 s. These are single observations on
a loaded, unpinned machine. They are not a speed result, and the fixed
self-hosted runner remains required for any speed claim.

The pair shows that one and two workers produced the same ordered
decisions, fills, final ledgers, receipts and study for this workload. It
does not cover more workers, other data or packs, other computers, or a
cancelled or time-limited study. The bars and prices are invented, so the
returns are not market performance.

The CI test checks the recorded report's fields, its internal consistency
and that it measured this workload, without rerunning the study. It also
runs one serial fold of eight trials through the same observers. Timings
from that smaller workload are incomparable.

## Large recording replay

[This command](large-replay.md) replays the synthetic 10,000-frame
prediction recording once through the authenticated import route and
writes a receipt that names the clean commit and the computer that ran
it. It checks correctness and carries a timer. It is not a speed result.
