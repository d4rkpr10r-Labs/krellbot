# 0807 · Show the stored backtest on the comparison's bar times

**Context** **Why different?** lines up paper and the replay bar by bar.
The research run the comparison links is a third simulation of the same
bars, stored as a job with a bar-by-bar trace and side files for its
fills and costs. It is not on screen. Placing its rows by position would
move decisions across missing candles, and putting the replay in its
place would show evidence that was never recorded.

**Options** Run the backtest again for the page, which spends a run and
shows a new result instead of the stored one. Write a marker beside each
job when its fills are saved, which changes stored data. Or read the
stored job as it is, join it on exact bar time, and show what cannot be
read as unknown.

**Decision** A paged comparison reads the newest succeeded single job
whose run record names the linked run, after every pack, data and
holdout check, and only when the run used the replayed data. Newest
means the latest creation time, kept to the second, then the larger job
id: of two jobs created in one second the larger id is read, before and
after a restart, and it need not be the one submitted last. The job
must pass the checks the run evidence applies: its run id recomputes
from its inputs and its receipt digest matches. Starting cash is not
part of the run id, so it is read from the job's costs file. It is
shown beside the replay's with pack, data, engine version, first
evaluated bar, first traded bar, fee and slippage, compared by exact
value and cash by amount. A setting that differs is named with both
values; one that cannot be read is unknown.

The replay evaluates up to 720 bars of history before its first traded
bar and trades none of them. A research run evaluates and trades from
its own first bar, so that bar is compared with both. Only when all nine
settings match do the two step the same candles from the same state,
and only then does the screen call them the same. The run's last bar is
given too. Its first and last bar come from its coverage record and
count only when its trace agrees; otherwise both are unknown. A run
queues no order and closes no position because it ends, so a later end
changes no earlier bar, and a listed bar after an earlier end has no
backtest bar.

A bar joins on its exact time, and only when the trace's candle is the
replay's candle. A time the trace repeats, lacks or writes as anything
but a whole number is unknown, and so is a bar inside the run's declared
holdout. A bar's fills come from the job's fills file. An empty list
means no fill only when the record is complete: the fills file names the
job and holds every leg the costs file counted for the same receipt.
Otherwise a bar without a recorded leg is unknown. Each file is read
once, as a regular file within a size limit (32 MiB for fills, 64 KiB
for costs), and a repeated key refuses it. Nothing is written. A lane
that cannot be shown is unavailable with its reason, and any failure
while reading leaves the comparison as it was.

The screen draws the page's bars in three lanes, one per mode, on a
time axis. Its slider is the panel's one selected bar, so the bar list,
the decision markers and the evidence move with it and move it.

**Consequences** A batch member keeps no trace, so its lane is
unavailable. The trace is bound to its job only through the receipt
digest and the matching candles: these are local files, and the checks
find mismatches, not forgery. A job whose costs file is missing, names
another receipt or could not reconcile its legs never reads "no fill".
The newest-1,000 view, the comparison's other fields and all stored data
are unchanged.

**Reversal** Remove the reader, the lane fields and the panel. Nothing
stored depends on them.
