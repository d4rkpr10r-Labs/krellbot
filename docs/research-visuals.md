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
