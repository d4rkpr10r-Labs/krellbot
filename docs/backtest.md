# Backtest

Run a DSL pack against a candle series and emit a receipt. No orders are
sent. No network is touched.

## Price and signals

In Research, triangles mark entry and exit signals at the bar close. A
signal can occur without a fill. If a receipt includes dated trade rows,
diamonds mark their bars at the closing price. A hollow diamond surrounds
a signal on the same bar. Both count in the chart summary. Check the fill details for
simulated execution prices.

**Start bar** and **End bar** zoom the price chart to trace positions,
counted from zero, both ends included. The result details repeat the
range as Price chart bars, and **Reset zoom** shows every bar again.
Click a marker to open its own trace row, even one the list has not shown
yet, and even when rows repeat a time. The **Marker** slider steps through
every marker in view, including markers that overlap; press Enter or
**Open bar** to open its row.

Simulated fills appear only when you ask: open a marker, or select a row
and choose **Show fill markers**. Squares mark each simulated fill at its
recorded price, not at the signal close, with a point on top for a buy and
underneath for a sell. An outlined square is a stop fill, so a buy and its
stop sale on one bar both show. Fills read for the bar detail do not
change the chart. A fill is drawn only on the one row with its time: when
rows repeat a time, the run's fills cannot say which row a fill belongs
to, so it gets no square. The status beside the button counts fills not
drawn, and says a run has no simulated fills only when it has none. A row
without a time is never matched to a fill or receipt row by its position.

### Inspect one bar

In **Jobs**, open a saved Research backtest and select a time under
**Trace**. The selected bar names its decision. An entry or exit schedules
an order for the next bar's open, and the line under it lists what the run
recorded on the next bar: each fill, or that none is recorded. A stop can
sell before a scheduled exit, and a balance too small for the smallest
quantity buys nothing, so the decision alone does not show what filled.
The line says when the fills are still being read or are unavailable, and
when the next row has no time or shares one, rather than report no fill.
[ADR 1175](adr/1175-signal-fill-evidence.md) records the choice.

Then press Enter on, or tap, **Inspect bar and fills**. The panel
shows the bar's start in UTC, its open and close as the trace recorded
them, the stop the decision names when there is one, and each simulated
fill's side, quantity, price and fee, with every digit the run recorded,
including the digits the summary above rounds. Quantities are in the pair's
base currency; prices, stops and fees in its quote. A pair written without
a separator that reads more than one way, such as ETHTUSD (ETHT in USD, or
ETH in TUSD), shows its units as unknown. So does a value that is not a
number.

A fill is listed on the bar the run recorded it on, so any buy after an
entry signal appears on a later bar. The record does not link a fill to a
rule. The panel says when this run's fills are still being read, when they
are unavailable, when no fill is recorded on the bar, and when a row has no
time, or another row has the same time, so fills cannot be matched to it.
Each newly
selected bar starts with the panel closed. The panel makes no request of
its own, and nothing in it is drawn until you open it.
[ADR 1129](adr/1129-inspect-spot-bars.md) records the choices.

### Batch over fixed dates

Choosing another market in Research fills the batch's venue and pair from
it at once; an unsupported venue stays blank for you to pick. You can then
edit both, and windows already added keep their own values.
[ADR 1178](adr/1178-research-render-work.md) records this and how Research
avoids redrawing what has not changed.

## CLI

```
krellbot backtest <pack.json> --venue kraken|coinbase [--data csv] [--json] \
  [--slippage-mult N] [--fee-bps N] [--slippage-bps N] \
  [--from YYYY-MM-DD] [--to YYYY-MM-DD] [--allow-gaps]
```

`--data` is a CSV with the cache format: header `ts_ms,open,high,low,close,volume`,
then one row per bar. The `from` / `to` flags trim the series by date in UTC.

Defaults when not overridden: Kraken `fee_bps=40`, Coinbase `fee_bps=120`,
`slippage_bps=5`, `slippage_mult=1.0`.

## Receipt

