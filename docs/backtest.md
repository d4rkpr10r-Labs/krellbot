# Backtest

Run a DSL pack against a candle series and emit a receipt. No orders are
sent. No network is touched.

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
P&L without adding a changed bar. The first change counts from zero.
Missing candles, including gaps in indicator history, block the sweep.
The bar-close scenario uses completed bars, including the last bar.
New protection starts after the fill, so an earlier low cannot stop
an entry at that same close. Candle prices cannot establish tradable size.

### Check a stop against a take-profit

After running a stop replay, choose **Inspect a bar**. The first stop
supplies the initial bar index and stop price when available. Set both
hypothetical levels for a long held from the open. Paste shorter candles
from the same market for exactly that bar, starting with the header
`ts_ms,open,high,low,close,volume`. Use opening times in milliseconds
and unquoted decimals. Include every interval, each a whole number
of minutes. The candles must reproduce the complete bar, including volume.

**Check order** shows the earliest touch. An opening gap can settle the
order immediately. If a shorter candle still spans both levels with its
open between them, order stays unknown. The local check retains no CSV,
changes no fills and treats your input as unverified. Keep the pasted
text and inspection hash to repeat the check.

### Preview a spot book

In **Paper runs**, open **Spot order books**, select Kraken or Coinbase,
and enter the exchange pair such as `XXBTZUSD` or `ETH-USD`. **Read public
book** contacts only that exchange's public service. The preview lists
up to 50 bid and ask prices with their reported quantities. Its time is
when the workstation observed the snapshot. Coinbase also supplies a
sequence number. Kraken's sequence stays unknown. A failed or unusable
response clears the preview. These sizes can change between snapshots.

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
pair. A failed or invalid read and a backwards Coinbase sequence leave a
gap with no usable depth. A missed interval can appear beside a new
snapshot. The previous period stays unknown. **Stop watching** removes
the pair from later passes and keeps its history. Watching the pair again
continues the sequence.

### Continuous spot collection

The [foreground observation worker](prediction-markets.md#run-continuous-observation)
can also capture due spot pairs. It checks existing prediction paper runs
and can simulate new purchases under their current permissions. Freeze
new entries before starting if you want observation only.

Run `python -m krellbot.application.observation_scheduler --spot-budget 2`
in the intended home. Use `--once` for a single pass. The spot budget
allows 0 to 10 attempts per exchange per pass, independent of prediction
request budgets. It defaults to zero. The same local sequence and due
times apply after a restart. The worker skips public reads in prediction
offline mode.

### Simulate against recorded depth

Under **Record watched pairs**, choose **Simulate against recorded depth**
on a pair. Select a snapshot from its latest five observations or choose
**Earlier sequence** and enter its number. Snapshot times use your local
clock and include the year for observations outside the current year.
A missed interval before a valid snapshot leaves that snapshot selectable.
Invalid books and failed reads are disabled.

Check the returned market, sequence, observed time and book digest. Enter a
quantity in base units and optionally a limit price. **Simulate fill**
walks asks for a buy and bids for a sell. If a buy requests five units
and only two are available, two fill and three remain unfilled. Review
the per-level fees, change in quote funds and the receipt hash.

The check assumes enough starting cash or inventory. It cannot establish
actual executions and never changes the paper wallet. The model charges
the paper venue's taker rate without additional candle slippage.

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

### Compare a Research fill with the archive

In **Research**, open a new backtest or reopen a saved result. Select a
trace bar with a simulated opening fill and choose **Check recorded depth**.
Compare its quantity with the volume displayed on the other side of the
book. The result reports what filled, what remained unfilled, unused
volume, fees, venue and market. Expand **Depth evidence** for the hashes.

The comparison uses the newest observation at or before the opening time,
up to 15 seconds old, on the exact Kraken or Coinbase pair. Record that
pair before running the study. A gap, an older observation, a stop with
unknown trigger time or missing evidence leaves the result unknown.
A stop later on the same bar is excluded. The displayed prices replace
the backtest's assumed slippage and retain its fee rate. No order is sent
and the backtest, balances and later decisions stay unchanged.

Choose **Stress this opening fill** to compare different depths and
arrival delays or model competing orders on that exact snapshot. Review
the original fill price, size, time and fee. They come from the backtest.
An order keeps that size and fee rate while the book supplies simulated
prices. Delays start at the bar open. A missing observation or a gap
leaves delayed outcomes unknown. Changed source evidence requires a new
depth check. You can still study an old recording after stopping its
watch. The simulation never rewrites the rest of the run.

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
The shared portfolio uses its run ID alone and a null receipt digest.
Missing or inconsistent local model evidence returns `fill_models: null`.
Legacy receipt downloads retain their exact contents.

## Cache

`krellbot data import kraken-ohlcvt <zip> --pair PAIR --timeframe TF`
streams the zip and writes one CSV plus a JSON manifest under
`$KRELLBOT_HOME/cache/`. The manifest's `sha256` is the hex digest of
the CSV bytes; the backtest records that hash in the receipt.

## Gap policy

Series missing more than 1% of expected bars is refused unless
`--allow-gaps` is passed. The error names the pair and the missing
count.

### Compare depth and delay on a recorded spot order

In **Paper → Spot order books → Record watched pairs**, open a recorded
pair, select **Simulate against recorded depth** and choose a snapshot.
Set the side, quantity and optional limit. Select **Compare depth and
delay**, enter 1 to 300,000 milliseconds and simulate. The first result is
the original fill. The four comparison rows use one level or up to 50,
immediately and at the first recorded book reaching your delay. Each row
starts with fresh depth and the same order and optional FIFO settings.

Spot fills and FIFO totals use fixed 72-digit decimal arithmetic. Replaying
the same recorded inputs and settings preserves the fill, ledger delta and
comparison hashes even if the caller has different decimal settings.

The actual delay can be longer. A 20-second delay on a 15-second cadence
can use a book 30 seconds later. A missing, damaged or skipped recording
leaves the affected comparison unknown. No order is sent and balances
stay unchanged. The study reads up to 64 observations from your selected
sequence forward.

API clients may add `"sensitivity":{"model":"recorded_latency_v1","delay_ms":20000}`
to a depth-fill request. [ADR 0714](adr/0714-depth-delay-sensitivity.md)
describes how the study digest binds the original receipt and each variant.
