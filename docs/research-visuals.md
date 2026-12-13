# Research charts

## Timed backtest equity

New completed local backtests with a decision trace can provide a mark
for every bar. The session-protected endpoint is
`GET /api/v1/jobs/{job_id}/equity`. Its response has the run ID, canonical
receipt SHA-256, series SHA-256, basis `backtest`, schema version `1`,
`rows` and `months`. Older jobs or a missing or inconsistent series
return HTTP 404. The compact equity curve remains in the original receipt.

Each row has four fields in order.

1. Bar timestamp in UTC milliseconds.
2. Strategy equity in quote currency at this bar's close.
3. Buy-and-hold equity on that same bar, starting from the same cash. It
   buys at the second bar's open, paying the modeled entry slippage and
   fee, then holds through the final close without an exit fee.
4. Loss from the highest observed strategy equity so far, as a positive
   percentage of the peak, or null when no positive peak exists.

Amounts and percentages are decimal strings. Months use the UTC month of
the bar timestamp. A return compares the last mark to the prior month's
last mark, or to the first observed mark in the first month. A partial
month covers only part of that calendar month. Months touching a gap in
the bar sequence have unknown returns. Entirely missing months have no
row. A zero or negative starting mark also leaves the return unknown.

The sidecar uses
`research-equity-v1/<run_id>/<job_id_sha256>/<receipt_sha256>.json` under the local
Krellbot home. Its digest detects accidental edits. Keep the original
job and receipt with it. Deleting the sidecar makes timed charts
unavailable without changing the job's result.

## Inspect the result

In Research, open a result and choose **Load timed equity**. The solid
line follows the simulated strategy. The dashed line follows buy and
hold. Both are in quote currency. The drawdown line measures loss since
the highest earlier mark, including peaks before your visible range.

Use **Start bar** and **End bar** on the price chart to zoom all three
timed series. Indices follow the original trace. Move **Inspect equity**
with the arrow keys to read exact amounts and the UTC timestamp. Large
series retain the first, lowest, highest and last mark in each plot
column. The monthly heatmap and compact receipt curve always cover the
full result, including when you zoom. Monthly color saturates at a 10.5%
move. Each tile also displays its signed percentage or missing state.

## Download completed trades

Open **Trades and risk**, choose **Show trades and risk**, then **Export
completed trades CSV**. Each row represents one completed backtest round
trip. The open position and missed entries stay outside the export.
Timestamps are UTC milliseconds. Amounts preserve their decimal digits.
Import the price, quantity and fee columns as text to keep trailing zeros.
Empty stop fields mean unavailable. A buy and stop sale on the same bar
have equal timestamps and zero bars held.

## Compare saved revisions

Open a completed backtest of a saved revision in **Research** or **Jobs**
and choose **Compare saved revisions**. The open result and up to four
more verified revisions appear side by side. **Choose revisions and
inspect run identities** lets you add or hide columns and check the
dataset, run and receipt hashes. On narrow screens, scroll inside the
table to see more columns.

Each column represents a separate simulated development run. All share
a venue, pair, timeframe, dataset hash, requested window, holdout
bounds, actual bar timestamps, engine, starting cash, fees and slippage.
Only the newest eligible result for another revision appears. New
revisions must have their own completed run before they can appear.
A prior confirmation, an overlapping locked holdout or unavailable
revision or equity evidence excludes a result. Repeated comparisons
can favor a chance result. No strategy is ranked, promoted or armed.
