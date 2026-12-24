# ADR 1009 — Versioned public rules for two spot paper markets

## Context

The 24-venue pack registry has a fixed admission contract. Its decimal-place
limits cannot express the [hosted HollaEx](https://docs.hollaex.com/api/public)
price and size increments or [Hyperliquid's price-dependent precision](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/tick-and-lot-size).
Both venues already supply public research candles. A chart alone cannot
qualify a simulated trade.

## Options and decision

Keep existing credentials, distribution and registry defaults unchanged. A
separate v2 contract reads the same bounded public transports. It accepts
exactly Hyperliquid UBTC-USDC spot and HollaEx Pro BTC-USDT. A generic fixed
precision or copied illustrative fee would allow impossible fills.

- Resolve the unique UBTC spot asset, cap decimals by eight minus its size
  decimals, and enforce five significant digits except whole prices. Model
  a 10 USDC minimum and a fixed 7 bps quote taker charge. UBTC is a bridged
  asset. The simulator transfers nothing and models no bridge risk.
- Require the active hosted BTC-USDT market's price and quantity ranges and
  exact increments. Use the tier-one taker percentage from the public
  [tiers response](https://docs.hollaex.com/api/public#tiers). The illustrative
  maker/taker tables in constants may differ. Reserve only a lot-rounded
  quantity from the net BTC credit for a protective sell.
- Save the derived terms, source digest and observation second together
  under a writer lock. Reject mismatched, corrupt, future or day-old
  snapshots. The digest detects accidental changes. It does not authenticate
  local files.

## Consequences and reversal

Missing or unrecognized terms prevent simulation. Public tier fees are
estimates and may differ from an account's fees. No endpoint accepts an
operator URL or private key. T-09 first verifies these contracts against
HTTP fixtures. Order accounting, admission and workstation coverage must
succeed before scheduled qualification. To withdraw coverage, disable
the separate registry selection. Preserve recorded terms for old receipts.
