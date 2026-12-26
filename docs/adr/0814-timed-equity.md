# 0814. Keep each bar's backtest equity beside the receipt

## Status

Proposed for V-08a.

## Context

The receipt's equity curve has at most 64 points, so it cannot show where
a long run lost money or fill a zoomed chart window. The 13-key receipt,
the research detail and the stored `{legacy_receipt, trace}` result stay
pinned (M35), so none of them can carry a per-bar series. The run id
leaves the starting cash out: two runs with different cash can share a run
id and a receipt while their marks differ, so a series keyed by run id
alone could serve one run's marks for the other. Research datasets may
repeat a time or miss bars. A path built from three 64-character digests
can pass Windows' 260-character limit under a long user name.

## Decision

The nominal run of a research.backtest keeps, for every bar, the engine's
equity mark and the receipt's buy-and-hold mark, recomputed from the same
records in the same thread and context, as exact fixed-point text. The job
manager encodes and hashes them before it takes its lock, then writes them
once to `<home>/research-equity/<job_id>.json` by atomic replace, under
the lock and before the job reads as succeeded, as it writes the analytics
side-car. Only that write runs under the lock. Neither step can fail the
job: any failure in either, running out of memory included, leaves it
succeeded with no file. The job record is written first: a workstation
that stops between the two writes leaves a succeeded job with no file,
which answers `equity_unavailable`. The file is keyed by job id like the
other research side-cars, names the job, the run id and the receipt
digest, and opens with the SHA-256 of its body. A run of more than
1,000,000 bars, or with an amount longer than 64 digits before or 128
after the point, keeps no file, so nothing is written that a read would
refuse.

`GET /api/v1/jobs/{job_id}/equity` reads the file outside the lock, since
a finished job never changes, and reads one file at a time: at the
1,000,000-bar cap a read and its response hold about 0.5 to 0.8 GB. Only
other per-bar equity reads wait their turn, on the event loop and in no
worker. A turn ends when its worker is done, whether it answered or
raised. The server does not cancel a request whose client has gone, so a
read abandoned by closing the page still finishes and keeps its turn until
then. It serves the marks only when the digest, the job, the run id and
the receipt digest match, the run record still hashes to its run id and
names its receipt, and each row's time equals the trace's time at the same
position. It adds each bar's drawdown and the UTC monthly returns under
the receipt's 28-digit context. A repeated time keeps all its rows. Two
bars in a row that are not exactly one bar apart (missing bars, a repeated
time, bars closer together or further apart) leave the month of the later
bar without a return, and the month of the earlier bar too when that bar
closes before its month ends, so no return bridges bars the data does not
have. A file that fails any check is 404 `equity_unreadable`; no file is
404 `equity_unavailable`. Neither names a path. See
[Research charts](../research-visuals.md).

## Consequences

The receipt, the stored result, the run record and every hash are the same
with or without the file. Storage grows with bars: about 67 bytes a bar,
6.7 MB at 100,000 bars beside a 60 MB job record, and about 68 MB at the
1,000,000-bar cap. Per-bar equity reads take turns, so one waits for the
read before it to finish (about 3 seconds at the cap), even when that
read's page was closed. At the cap the series adds about 0.1 s (was 0.5 s)
to the time the job manager is busy saving a finished job; writing the job
record itself takes longer, about 1 s at 100,000 bars. The digest detects
damage, not who wrote the file. A home backup includes the file; a
strategy bundle does not. Nothing deletes research jobs or their
side-cars, so these files are kept as long as their jobs. Removing the
writer and the route leaves every other file as it is.
