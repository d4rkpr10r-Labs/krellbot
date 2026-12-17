# Backtest

Run a DSL pack against a candle series and emit a receipt. No orders are
sent. No network is touched.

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

Selecting a trace bar loads the run's recorded fills for bar detail.
Choose **Show fill markers** to plot them. Opening a marker in the chart
also enables this overlay. **Hide fill markers** restores the signal and
receipt view without changing the selected bar. Squares mark
the simulated fill price on the execution bar. Outlined squares mark stop
sales. Missing fill data stays unavailable. The chart never infers a fill
from an entry signal or uses an array index as an execution timestamp.

### Inspect one bar

In **Jobs**, open a saved Research backtest. Select any timestamp under
**Trace**. Press Enter or tap **Inspect bar and fills**. The panel shows
the bar start in UTC and the recorded open and close. Each simulated fill
has its own side, quantity, execution price and fee, including digits that
the summary rounds. The price and fee use the saved pair's quote currency.
The panel also shows the full stop when the summary rounds it.

The decision describes what the strategy scheduled at the close. Check
the line below it for the next bar's outcome. A buy or sell is confirmed
only when that bar records a matching positive quantity. A protective
stop can sell before a scheduled exit. A tiny balance can leave a buy
with no fill. An unavailable file, unreadable amounts, contradictory
legs or ambiguous timestamps leave the outcome unknown. The fill list
for the selected bar stays separate from this next-bar check. Both
describe only the saved rows. An incomplete archive can omit fills,
so a missing row cannot prove that the simulator executed nothing.

Compare the candle open with each execution price independently. No price
is inferred from another. An unreadable value or ambiguous unit stays
unknown. Missing fills remain distinct from a bar with no fills.
The panel formats these exact values when you first open it. You can
select and copy the text. Selecting a different bar closes the panel.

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

## Export an exact intraday window

On a Research result, choose **Export result**. The JSON includes the
strategy and dataset fingerprints, fees, slippage and the exact first
and last scored bar opens. Use `from_ms` and `to_ms` as inclusive UTC
millisecond bounds with the matching data and strategy. Editing the next
run's form cannot change this result. A single bar can have equal bounds.

Expand **Export result and trace** to see the same receipt with its trace.
Use **Download canonical receipt** when comparing a historical hash.
That original engine receipt retains the date-only `from` and `to` fields.
The windowed export adds `export_schema: "krellbot.research-window.v1"`
and both exact timestamps. Its file hash differs from the engine receipt.

API clients can send `X-Krellbot-Research-Export: window-v1` when submitting
a single backtest to set its default download format. The header on
`GET /api/v1/jobs/{job_id}/result/download` can also select `window-v1`
or `canonical` for one read. Without opt-in the default remains canonical.
An unavailable exact window returns HTTP 409. When the workstation cannot
confirm both boundaries, it explicitly requests the canonical receipt even
for a job submitted with a windowed default. The inline result endpoint
and CLI continue to use the original receipt.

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
