# 0808. Draw per-bar equity on request and export exact round trips

## Status

Proposed for V-08.

## Context

The receipt's equity curve has at most 64 points, so it cannot show where
a run lost money. ADR 0814 keeps each bar's backtest equity, buy and hold
and drawdown beside the receipt, with UTC months, and serves them at
`GET /api/v1/jobs/{job_id}/equity`. A response can reach about 94 MB at
the 1,000,000-bar cap, reads take turns, and runs from before that change
have no series. Research already reads the completed round trips on
request (`/analytics`), zooms the price chart by bar index, and writes CSV
files through the paper exports' RFC 4180 and formula-guard helpers.

## Decision

Read the per-bar series only when the user asks, with its own client call:
it tells `equity_unavailable`, `equity_unreadable` and `not_found` apart
(the shared reader maps every 404 to one answer), allows 60 seconds rather
than 10 for a long read that may wait its turn, and is aborted when the
result changes. Draw an answer only if it names this job and its bar times
equal the trace's, row for row; repeated times are allowed, as the route
serves them.

Draw strategy and buy and hold on one scale and the drawdown on its own,
both following the price chart's Start bar and End bar, with the drawdown
measured from the full-history high. Draw them at the width they are
shown, so axis text keeps its 12 px on any screen, and above four bars per
pixel of plot width keep each pixel column's first, lowest, highest and
last bar. Gridlines sit at round values, worked out on whole numbers, so
every axis label is exactly its gridline's value at any size a backtest can
serve. Floats place pixels; every figure the user reads as
a value (inspector, month table, CSV) is the served decimal text. Month tiles show the sign and a two-place value as
text, so colour is never the only cue; months with no bars inside the run
are shown, and no return is never zero.

Export the round trips' 18 served fields plus `basis`, number cells
verbatim (a minus sign kept), text cells through the paper exports'
formula guard, in a file named by its job id and the UTC time.

## Consequences

Opening a result costs nothing extra; a 100,000-bar series took well under
a second to read and about 0.1 to 0.2 s to prepare and draw in a jsdom
test run, with at most about four points a line per plot pixel. Older runs say how to get the
charts (run the backtest again) and open as before. The month tiles round
to two places on the digits; the table beside them has every digit. A
spreadsheet that splits on another separator can still start an unguarded
cell inside a text field, as with the paper exports.

Removing the section and the export leaves the route, the stored series
and every other result view as they are.
