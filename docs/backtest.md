# Backtest

Run a DSL pack against a candle series and emit a receipt. No orders are
sent. No network is touched.

In Research, changing the backtest dates or fees leaves the public candle
fetch form as you set it. When you switch saved strategy versions, check
the market again. Research clears the old choices and defaults to the
first market listed by the new version.

## Compare fixed date windows

In **Compare fixed date windows in a batch**, choosing a different market
updates the batch venue and pair together. If the venue is unsupported,
choose one from the list and check that the pair matches its dataset.
You can edit both fields and set the timeframe before adding a window.

**Add this window** copies these details, the dataset path and
the inclusive From and To bounds into the draft. You can change the setup
for the next window without changing those already added. To replace a
window, remove it and add the corrected one.

**Run batch** applies the current strategy, costs and holdout bounds to
all the windows. The table shows the recorded batch. Editing the next
draft leaves its results intact.

## Price and signals

In Research, triangles mark entry and exit signals at the bar close. A
signal can occur without a fill. If a receipt includes dated trade rows,
diamonds mark their bars at the closing price. A hollow diamond surrounds
a signal on the same bar. Both count in the chart summary. Check the fill details for
simulated execution prices.

**Start bar** and **End bar** zoom the price chart. Both endpoints count,
beginning at zero. The result details repeat this range. Select a marker
or focus it and press Enter to open the original trace row. In dense
ranges the marker slider and **Open bar** button reach even overlapping
events. **Reset zoom** restores the entire price series.

Use the arrow keys to move within the trace and Home or End to jump to
the first or last row. A fully visible target leaves the scroll position
alone. If you scroll partway past the focused first row, pressing Home
reveals it again. Press Enter to select the focused bar. For long
histories, Research keeps a window of rows around the viewport. Background
updates in the workstation leave that selection in place. Loading another
result starts a new selection, even when you reload the same job.
The left border marks the selected row. With reduced motion enabled,
row colors update immediately and pressing a row dims it without scaling.

Selecting a trace bar loads the run's recorded fills for bar detail.
Choose **Show fill markers** to plot them. Opening a marker in the chart
also enables this overlay. **Hide fill markers** restores the signal and
receipt view without changing the selected bar. Squares mark
the simulated fill price on the execution bar. Outlined squares mark stop
sales. Missing fill data stays unavailable. The chart never infers a fill
from an entry signal or uses an array index as an execution timestamp.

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

## Cache

`krellbot data import kraken-ohlcvt <zip> --pair PAIR --timeframe TF`
streams the zip and writes one CSV plus a JSON manifest under
`$KRELLBOT_HOME/cache/`. The manifest's `sha256` is the hex digest of
the CSV bytes; the backtest records that hash in the receipt.

## Gap policy

Series missing more than 1% of expected bars is refused unless
`--allow-gaps` is passed. The error names the pair and the missing
count.
