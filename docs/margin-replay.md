# Replay a short or perpetual position

For a continuing position, choose [Forward paper account](forward-paper.md#margin-accounts) on the
validated revision. Each step requires a trade candle, an independent mark and the applicable public
rate. Liquidation closes the account.

## Replay a recording

Use `krellbot margin pack.json recording.json` to run a local paper experiment.
It never arms an order or changes an existing account. For a runnable example,
write the objects returned by `pack()` and `tape()` in
[the synthetic fixtures](../tests/test_margin_replay.py) to those two JSON files.

## In the workstation

In **Strategies → Technical JSON**, save and validate the exact strategy.
Choose a recording up to 1 MiB or paste its JSON and select **Replay
margin**. Read the direction and leverage before inspecting free cash,
isolated collateral, maintenance and the last liquidation threshold.
Funding credits and debits show the signed event rate and opening mark.
A liquidation ends the experiment and displays any uncovered deficit.
Download the result for all decisions and separate SHA-256 digests.
Editing the strategy or recording clears the result. Larger recordings
can run through the CLI.

## Strategy

Use a single market in a 1.1 strategy, an account percentage cap and a
percentage stop. Omit `mode` and set `execution` to the following object.

```json
{
  "entries": [{"order_type":"market","time_in_force":"ioc","weight_bps":10000}],
  "margin": {"product":"linear_perpetual","side":"short","leverage":4,"collateral":"isolated"}
}
```

Choose `long` or `short` for a linear perpetual. Only `short` is available
for `spot_margin_short`. Leverage is an integer from 1 through 100 within
the recorded venue limit. Use one constant maintenance tier for a run.

## Recording

Supply `venue`, `pair`, `timeframe`, starting quote `cash`, integer `fee_bps`,
and equal-length `frames` (trade candles) and `marks` (mark candles).
Each row has integer `ts_ms` and decimal strings for open, high, low,
close and volume. Timestamps must be identical and consecutive.
The optional `frozen_ms` list blocks entries at those timestamps while
keeping protection active. Only this list governs the isolated experiment.

- `instrument` repeats the venue, pair and product. Include `quote`,
  `lot` (a decimal string), `max_leverage`, `maintenance_bps`,
  `liquidation_fee_bps`, `rate_period_bars`, `first_rate_ms` and
  `"source":"public_recording"`. Check your source first. Krellbot
  validates the fields and underlying, and cannot verify their origin or
  whether an exchange offers that derivative.
- `rates` has one ordered row per scheduled event, starting in the first
  period. Each row supplies `ts_ms` and a fractional decimal string `rate`.
  Positive funding makes longs pay shorts. Negative funding reverses
  direction. Borrow rates must be nonnegative. Missing data blocks the run.

## Read the result

A prior closed entry signal opens at the next trade open. The cash cap
includes initial collateral and fee. Proceeds from shorting stay locked.
Existing positions pay or receive carry on marked notional at the
scheduled open. A maintenance breach triggers liquidation. An opening
gap through a stop uses the opening mark. Otherwise the stop fills at its
trigger unless the bar's adverse extreme also breaches maintenance, in
which case liquidation at that extreme wins. An exit signal closes a
surviving position at trade open before intrabar tests.

Inspect `funding`, `fills` and `decisions` for cash changes, signed position,
required maintenance and the next positive liquidation mark if any. Equity
includes isolated collateral and marked profit or loss. Any excess deficit
appears as `uncovered` and cannot draw on free cash. After liquidation the
run stays flat. Prices and liquidity are modeled. Executable size is unknown.

Replay calculates liquidation thresholds with 60 significant decimal digits
and half-even rounding. Even when a threshold has a repeating decimal, the
caller's rounding and precision settings cannot change the decision digest.
