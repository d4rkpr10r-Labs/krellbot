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

## Paper accounting

Registry v2 uses the original single-entry pack vocabulary with an explicit
integer selector. Refuse v1.1 execution plans until each operation models
these terms. A Hyperliquid buy pays quote fees in USDC. HollaEx buys debit
the gross quote amount, credit BTC after its base fee and place a protective
stop for the net amount rounded down to the nearest lot. Any smaller
remainder stays in the wallet as dust. Both sell in the quote coin. Restarts
read the protected amount recorded with the fill. Daily loss uses the full
cash paid and received for that lot, valuing no dust as managed exposure.

While the stop rests, replaying the same paper entry returns the gross
quantity bought when a single recorded buy matches the order ID, pair and
protected lot. The stop and reconciliation still use the protected lot.
A replay neither places a second order nor changes the wallet.
HollaEx fills are excluded from the integer-bps telemetry because the
hosted rate may be fractional. Public rules and fee units are preserved
with the wallet entry.

A resting stop meets placement limits when accepted. A later gap or
slippage can reduce proceeds below the original minimum. The paper
wallet honors the linked stop at the lower execution price and advances
the bar cursor after settlement. A mismatched order cannot consume it.

## Workstation

Strategies lists the two markets only after an explicit opt-in, which
also shows each one's single pair, the one-market rule and its paper fee.
It says the two run in paper trading with public prices and simulated
fills and need no keys or account, which holds in any release because
neither has a live path. It says nothing of keys or accounts for
Coinbase's added pairs: Coinbase can trade live in a release that allows
it. The opt-in is not stored: a draft, arm or holding on either market
keeps working without it. The workstation's copy of the coverage holds
exactly the rows registry 2 adds or changes, and a test compares it with
the server's registry. Guided and Advanced Run list either venue only
beside a revision that names it. HollaEx's start contract names its fee
basis and says no figure is known in advance, because the run reads the
rate from the public tiers response.
