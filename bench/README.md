# Research benchmark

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
selection without changing the trace or timer. On a dense line the
display retains the first, minimum, maximum and last value per plot column
in chronological order. Pinned inputs, raw export and source data remain
complete. The gross and stressed runs each reread the CSV. Identical
bytes, pack and ordered bar objects allow reuse of their parsed values
and immutable decisions within this one submission. Each simulation
executes its own ledger and cost checks.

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

The [measured 30-click series](navigation.json) on `c7f1159e` had a
69 ms median, 95 ms p95 and 185 ms maximum. Each selected close and
timestamp matched the seeded CSV. The paired simulation digests matched
the control. The shared Cloud CPU makes these observations provisional
until repeated on fixed hardware.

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
passed the median, scroll and p95 checks on this computer. The shared CPU
also ran intermittent low-priority work. These measurements are provisional.
The fixed self-hosted runner must repeat the full comparison before a
release claim.

### Integrated trace and equity views

The workstation now keeps selection and fill reads inside the loaded
trace. A row change updates its pressed state and detail without rendering
the research form, result metrics, loaded trade table or revision panel.
The provenance and linked charts still update together when zoom changes.
Each successful result load creates a fresh trace session. A late fill
response from a previous load cannot populate a new session, even when
the client returns the same result object again. The virtual scroll
container stays mounted, so focus survives a successful reload. If two
manual loads overlap, only the newest one can publish a result or error.
A slower automatic read for that job cannot replace a successful manual
refresh or clear the new selection.

Run the isolation probes in `frontend` with
`npm run test:unit -- --run ResearchView.traceIsolation ResearchView.resultReuse ResearchView.revisionIdentity`.
Check latency separately with the guarded NS20 pair and large-history
workload above. The warm history p95 covers 30 selections on one loaded
result. The full NS20 comparison still needs 30 cold and 30 warm
submissions on each revision.

### Checking the history result in a log

`bench.navigation` prints a `[bench-evidence]` JSON line for
`ns20-warm-100k-navigation-v1` immediately before the existing p95
number. Match its `artifact_sha256` against the complete history JSON.
The line identifies the revision, machine, 30 selections and shared
ordered events, fills, receipt and ending ledger. Keep that file.
The preliminary cold and warm submission is a different workload.
A p95 of 250 ms or higher still fails after the file is saved.
See [ADR 1118](../docs/adr/1118-benchmark-output.md).
