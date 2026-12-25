# 0809. Compare saved revisions on the open result's conditions

## Status

Proposed for V-09.

## Context

A saved revision is a strategy's exact bytes, and a backtest's run record
names the revision it ran. Revisions can only be compared when their runs
share the market and timeframe, the dataset bytes, the window and holdout,
the bar times, the costs, the engine and the starting cash. The run id and
the receipt bind all of these except the starting cash: two runs with
different cash can share both. Since M31.7, every successful backtest
writes a costs record, `research-costs/<job_id>.json`, that states its
exact starting cash and names its receipt digest. Comparison history
already reads starting cash from it on that condition. The per-bar equity
file (ADR 0814) also records the starting cash, but only for runs since
V-08a of at most 1,000,000 bars, and checking it means reading up to
78 MiB a run. A holdout lock recorded after a development run can cover
bars that run scored.

## Decision

Serve `GET /api/v1/jobs/{job_id}/revision-comparison` from what finished
jobs stored, without starting a run or writing a file. The open result sets
the conditions. Each other saved revision of its strategy with a run on
exactly those conditions that passes every check gets one column, from its
newest such run. Every other revision with a run is listed once. When a run
of it on those conditions finds its saved revision gone, changed or another
strategy's, or a holdout lock over the bars, every run of it would fail the
same way, so it is listed with that reason at once and spends no more
checks. Otherwise it is listed as not checked when a run of it on those
conditions is past the bound below, or else with the reason its newest run
gives. A revision never run is not listed. A column needs all of these: the
saved revision's bytes hash to its id and are the pack the run scored; the
run id and receipt digest recompute; the receipt states the record's
inputs; the stored bar times match the open result's, bar for bar; no
holdout lock covers a bar the run scored; and its costs record names its
receipt and states the open result's starting cash. Confirmation runs are
never compared. A lock file that cannot be read refuses the whole
comparison. The locks are read again after the last column, so a lock taken
meanwhile hides what it covers too.

Read the starting cash from the costs record, not the per-bar file, and do
not add it to the run id, which would change every existing run id. The
costs record is used only as a condition: every figure shown comes from the
receipt the run record binds. Compare the cash as a number, so `10000` and
`10000.00` are the same cash. The costs record has no seal, so an edited
one that still names the run's receipt could admit a run made with other
cash. That run's figures are its own, and differ from what the stated cash
would give only through the rounding of order sizes, since the engine sizes
orders as a share of equity. Final equity has no source but the per-bar
file, so it is not shown: with equal starting cash, total return says the
same. Keep the order the runs were made, newest first after the open
result, with runs made in the same second in job id order, and rank
nothing. Serve the receipt's own digits as exact decimal text. Name each
column by its revision's saved time and by up to three fields where its
pack differs from the open result's.

Bound the work. Check the open result and at most seven other runs, newest
first, counting each bar-time comparison as a check. List at most 32
left-out revisions and count the rest. Run one comparison at a time in a
worker thread, apart from the per-bar reads, and answer 429 at once rather
than queue a second.

## Consequences

Runs from before M31.7, and runs whose costs record was not saved, cannot
be compared. The costs record has no seal of its own: a damaged file is
left out, but an edited one that names the receipt is trusted, with the
effect above. The saved time comes from the revision's meta, which has no
seal either. It only names the column, and one in any other form than the
draft store writes is not shown. The largest comparison, eight runs of
1,000,000 bars, took 0.46 s and under 1 MiB beyond the stored jobs on a
shared four-processor machine; each check is one pass over a trace the job
store already holds. The answer is at most about 40 KB. A revision past the
first seven runs checked is listed as `not_checked`, not shown. Sweep,
walk-forward, portfolio and stop-rule variants are not saved revisions, so
they are not compared here: that half of V-09 is in `docs/n1/DEFERRED.md`,
awaiting the owner.

Removing the route and the section leaves every stored file and every
other result view as they are.