`--json` prints a single JSON object on stdout. Keys exactly:
`engine_version, pack_sha256, data_manifest_sha256, venue, pair, tf, from,
to, fee_bps, slippage_bps, slippage_mult, metrics, equity_curve`. The
`metrics` block carries `total_return_pct, cagr_pct, max_drawdown_pct,
return_to_dd, per_year, trade_count, exposure_pct, buy_and_hold`. The
`equity_curve` is at most 64 numbers; its last point equals
`metrics.total_return_pct` within 0.01.

## Fill rules

* Signal on the close of bar `t` fills at the open of bar `t+1`.
* Stop, while long, fills on the bar that triggers it (its low at or below
  the stop), at `min(stop, open)` of that bar less sell slippage
  (`backtest/engine.py`). It fills before any signal fill of that bar, which
  is skipped.
* A fresh long is protected on its entry bar: if that bar's low reaches the
  stop, the position is stopped on the same bar it was bought.
* A buy whose quantity rounds down to zero (the budget bought less than
  0.00000001) buys nothing and records no fill: a
  [missed entry](metrics.md#open-position-and-missed-entries).
* A flat-price, zero-cost round trip changes equity by exactly 0.
* `cash` stays `>= 0` on every bar; `equity == cash + qty * close`.

### Replay a stop rule

Select an active Kraken or Coinbase run in Paper runs. Open **Replay a
stop rule**, choose a model and select **Run stop replay**. The simulator
needs a local dataset covering the run. Changed pack bytes or a locked
holdout block the replay.

* **Static v1** keeps the stop from the entry signal.
* **Ratcheted v1** raises it when another entry signal sets a higher level
  while the position is open. The new level protects the next bar.

The 24-bar synthetic ETH example stops at index 11 with the static rule
and index 10 with the ratchet, counting from zero. Both variants use
next-open signal fills and the paper venue's modeled fees and slippage.
Reported simulated P&L marks any open quantity at the final close.
Executable size stays unknown. No paper state changes. Compare the pack,
candle and scenario hashes before comparing results across runs.

### Compare timing and costs

Under **Replay a stop rule**, select **Compare timing and costs**. The
first row is next open with the usual paper costs. The other rows vary
fill timing and compare zero, normal and double fees and slippage.
Values are simulated. Each P&L change subtracts the first row’s result.

A changed bar has different fills, stop execution, order funding or
end-of-bar position direction. Price and quantity changes alone affect
P&L without adding a changed bar. The first change shows that bar's
number and time. Missing candles, including gaps in indicator history,
block the sweep. The bar-close scenario fills each signal at its own
close, through the last bar of the paper window. New protection starts
after the fill, so an earlier low cannot stop an entry at that same
close. When the data has a bar after the window, next open fills the
window's last signal there. Every row checks stops on that bar, and may
raise a ratcheted stop there, but no row trades on its signal. Candle
prices cannot establish tradable size.

### Check a stop against a take-profit

After running a stop replay, choose **Inspect a bar**. The first stop
supplies the initial bar index and stop price when available. Set both
hypothetical levels for a long held from the open. Paste 2 to 1,440
shorter candles from the same market for exactly that bar, starting
with the header `ts_ms,open,high,low,close,volume`. Use opening times
in milliseconds and unquoted decimals. Each price and volume can have
up to 12 digits before the decimal point and 18 after. Include every
interval. The intervals must be equal, each a whole number of minutes.
The candles must reproduce the complete bar, including volume.

**Check order** shows the earliest touch. A price equal to a level
counts as a touch, as a low equal to the stop does in paper and
backtests. An opening gap can settle the order immediately. If a
shorter candle still spans both levels with its open between them,
order stays unknown. The local check retains no CSV,
changes no fills and treats your input as unverified. Keep the pasted
text and inspection hash to repeat the check.

### Preview a spot book

In **Paper runs**, open **Spot order books**, select Kraken or Coinbase,
and enter the exchange pair such as `XXBTZUSD` or `ETH-USD`. **Read public
book** contacts only that exchange's public host, `api.kraken.com` or
`api.exchange.coinbase.com`, and follows no redirect. The preview lists
up to 50 bid and ask prices with their reported quantities. Its time is
when the workstation observed the snapshot. Coinbase also supplies a
sequence number. Kraken's sequence stays unknown. Kraken may name the
pair by its own key, such as `XXBTZUSD` for `XBTUSD`. If a short Kraken
name such as `USDTUSD` fails the checks, enter Kraken's own pair name,
here `USDTZUSD`. If the exchange sends no book, or a book that fails
the checks, the preview says which and shows no depth. These sizes can
change between snapshots.

The `truncated` flag describes only levels discarded by the workstation.
Kraken receives a request for at most 50 levels per side. If it returns
exactly 50, `truncated: false` means all returned levels fit. Liquidity
beyond the snapshot remains unknown. Never infer a complete book from
that flag when replaying an order.

### Record spot books

In **Spot order books**, select the pair and open **Record watched pairs**.
Choose **Watch pair** to save it locally. **Record due books** takes one
pass, reading up to two due pairs per venue, oldest due first. A pair
becomes due 15 seconds after each attempt. Failed reads count too.

**Refresh recordings** reads the latest five local sequence numbers per
pair. A failed or invalid read, a reply that is late or out of order, and
a backwards Coinbase sequence leave a gap with no usable depth. When
Coinbase restarts its numbering, one gap marks the first lower number and
recording continues from it. A missed interval can appear beside a new
snapshot. The previous period stays unknown. **Stop watching** removes the
pair from later passes and keeps its history. Watching the pair again
continues the sequence.

If the workstation's clock ran ahead and is then corrected, watched pairs
are read again at once. Their listed times go back once at that point. If
this version can't read the watch list, nothing is recorded or changed
until **Start a new watch list** sets the old file aside beside the new
one. If the watch list can't be opened at all, as with a folder in its
place, the page offers no new list. It says to refresh, and if that keeps
failing, to make the file readable or move it out of the markets folder.
A failed refresh keeps the last recordings on the page.

Reads are public and keyless. Offline mode refuses every pass. One read
ends after 10 seconds. A pass reads Kraken and Coinbase at the same time,
so a slow exchange delays only its own pairs. Coinbase sends its whole
book, and only the best 50 levels per side are kept. Kraken sends 50
levels, so its deeper liquidity is unknown. Each snapshot takes about 5 KB
in the local archive, and nothing is pruned. Paper runs, stops and orders
never read these books.

### Continuous spot collection

The [foreground observation worker](prediction-markets.md#run-continuous-observation)
can also record due spot pairs. Add `--spot-budget 1` to its command. Use
`--once` for a single pass. The budget is the most due books one pass reads
per exchange, from 0 to 10. It defaults to 0, which reads none.

Each exchange reads on its own thread, one pass a second, apart from the
prediction checks and captures. A slow exchange delays only its own pairs.
One read holds that thread for at most 10 seconds. With `--once`, spot
reads come after the prediction work, and Ctrl-C starts no further read.
Spot reads never use the prediction request limits and never pause them.
Offline mode reads nothing.

Reads on one exchange start at least a second apart, whatever the budget,
so a pass with a budget of 10 can take 10 seconds. After a failed read,
that exchange pauses for 1 second, then 2, 4 and so on up to 64. If the
exchange asks for a longer wait in seconds, the worker waits that long, up
to 64 seconds. A successful read ends the pause. Pauses last only while
the worker runs. Each output line lists every spot pass since the line
before.

Exchanges limit public requests from one address. Paper ticks, the preview
and **Record due books** share that limit. The worker sends each exchange
at most one book request a second, enough for 15 watched pairs. The worker
also checks existing prediction paper runs. Freeze new entries first if you
only want to observe.

### Simulate against recorded depth

Under **Record watched pairs**, choose **Simulate against recorded depth**
on a pair. Select a snapshot from its latest five observations, or choose
**Show earlier snapshots** to list its latest 64, oldest first, each at
the time it was recorded: a clock that stepped back shows as an earlier
time on a later one. The times use your local clock, including the year for
observations outside the current year. A missed interval still leaves the
next valid snapshot selectable, while a failed read or invalid book cannot
be chosen.
Enter a quantity in base units and optionally a limit price. **Simulate fill**
walks asks for a buy and bids for a sell. If a buy requests five units
and only two are available, two fill and three remain unfilled. The
result says what left size unfilled. If the last recorded level is at or
beyond the limit price, the limit did, because any deeper level is beyond
it too. Otherwise the recorded levels ran out, and liquidity past them is
unknown.

This is an estimate from one recorded book. It assumes enough cash or
inventory and cannot show what would have filled. Each level is charged
the paper venue's taker rate, exactly and with no rounding, and with no
candle slippage. Paper fills round fees down to the pair's price decimals.
A snapshot with a gap and no book is refused, and so is any snapshot older
than the pair's latest 64 observations. Only the chosen snapshot is read
for the estimate, so an unreadable one elsewhere does not block it. A
comparison, below, also reads the books after it. The estimate never
changes a paper wallet, run or order.

For a bid and an offer that rest through later books, see [Replay two-sided
quotes](maker-replay.md). That replay needs consecutive recorded books.
To keep the same quotes from one recorded book to the next, open a
[maker account](forward-paper.md#maker-accounts) in Run. It reads one book
each time you step it and never steps itself.

### Check a Research fill against recorded depth

In **Jobs**, open a saved Research backtest and select a bar with a
simulated fill under **Trace**. Under the bar's fills, choose **Check
recorded depth**. The check walks the first fill the run recorded on that
bar against the newest book this workstation recorded for exactly the
run's venue and pair at or before the bar opened, at most 15 seconds
earlier. A book recorded after the open is never used, so record the pair
before the bars you want to check.

The result names the market and the book used. It says how much of the
order would have filled, how much would not and why, its value at the
book's prices, the fee at the run's own rate with no rounding, and the
volume left on the side the order took. Only recorded levels count, and a
book the recorder cut to its best 50 levels says so.

The outcome is unknown, with the reason, when the bar's first fill is a
stop, whose time inside the bar is unknown. It is also unknown when no
book was recorded by the open or the newest is more than 15 seconds old,
when the recording has a gap or a failed read at the open, and when the
recordings around that book are out of time order, as after a clock
change. Only the 64 recordings on each side of that book are checked, so
a clock step further away, or a clock that was wrong all along, is not
seen. A stop later on the same bar is not checked.

A bar is refused when the run's record, receipt or fills record does not
check out, or when another trace row has its time. Every bar of a
confirmation run, and every bar inside the run's declared holdout, is
refused too. The check reads only what a backtest already saves, so
older results can be checked too, apart from runs from before M31.7, which
keep no costs record. It is one isolated order against one recorded book,
with no wallet, and is not evidence of a real fill. Nothing is sent or
saved, and the backtest, its balances and its later bars stay as they are.
[ADR 0715](adr/0715-recorded-research-depth.md) records the choices.

### Vary depth, delay and queue for a checked fill

When a Research check compares the fill, choose **Vary depth, delay and
queue for this fill** under it. The same depth study opens there, with the
fill's side and exact quantity, the book the check used and the run's fee
rate, none of them typed. A delay counts from the bar's open. Before each
estimate the workstation checks the bar again from the run's records. It
refuses when the fill or the book changed, or when the check would now
refuse the bar, and never uses another book instead, however old the
checked one is. The study keeps what it opened with, and anything typed,
while the panel checks again: close it and open it again to carry a newer
check. A reload closes it. A quantity with more digits than the study
takes is not carried, so nothing is rounded.
[ADR 0717](adr/0717-opening-fill-depth-variants.md) records the choices.

### Share depth in arrival order

In **Simulate against recorded depth**, turn on **Share depth in arrival
order**. Set the quantity of a hypothetical same-side market order ahead
of yours and choose one to sixteen identical orders. A zero ahead quantity
lets your first order use the whole visible book. Each later order sees
only the leftover size.

The totals include your orders alone. **Consumed ahead** shows the
competing fill. With two units displayed, two requests for 1.5 can fill
1.5 and 0.5. Actual queue position stays unknown. This option starts off
and every simulation starts from the selected snapshot.

Each level lists the order it went to. Fees count only your fills.
Together your orders take exactly what one order for their combined size
would take after the competing order. When earlier orders took every
recorded level, the reason for unfilled size still comes from the
snapshot's last level. If that level is at or beyond your limit, the
limit stopped the rest.

### Compare depth and delay on a recorded spot order

In **Simulate against recorded depth**, turn on **Compare depth and
delay** and enter a delay of 1 to 300,000 milliseconds. Below the usual
estimate, a table walks the same order with the best level only and with
up to 50 levels, on the chosen snapshot and on the first book recorded at
or after the delay. Each row starts from a fresh copy of its book, with
the same side, quantity, limit, fee rate and depth sharing. Up to 50
levels on the chosen snapshot is the estimate above the table.

The recorded delay can be longer than the one asked. A 20-second delay on
a 15-second cadence uses the book recorded 30 seconds later, and the table
names that book and when it was recorded. Every book up to it must follow
the one before within two recording intervals. A gap, a pause, an unusable
book, no book that late or a failed read leaves both delayed rows unknown,
never zero filled, and keeps the estimate. Nothing recorded after the book
used can change a row. For an order typed here, every book used is among
the pair's latest 64 observations. For a Research fill, the rows start
from the book its check used and the delay from the bar's open. The rows
are simulated on recorded books. They are not performance, and not a claim
about real latency. No order is sent and
balances stay unchanged.

API clients may add `"sensitivity":{"model":"recorded_latency_v1","delay_ms":20000}`
to a depth-fill request. The answer keeps the same receipt and digest and
adds the study beside them. [ADR 0714](adr/0714-depth-delay-sensitivity.md)
describes how the study digest binds the receipt and each variant.

### Workstation model receipts

New research results show **Next open v1**, the timeframe, pricing rule
and **Executable size unknown**. Candle volume does not establish offered
quantity. Batch, sweep, walk-forward and shared portfolio views group the
distinct declarations from scored runs. A missing declaration appears as
unknown. The depth-constrained model requires a recorded order book. A
bar-only run never uses it.

For an authenticated read, send `X-Krellbot-Fill-Models: 1` to
`GET /api/v1/jobs/{job_id}/` followed by `result`, `batch`, `sweep`,
`walk-forward` or `portfolio`. The response adds `fill_models` in scoring
order, each with `run_id`, `receipt_canonical_sha256` and `model`.
The shared portfolio uses its run ID alone and a null receipt digest. A
study of separately funded pools lists one such row per pool, in order, at
that pool's run ID and interval; the screen shows each with its pool.
Missing or inconsistent local model evidence returns `fill_models: null`.
Legacy receipt downloads retain their exact contents.

### Export an exact window

A receipt's `from` and `to` are UTC dates, so a run over part of a day
cannot be repeated from its receipt alone. In **Research**, **Export exact
window** saves the loaded result's receipt with three keys added:
`export_schema` (`krellbot.research-window.v1`), and `from_ms` and `to_ms`,
the opening times of the first and last bars the run scored, in UTC
milliseconds. The screen shows both times in UTC first. Without the three
keys, the file is the canonical receipt, with the digest its run recorded.
The authenticated route is `GET /api/v1/jobs/{job_id}/result/window/download`.

To score the same bars again with the same pack and data, enter the first
time in **From (UTC)** and the last in **To (UTC)**, or the file's `from_ms`
and `to_ms` in the **From** and **To** millisecond fields. The end is the
last bar's opening time, not its close: a window keeps both of its ends.
Windows before 1970 export like any other.

The times come only from the job's saved records, and only when they agree;
otherwise the route refuses with `export_window_unavailable`. A result saved
before the v0.9.9 release (3 December 2026) kept no run record to confirm its window
(`export_window_unrecorded`): run the backtest again to export it. A run that
scored bars of a holdout, such as a confirmation run, is refused with
`export_window_holdout`. **Export result** still saves the exact stored
receipt. [ADR 0718](adr/0718-exact-research-window.md) lists the checks.

### Entry locks under different costs

Gross and stressed runs recalculate the pack's entry protections from their
own fills and fees. A changed cost can move a lock even when every signal
stays the same. The bar trace explains the nominal run. The cost comparison
reports each alternate return separately.

## Cache

`krellbot data import kraken-ohlcvt <zip> --pair PAIR --timeframe TF`
streams the zip and writes one CSV plus a JSON manifest under
`$KRELLBOT_HOME/cache/`. The manifest's `sha256` is the hex digest of
the CSV bytes; the backtest records that hash in the receipt.

## Gap policy

Series missing more than 1% of expected bars is refused unless
`--allow-gaps` is passed. The error names the pair and the missing
count.
