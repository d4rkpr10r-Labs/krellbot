# Research charts

Every figure on this page comes from a backtest: simulated fills on
historical bars. None of it is market performance, and none of it is a
forecast.

## Per-bar equity

A research backtest that finishes keeps, for every bar, the strategy's
equity and a buy-and-hold reference. Research reads them from
`GET /api/v1/jobs/{job_id}/equity`, behind the same session, origin and
host checks as the job's other reads. The receipt keeps its own curve of
at most 64 points. The per-bar file changes nothing in the receipt, the
stored result, the run record or any hash.

The response names the job, its run id, the receipt's
`receipt_canonical_sha256`, the `series_sha256` that seals the stored
file, the basis `backtest` and schema version `1`. `rows` has one row per
bar, in the order of the result's decision trace, so row `i` is trace
position `i`. Each row has four fields:

1. The bar's open time in UTC milliseconds, as in the trace.
2. The strategy's equity at the bar's close: cash plus the position at
   that close, after the fees and slippage paid so far. An open position
   pays no exit fee, as in the receipt.
3. The buy-and-hold reference on that bar, as the receipt computes it:
   from the same starting cash it buys at the second bar's open, with the
   run's entry slippage and fee, and holds to the last close without an
   exit fee.
4. The drawdown: (running peak − equity) / peak × 100, with the peak
   running from the first bar, or null while the peak is at or below 0.
   Its largest value is the receipt's `max_drawdown_pct`.

Both lines start at the starting cash, because nothing fills before the
second bar's open. Amounts are exact decimal strings. Percentages are
decimal strings worked out to 28 significant digits, as the receipt's own
arithmetic is. Read both as decimals, not floats.

### Monthly returns

`months` lists, in order, each UTC month that has a bar. A bar belongs to
the month of its open time, as the receipt's `per_year` assigns years. A
month's `return_pct` is (its last bar's equity ÷ the equity of the bar
before its first bar − 1) × 100. The first month starts from the first
bar's equity instead. When every month of a year has a return, they
compound, up to rounding, to that year's `per_year`.

- `partial: true` means the month's bars start after it begins or end
  before it ends, as in the first and last months of most runs.
- `gap: true` means missing bars or a repeated time fall inside the month
  or right before its first bar. Its return is null, because it would
  bridge bars the data does not have. The receipt's `per_year` does bridge
  them.
- A month without any bar has no entry.
- A month that starts at or below 0 has no return.

### When there is no series

The route answers 404 with fixed words that never name a file:

- `equity_unavailable`: the job kept no per-bar equity. That covers runs
  from before this change, jobs of other kinds (batches, sweeps,
  walk-forwards, portfolios), jobs that failed or have not finished, and a
  run too long to keep (see below) or whose file could not be written.
- `equity_unreadable`: a file is there but cannot be read, is damaged, or
  names another job, run, receipt or other bars.
- `not_found`: there is no such job.

The receipt and the stored result stay readable in every case.

### Where it is kept

The file is `<home>/research-equity/<job_id>.json`, beside the job's
other research side-cars. It is written once, before the job reads as
finished, and never rewritten. It names the job, the run id and the
receipt digest, and starts with the SHA-256 of its contents. The digest
detects damage; it does not prove who wrote the file. A run of more than
1,000,000 bars, or with an amount longer than 64 digits before or 128
after the point, keeps no file. At 100,000 hourly bars the file is about
6.7 MB and a response about 10 MB.

A home backup or export includes the file, like the other research
side-cars, so a restored home keeps each series with its job. A strategy
bundle exports receipts and run records, not this file. Nothing deletes
research jobs or their side-cars yet.
