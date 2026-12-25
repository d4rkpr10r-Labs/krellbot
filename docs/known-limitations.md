# Known limitations

This page lists what this release of Krellbot cannot do yet, and where it
works differently from what you might expect. Where a change is still being
decided, the page says it is under consideration. This page carries no dates.

To report a problem, see [Where to get help](getting-started.md#where-to-get-help).

## Live trading is off in this release

- **Krellbot places no real orders in this release.** Paper trading, with
  simulated money, works on every exchange Krellbot lists. No key, setting or
  environment variable turns live trading on. Only a new release can.
- **Kraken and Coinbase are the two exchanges Krellbot's live path is built
  for.** That path has been tested against simulated exchange responses, and
  it stays off in this release. Which exchanges a later release opens to live
  trading is under consideration.
- **Binance has a live path tested only against simulated responses.** It is
  paper only.
- **Every other exchange is paper only:** Binance, Binance.US, BingX, Bitget,
  BitMart, BTCC, Bybit, CoinEx, Crypto.com, Deepcoin, Gate, HTX, KuCoin,
  LBank, MEXC, OKX, Ourbit, Phemex, Pionex, Toobit, WEEX and XT.
- **Six of those have no scheduled prices yet:** Pionex, Ourbit, Toobit, XT,
  Deepcoin and BTCC. A paper run there needs an offline candle file. Before
  you start a run, the Run form says whether its market has scheduled prices.

More detail: [Live trading](live.md) and [Paper trading](paper.md).

## Prediction markets are paper only

- **Markets places no real-money orders, on Kalshi or Polymarket.** It reads
  public market data, needs no account, and runs your strategies with
  simulated cash.
- **Kalshi:** practice orders on Kalshi's demo exchange, with your own demo
  key, are under consideration, and so is when real-money orders could come.
  Real-money Kalshi orders would need their own checks first: key
  permissions, fees, settlement, and Kalshi's rules on who may trade.
- **Polymarket:** an order there is signed by a crypto wallet. Krellbot keeps
  only exchange API keys, in your operating system's keychain, and has no way
  to hold a wallet. Polymarket orders would need a different design.

More detail: [Paper trading event contracts](prediction-markets.md).

## The cloud lane runs paper only

- **Krellbot on a server runs paper strategies only.** The server image keeps
  live trading off, on top of this release's own block.
- **Whether live trading could ever run on a server is under
  consideration.** The server image has no persistent operating-system
  keychain to hold exchange keys, and keys on a server would put more at risk.
- **Krell can't keep an AI key in the server image** for the same reason. Set
  up Krell on your own computer.

More detail: [Krellbot on a server](cloud.md).

## No download is code-signed yet

- **Builds exist for three systems:** macOS on Apple silicon (arm64), Windows
  (x64) and Linux (x64).
- **None of them is code-signed yet.** The installer checks every download
  against a pinned SHA-256 checksum before it installs anything.
- **On first run, macOS may show a Gatekeeper warning and Windows may show a
  SmartScreen warning.** [Code-signing status](getting-started.md#code-signing--notarization-status)
  says what to expect.
- **The plan:** macOS builds signed with an Apple Developer ID and notarized,
  and Windows builds signed with Authenticode. Linux builds stay
  checksum-pinned, with no platform signature.
- **Settings → About** shows whether your build is signed.

More detail: [Code signing and notarization](signing.md).

## Linux on arm64 and Intel Macs are not supported

There is no Krellbot build for Linux on an arm64 processor, such as a
Raspberry Pi or an arm64 server, or for a Mac with an Intel processor. The
installer stops on those machines.

## Krell needs an AI model

- **Krell has no AI model built in.** To chat with her, connect one in
  **Settings → AI model**. Use an API key from a provider, sign in with
  OpenRouter or ChatGPT, or point Krell at your own compatible endpoint.
- **Your provider sets the cost and the usage limits.** Krellbot does not pay
  for or raise them.
- **Krell keeps your key or sign-in in your operating system's keychain.** On
  a machine without a persistent keychain, Krellbot shows a warning and
  stores nothing.
- **Everything else works without a model.** Paper runs, strategies and
  Markets do not need Krell.

More detail: [Connect Krell](getting-started.md#connect-krell).

## Markets can hit the providers' rate limits

Markets reads Kalshi's and Polymarket's public data from your computer,
without an account. Each provider limits how many requests it answers. When
one refuses, Markets shows "The provider is receiving too many requests. Try
again shortly." This can happen even the first time you open Markets. Wait a
short while and try again.

## Research and Strategy studio are Preview

Both work today, and each shows a **Preview** label in its page header.
Research's screens and backtest options, and Strategy studio's graph editor,
may change in a later release.

## An exported backtest records whole days, not exact times

When you export a backtest from **Research** (**Export result**), the file
carries the strategy's fingerprint, the price data's fingerprint, and the fee
and slippage settings. It records the start and end of the test as dates
only, in UTC.

If your test started or ended partway through a day, use **Export exact
window** beside it. That file is the same receipt with the opening times of
the first and last bars the test scored, in UTC. Krellbot does not export
the exact window of a test that scored bars of a holdout, such as a
confirmation run. For such a test the file alone does not give the exact
window, and a rerun from it can cover more bars and give a different result.
Keep a note of its exact start and end times. A test saved before
the v0.9.9 release (3 December 2026) kept no run record, so its exact window cannot be confirmed: run
it again to export the window. Krellbot does not read an exact-window file
back yet: enter its two times yourself when you rerun.
