# Research charts

Every figure on this page comes from a backtest: simulated fills on
historical bars. None of it is market performance, and none of it is a
forecast.

## Per-bar equity

A research backtest that finishes keeps, for every bar, the strategy's
equity and a buy-and-hold reference. The workstation serves them at
`GET /api/v1/jobs/{job_id}/equity`, behind the same session, origin and
host checks as the job's other reads, and Research draws them when you
ask (see [In Research](#in-research)). The receipt keeps its own curve of at most 64 points. The per-bar file changes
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

## In Research

Open a finished backtest and choose **Show per-bar equity**, under the
price chart. Nothing is read until you do, so results open as fast as
before, and a run without the file opens normally. While the read runs
the button says so and stays where it is; a long run can take several
seconds, longer when another per-bar read is ahead of it. If you open
another result first, the read is dropped and its answer is never drawn.
An answer for another job, or whose bar times differ from the result's
trace, is refused rather than drawn.

The first chart puts the strategy's equity (solid) and buy and hold
(dashed) on one scale, in the run's quote currency. The second is the
drawdown, 0 at the top, measured from the highest equity since the first
bar, so a zoomed window still counts a high from before it. **Start bar**
and **End bar** on the price chart zoom both charts to the same bars.
**Inspect bar** moves a cursor through those bars from the keyboard and
reads the bar's UTC time, equity, buy and hold and drawdown exactly as
served, every digit. Gridlines sit at round values, and each axis label is
exactly its gridline's value, written in scientific form (such as 1.5e63)
when it would be longer than 14 characters. A flat window is padded by a
millionth of its size, at least 1. A mark too large for a float is left
out of the line, though the inspector still reads it. The lines use floats
for pixels only. The charts are drawn at the width they are shown, so
their axis text is 12 px at any width, from a 320 px phone to a wide
screen; where the first and last bar's times would meet, each goes on two
lines (date over time), and in a very narrow chart the last one sits lower
still. When a window holds
more than four bars for each pixel of plot width, each line keeps the
first, lowest, highest and last bar of every pixel column, so no peak or
trough is lost.

**Monthly returns** shows each UTC month of the whole run as a tile, and
zooming does not change it. Each tile prints the sign and the return
rounded to two places, flags a part month and missing or uneven bars, and
shows **No return** when the series has none or **No bars** for a month
inside the run without a bar. A month without a return says why: missing
or uneven bars, or equity that started the month at or below 0. No return
is never shown as zero. The tint only repeats the printed sign and
deepens up to a 10% move. **Monthly returns as a table, every digit** lists the same months
with the full served return. When the digits do not fit, the table scrolls
sideways, by touch or by the arrow keys once it has focus, and fades on
the side with more past it.

When there is no series, the section says which case it is:

- `equity_unavailable`: the run kept none (it finished before Krellbot kept
  it, was longer than 1,000,000 bars, or its file could not be saved). Run
  the backtest again to draw the charts.
- `equity_unreadable`: the file is damaged or belongs to another run. Run
  the backtest again.
- `not_found`: the job is gone. Open another result from Jobs.

Any other failure, including a read still unanswered after 60 seconds,
says what failed and offers the button again. The rest of the result is
unaffected in every case.

At 100,000 hourly bars (synthetic marks, the response about 9.8 MB), the
workstation read the file in 0.29 to 0.35 s and wrote the response in
about 0.05 s. In a jsdom test run (not a real browser), parsing took 31
to 49 ms, checking it 20 to 39 ms, and preparing and first drawing 92 to
266 ms. The strategy line drew 2,195 points in a 640 px chart and 4,759
in a 1,346 px one. Up to about 32 MB stayed in use while the charts were
open (that reading varied a lot between runs). Those runs shared four
processors with other work, so treat them as rough.

## Download round trips

Open **Trades and risk**, choose **Show trades and risk**, then **Export
round trips (CSV)**. The browser saves
`krellbot-backtest-round-trips-<job id>-<UTC yyyymmddHHMMSS>.csv`, named
by its job as the trace export is, with one row per
completed backtest round trip, exactly as the trade table's read served
it. The open position, missed entries and every other field stay out.

Columns, in order: `entry_ts_ms`, `exit_ts_ms`, `bars_held`, `qty`,
`entry_price`, `exit_price`, `entry_fee`, `exit_fee`, `fees`,
`exit_kind`, `planned_stop`, `stop_fill`, `net_pnl`, `return_pct`,
`mae_price`, `mae_pct`, `mfe_price`, `mfe_pct`, `basis`.

- Times are UTC milliseconds. `basis` is `backtest` on every row.
- Amounts and percentages are the served decimal text, digit for digit,
  trailing zeros kept. A loss keeps its minus sign and stays a number.
- An empty `planned_stop` or `stop_fill` means the trade had none. A stop
  that fills on its entry bar has equal entry and exit times and
  `bars_held` 0.
- The file follows the paper fills export's format
  ([export schemas](export-schema.md#file-format)): RFC 4180, CRLF after
  every record, and the same formula guard on text cells, so a text cell
  that starts with `=`, `+`, `-`, `@`, a tab or a CR reads as text. A
  number cell is never guarded, because plain decimal text, minus sign
  included, cannot run as a formula.
- To keep trailing zeros, import the amount columns as text.
