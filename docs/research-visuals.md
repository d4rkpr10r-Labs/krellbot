# Research charts

Every figure on this page comes from a backtest: simulated fills on
historical bars. None of it is market performance, and none of it is a
forecast.

## Per-bar equity

A research backtest that finishes keeps, for every bar, the strategy's
equity and a buy-and-hold reference. The workstation serves them at
`GET /api/v1/jobs/{job_id}/equity`, behind the same session, origin and
host checks as the job's other reads. No screen draws them yet. The
receipt keeps its own curve of at most 64 points. The per-bar file changes
nothing in the receipt, the stored result, the run record or any hash.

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

- `partial: true` means the month's first bar opens after the month
  begins, or its last bar closes before or after the month ends, as in
  the first and last months of most runs.
- `gap: true` means two bars in a row are not exactly one bar apart:
  bars are missing, a time repeats, or bars are closer together or
  further apart than the run's timeframe. It marks the month of the later
  of the two bars, and the month of the earlier one too when that bar
  closes before its month ends. The month's return is null, because it
  would bridge bars the data does not have. The receipt's `per_year` does
  bridge them.
- A month without any bar has no entry.
- A month that starts at or below 0 has no return.

### When there is no series

The route answers 404 with fixed words that never name a file:

- `equity_unavailable`: the job kept no per-bar equity. That covers runs
  from before this change, jobs of other kinds (batches, sweeps,
  walk-forwards, portfolios), jobs that failed or have not finished, a
  run too long to keep (see below) or whose file could not be written, and
  a job whose workstation stopped after it recorded the job as finished
  but before it wrote the file.
- `equity_unreadable`: a file is there but cannot be read, is damaged, or
  names another job, run, receipt or other bars.
- `not_found`: there is no such job.

The receipt and the stored result stay readable in every case.

### Where it is kept

The file is `<home>/research-equity/<job_id>.json`, beside the job's
other research side-cars. It is written once, right after the job record
and before the running workstation shows the job as finished, and never
rewritten. It names the job, the run id and the receipt digest, and
starts with the SHA-256 of its contents. The digest detects damage; it
does not prove who wrote the file. A run of more than 1,000,000 bars, or
with an amount longer than 64 digits before or 128 after the point, keeps
no file. The file takes about 67 bytes a bar: about 6.7 MB at 100,000
hourly bars, with a response of about 10 MB. One read at the 1,000,000-bar
limit takes about 0.5 to 0.8 GB of memory while it runs, so the
workstation reads one series at a time. Other series reads wait their
turn; nothing else waits. A read abandoned by closing the page still runs
to the end.

A home backup or export includes the file, like the other research
side-cars, so a restored home keeps each series with its job. A strategy
bundle exports receipts and run records, not this file. Nothing deletes
research jobs or their side-cars yet.
