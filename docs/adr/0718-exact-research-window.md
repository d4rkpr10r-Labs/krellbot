# 0718. Export the exact scored window beside the canonical receipt

## Context

A Research backtest's receipt states its window as two UTC dates, `from`
and `to`. A run over part of a day therefore exports a file that cannot
say which bars it scored, and a rerun from that file can cover more bars.
The receipt's bytes are evidence: the run record stores their SHA-256,
**Export result** saves exactly those bytes, and the raw disclosure always
shows the loaded result as stored.

## Options

Adding times to the receipt, or to what **Export result** saves, changes
pinned digests and breaks that promise. A preference stored with each job
would make one button save different documents for different jobs, and
the disclosure would no longer show the stored result. Copying the form's
times can describe another run, or a range wider than the data held.

## Decision

A separate authenticated GET route,
`/api/v1/jobs/{job_id}/result/window/download`, answers the stored receipt
with three keys added: `export_schema` (`krellbot.research-window.v1`),
`from_ms` and `to_ms`, the opens of the first and last bars the run scored,
in UTC milliseconds. The times come only from the saved job's own records,
never from the request, a clock or the form, and only when those records
agree. The run ID recomputes from the run's inputs. The receipt has the
record's digest and states the record's engine, market, costs and
fingerprints. The coverage record names the same market and data, and the
trace's first bar, last bar and bar count. The receipt's dates are those
bars' dates, and the bars lie inside the range the run asked for.
Otherwise the route refuses with `export_window_unavailable`.

A confirmation run, a run whose declared holdout shares a bar with the
scored ones, or one whose bars a current holdout lock of the same strategy
and market covers, on any timeframe, is refused with
`export_window_holdout`. An unreadable lock file is refused as the other
Research routes refuse it. The route keeps the session, origin and host
checks, takes no query, answers `no-store`, writes nothing, and runs its
checks off the event loop.

Research adds **Export exact window** beside **Export result** and names
the two bars first. It saves the server's file only when its contents
match the result on screen, and says "Export complete" only after handing
the file to the browser.

## Consequences

**Export result**, the receipt, its digest, the run record and the job
file keep their exact bytes. The window document without its three keys
is the canonical receipt, whose digest is the run record's. It adds no
path, note or account data, and it does not authenticate the strategy or
the data: a rerun still needs the same pack and data file. Nothing reads
the window document back yet. A holdout locked after a run hides that
run's window from then on. Journey J7.3 still reads **Export result**, so
it stays an expected failure until the owner points it at the new export.

## Reversal

Remove the route, `research_window`, `JobManager.window_evidence` and the
button. Saved jobs need no migration, because nothing was written.
