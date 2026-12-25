# 0809. Compare saved revisions on the open result's conditions

## Status

Proposed for V-09.

## Context

A saved revision is a strategy's exact bytes, and a backtest's run record
names the revision it ran. Revisions can only be compared when their runs
share the market and timeframe, the dataset bytes, the window and holdout,
the bar times, the costs, the engine and the starting cash. The run id and
the receipt bind all of these except the starting cash. Only the sealed
per-bar equity file (ADR 0814) records it, as its first row. Checking that
file for a long run means reading it: about 78 MiB at the 1,000,000-bar
cap. A holdout lock recorded after a development run can cover bars that
run scored.

## Decision

Serve `GET /api/v1/jobs/{job_id}/revision-comparison` from what finished
jobs stored, without starting a run or writing a file. The open result sets
the conditions. Each other saved revision of its strategy gets one column,
from its newest run on exactly those conditions, and every other revision
is listed with a reason. A column needs all of these: the saved revision's
bytes hash to its id and are the pack the run scored; the run id and
receipt digest recompute; the receipt states the record's inputs; no
current holdout lock covers a bar the run scored; and its per-bar file is
sealed, bound to the run, and starts at the open result's starting cash.
Confirmation runs are never compared. A lock file that cannot be read
refuses the whole comparison.

Read the starting cash from the per-bar file rather than add it to the run
id, which would change every existing run id. Keep the order the runs were
made, newest first after the open result, and rank nothing. Serve exact
decimal text: the receipt's own digits and the last per-bar mark.

Bound the work. Check the open result and at most seven other runs, newest
first, counting each bar-time comparison as a check. List at most 32
left-out revisions and count the rest. Run one comparison at a time in a
worker thread, inside the per-bar reads' turn, and answer 429 at once
rather than queue a second.

## Consequences

Runs without a per-bar file (older runs, runs over 1,000,000 bars, or a
file that could not be saved) cannot be compared. The largest comparison
took 28.2 s and 516 MiB beyond the stored jobs on a shared four-processor
machine, with an answer of about 4 KB (at most about 20 KB), and a per-bar
read can wait behind it that long. A revision past the first seven runs
checked is listed as `not_checked`, not shown.

Removing the route and the section leaves every stored file and every
other result view as they are.
