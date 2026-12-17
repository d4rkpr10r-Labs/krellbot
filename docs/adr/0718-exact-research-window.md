# 0718. Export the exact scored window without changing the canonical receipt

## Context and options

The canonical CLI receipt's UTC dates collapse an intraday window into a
single day. A second run using those dates may include the wrong bars.
Changing that receipt would also change pinned research evidence and
benchmark hashes. Copying the current form fields could describe another
run or a request with a wider range than the available candles.

## Decision

New workstation backtests request the `window-v1` download profile.
Store that preference outside the result, run identity and scoring request.
Keep the canonical receipt and inline result API unchanged. The workstation
JSON disclosure projects the first and last scored bar-open timestamps
onto its displayed receipt. Its **Export result** download uses the same
projection and bytes as the authenticated download endpoint.

The server checks the original receipt digest, observed coverage, market,
bar count, trace endpoints and UTC dates. Inconsistent evidence refuses
the versioned download. The browser compares all returned fields with
the loaded result before offering the file. It never copies the edited
form or adds file paths, notes, account data or source CSV.

## Consequences and reversal

The versioned document adds only `export_schema`, `from_ms` and `to_ms`.
Keep the original matching strategy and data for a rerun. These fields
describe the scored bars, including the first and last, in UTC
milliseconds. They do not authenticate the files or grant rights to
redistribute them.

Pre-existing clients and jobs keep the original default. A canonical
download remains available for the original bytes and hashes. To reverse
the change, stop requesting the new profile and use canonical downloads.
The engine and historical job records need no migration.
