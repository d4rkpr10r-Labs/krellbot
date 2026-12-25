# 0718. Export the exact scored window beside the canonical receipt

## Context

A Research backtest's receipt states its window as two UTC dates, `from`
and `to`, so a run over part of a day exports a file that cannot say which
bars it scored, and a rerun from it can cover more bars. The receipt's
bytes are evidence: the run record stores their SHA-256, **Export result**
saves exactly those bytes, and the raw disclosure shows the stored result.

## Options

Adding times to the receipt, or to what **Export result** saves, changes
pinned digests. A per-job preference would make one button save different
documents. Copying the form's times can describe another run, or a range
wider than the data held.

## Decision

A separate authenticated GET route,
`/api/v1/jobs/{job_id}/result/window/download`, answers the stored receipt
with three keys added: `export_schema` (`krellbot.research-window.v1`),
`from_ms` and `to_ms`, the opens of the first and last bars the run scored,
in UTC milliseconds. The times come only from the saved job's own records,
never from the request, a clock or the form, and only when those records
agree: the run ID recomputes from the run's inputs; the receipt has the
record's digest and states its inputs; the coverage record names the same
market and data, and the trace's first bar, last bar and bar count; the
receipt's dates are those bars' dates; and the bars lie inside the range
the run asked for. Otherwise it refuses with `export_window_unavailable`. A
result saved before jobs kept run and coverage records (Krellbot 0.9.7 and
earlier) is refused with `export_window_unrecorded`. A job with no backtest
result, of any kind, is `result_unavailable`, as the canonical download
answers it.

A confirmation run, a run whose declared holdout shares a bar with the
scored ones, or one whose bars a current holdout lock of the same strategy
and market covers, on any timeframe, is refused with
`export_window_holdout`. A record that names no strategy, because its run
scored other pack bytes than the job layer read, meets every strategy's
locks on its market. An unreadable lock file is refused as the other
Research routes refuse it. Every refusal has fixed words with a next step.
The route keeps the session, origin and host checks, takes no query,
answers `no-store`, writes nothing, and runs its checks off the event loop.

Research adds **Export exact window** beside **Export result** and first
shows the two times in UTC, as the From (UTC) and To (UTC) fields take
them. It saves the server's file as served and says "Export complete" only
after handing it to the browser. Each export's busy state and outcome
belong to the result it exported, so a new result never shows an earlier
one's.

## Consequences

**Export result**, the receipt, its digest, the run record and the job
file keep their exact bytes. The window document without its three keys
is the canonical receipt. It adds no path, note or account data, and it
does not authenticate the strategy or the data: a rerun still needs the
same pack and data file. Nothing reads the window document back yet. A
holdout locked after a run hides that run's window from then on. Journey
J7.3 still reads **Export result**, so it stays an expected failure until
the owner points it at the new export.

## Reversal

Remove the route, `research_window`, `JobManager.window_evidence` and the
button. Saved jobs need no migration, because nothing was written.
