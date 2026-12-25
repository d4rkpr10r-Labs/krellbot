# 0615 · Price a public paper close from its own candles

## Context

Close position, and the operator's settlement of a held stop cancel, open
the run's venue with the scheduler's venue setup but with the default
candle reader and the execution transport. The scheduled tick reads every
venue through its public transport (`cli._public_tick_fetch`). Hyperliquid's
spot candles come from its info service, which the execution transport
cannot call. So a typed Close of a Hyperliquid paper holding was refused
with `candles_unavailable`, frozen or not, while its managed exit still
sold. A HollaEx close already worked through the execution transport.

## Options and decision

Use the tick's public reader for these two operator paths only when every
arm given is a paper arm on a registry v2 public market. Any other list,
and so every live arm, keeps the default reader and the execution
transport, as before. A close that finds no candles is still refused before
any stop is cancelled. No new venue, authority, credential or execution
mode is added. Pack validation is unchanged: a registry v2 pack still takes
only a single-order v1 strategy.

## Consequences and reversal

A Hyperliquid or HollaEx paper position, including one held under the
entry freeze, can be closed with the typed pair. It sells the managed
quantity at a price from the candles its own tick reads. HollaEx's close
now reads through the same public transport as its tick. Reverting the
reader restores the Hyperliquid refusal. Recorded receipts and wallets are
unaffected.
