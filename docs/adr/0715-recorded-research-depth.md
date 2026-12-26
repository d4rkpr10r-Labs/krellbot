# 0715. Check a Research fill against the book recorded at its bar's open

## Context

A single Research backtest fills at the next bar's open with candle
slippage, and says nothing about the size a book could take then. The
workstation records Kraken and Coinbase books every 15 seconds. An earlier
draft of this check bound each new job's fills to its receipt in a new
file, so jobs saved before it could never be checked, and a failed write
made a job uncheckable for good.

## Decision

`GET /api/v1/jobs/{job_id}/recorded-depth/{bar_ts}` takes the session gate
of the other job reads, refuses any query and any bar time that is not 1
to 15 digits before it reads anything, answers an unknown job 404, and
does its reading off the event loop. Every answer past the gate is
`no-store`. It writes nothing.

It reads only the job's saved records, checked as the exact window export
checks them: the run ID recomputes, the receipt has the recorded digest
and states the run's inputs (as in the revision comparison, an older
receipt need not state every one), and the trace has exactly one row at
the bar's time. The fills record, read bounded and never through a link,
must name the job and hold every leg the costs record counted for that
receipt, as the paper comparison requires. A confirmation run is refused,
as the window export and the revision comparison refuse one, and so is a
bar inside the run's declared holdout, ends included, as the paper
comparison never shows one. Altered amounts that keep the leg count are
not detected, as elsewhere.

It walks the first leg on the bar with its exact quantity and the run's
fee rate. A stop leg's time inside the bar is unknown, so a stop first on
the bar reads unknown, and a stop later on it is left out. The book is the
row stamped last at or before the open, on exactly `spot-{venue}` and the
pair, at most 15 seconds old (one recording interval). The 64 recordings
on each side of it must follow one another in time, and the rows stamped
just before it and just after the open must be its neighbours in
sequence. Otherwise the clock stepped near the open, or two rows share a
time, and the outcome is unknown. A step further away, or a clock wrong
without a step, cannot be seen. A bookless row at the open is a gap, and
an older book never stands in. The archive must be a regular file, so a
link, folder or pipe reads unknown without being opened.

## Consequences and reversal

The result is one isolated order against one recorded book, with no
wallet, and never evidence of a real fill. Partial fills never change the
backtest, its balances or later decisions. No new file is stored, so
nothing needs backing up, migrating or removing with a job, and older
results are checked as they are. Runs from before M31.7 keep no costs
record and are refused. The holdout lock store is not read: like the
trace and the paper comparison's bars, this reading follows the run's own
declared holdout. Removing the route and the panel reverses the change.
