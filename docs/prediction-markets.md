# Paper trading event contracts

Choose **Browse markets** on the welcome screen, **Browse prediction markets** in Workspace, or **Prediction markets** in the header. You can also use **More → Markets** or search for either provider with Ctrl+K (⌘K on Mac). No crypto strategy or exchange key is needed.

Choose **Kalshi** or **Polymarket**, open a contract, and inspect its question, resolution rules, close time and YES/NO quotes. Search filters the page you have loaded. Use the page controls to fetch more markets. The URL identifies both the provider and market, so a saved link reopens that contract.

## Try an example without a feed

Choose **Try an offline replay → Compare example strategies** on the browse screen. Each strategy starts with $10 of simulated cash and the same 62% chance of rain. At observation 3, the strategy willing to pay up to 50¢ buys YES at 48¢. The 45¢ strategy stays out. At observation 5 the synthetic market settles NO, so the purchased contracts pay zero. Check the cash and estimated fees to see how much the entry cost. The example uses a temporary ledger and leaves your paper accounts unchanged.

## Narrow the list

Use **Sort by** and **Activity and timing filters** to find a recent listing, a tight YES spread or a contract near close. Filters and sorting apply to the displayed page. Krellbot remembers each provider's search and page while you inspect a contract. Times use the snapshot clock. Closing time can precede resolution. Missing values sort last and fail numeric filters.

- On Kalshi, volume counts contracts and liquidity sums displayed size at the best YES bid and ask. **Load categories** looks up the series for up to five events per click.
- On Polymarket, volume and liquidity are provider dollar figures. A contract without a reliable market-level YES price can still have a token order book. Open it to see the separate YES and NO books.

## Inspect prices and compare venues

Open **YES price history and recent activity** to inspect the last 6 hours, 24 hours or 7 days. Move the slider or use the arrow keys to inspect a point. Kalshi supplies reported trades. Polymarket supplies sampled prices for the verified YES token at a requested 5-minute or hourly interval. The latest observations and their times are available below the chart. Missing samples and partial trade pages limit coverage. Neither series supplies executable depth.

Use **Compare with Kalshi** or **Compare with Polymarket**. Enter a ticker or numeric market ID, or choose **Find a contract** to browse the other venue. Questions with shared words are suggestions only. Check each YES definition, threshold, source, close time and settlement rule. Two similar questions can pay out differently.

The comparison shows both best asks and available sizes. On fresh open markets it can highlight a YES price difference and add opposing asks. Comparing the sum with 1 assumes USD and pUSD parity and excludes fees and slippage. The two contracts can settle independently and both positions can lose. Comparison cannot create orders.

## Read the book

Each quote has a price per contract and a quantity. Buying consumes asks. Selling consumes bids. Kalshi's complementary YES and NO bids represent the two sides of a binary contract. Polymarket publishes a separate book for each outcome token. Krellbot checks the condition and token identities before using either book.

Check the timestamp alongside the source. A stale snapshot or an empty side offers no current executable price. The rules and resolution source describe how the provider will determine the payout. Only ordinary binary markets with supported payoff, quantity, price and fee rules can generate paper fills.

## Build and test a strategy

On an open, eligible contract, choose **Paper trade this market**. If the market is unavailable, **Build a replay pack** still lets you work with recorded data. Choose a starter in **Strategy setup**.

| Starter | When it considers an entry |
| --- | --- |
| Probability edge | Compare both available asks and choose the strongest qualifying edge after estimated fees. |
| Price threshold | Check just YES or NO when that side's ask is at or below the specified price. |
| Closing window | Compare both asks during the last specified number of minutes before close. |
| Mean reversion | Wait for the selected ask to drop by at least the chosen amount below the mean of 2–50 earlier, distinct book observations. |

Every starter requires a positive after-fee edge at least as large as your minimum. Enter an independent probability of YES, its source, input version and observation and expiry times. Enter `0.65` for a 65% chance. The corresponding NO estimate is `0.35`. Times are local in the form. An estimate can span at most 30 days.

For example, suppose a synthetic YES estimate is `0.65`, the ask is `0.50`, and the estimated fee for one contract is `0.02`. The estimated edge is `0.13`. A threshold of `0.49` still blocks the entry. A threshold of `0.50` and minimum edge of `0.03` allow a decision if size and risk checks also pass. A later book determines whether anything fills.

Choose **Validate pack** to review the allocation and rules. **Download pack** saves the strategy before starting a run. **Use in replay** sends that revision to the recording panel. To revise a saved strategy, choose **Import a strategy pack**, review it, select **Edit pack** and give the changed pack a new run ID.

## Size positions and limit losses

- Each run receives an isolated simulated balance equal to the smallest of paper capital, capital per market and maximum loss per run. No other strategy can spend it. Only one strategy can hold the same market in a paper account at a time.
- Choose fixed contracts, a percentage of available cash or a fraction of the Kelly stake. Maximum contracts, venue minimum, available size, fees and the cash budget still apply. Kelly depends on the quality of the estimate. The [pack format](pack-format.md#prediction-market-paper-packs) describes the calculation.
- Under **Exposure and daily loss limits**, optional shared caps apply to all prediction entries. The strictest armed or paused limit wins, including when a different run has no cap. Category limits count open cost and reservations within the provider category label across both venues. Unknown categories count toward every category. Labels can differ between providers.
- Daily risk counts gross realized losses and fees since midnight UTC plus the open cost and reservations that could still be lost. Gains do not replenish the daily allowance. These limits count a simulated USD and a simulated pUSD as one unit each, without moving or converting funds. A stopped run's positions and losses still count toward other active limits.
- **Take profit and stop loss** use absolute bid prices for the held leg. A check at or above the take-profit bid or at or below the stop-loss bid can request a simulated sale. Another fresh book must support the limit. A price can move through a trigger between checks. Partial and missed exits are possible.

## Start and follow a run

1. Choose **Start paper run** with a current forecast. Open **Prediction paper runs** here or in **Run**, then **Check market now**.
2. Inspect the decision, order receipts, fees, available and reserved cash, and **Positions**. A pending limit intent needs newer executable depth. The local matcher can fill less than requested or cancel the remainder. Market metadata, price history and midpoints alone cannot create a fill.
3. **Pause entries** leaves optional exit checks active even if the forecast expires. **Stop run** permanently disables entries and exits and releases that strategy's shared caps. A fully sold position cannot re-enter. Its caps remain active until you stop the run.
4. Unfilled exits and positions with no exit rules can still settle. Even a stopped run can check for a finalized outcome. Close time, news and the last trade do not establish a winner. Missing or conflicting evidence leaves the position pending or unresolved. Rechecking the same result cannot pay it twice.

The normal unfiltered scheduler tick checks up to two prediction runs per invocation, least recently checked first. Choose a new run ID and a current forecast to replace an expired strategy. A scheduler check does not guarantee a fill.

## Watch for changes

Open **Market alerts** to opt in. Choose a YES ask move in cents, new contracts matching your current filters, or the latest paper strategy decision. The watch checks for waiting, filled, partially filled, cancelled and settled states. It can miss intermediate events between refreshes. Without a receipt ID, repeated summaries with the same status and intent count once. Use one Markets tab because another tab can overwrite settings or restore cleared alerts. A price move counts from the first fresh ask or the last alert for that contract. New matches need a listing or opening timestamp after you enabled the alert.

Refresh the current results, open contract or **Prediction paper runs**, or enable **Refresh every minute while Markets is visible**. Refreshing reads the latest data and never advances a strategy. The watch covers the displayed page or selected book and the latest paper decisions. It can miss changes between checks. Stale quotes, busy-provider fallbacks and fixtures cannot trigger price alerts.

The unread count and the latest 30 alerts stay in local browser storage for this workstation address. A different browser or loopback port gets separate settings. **Mark all read** keeps the history. **Reset alerts** clears the history and turns off the watch.

## Check exposure across strategies

Open **Run → Paper portfolio**. Review open and pending positions, including holdings from stopped runs. Select a prediction contract to revisit its rules and order book. Expand **Closed and settled** to see earlier results. Choose **Refresh portfolio** after a check or settlement.

Each currency has its own totals. Kalshi and USD-quoted crypto positions contribute to USD, while Polymarket contributes to pUSD. Open cost measures the purchase cost of strategy-owned inventory still held. Realized P&L measures completed sales and settlements. Both exclude fees, shown separately. No prices are fetched to estimate what you could sell for now. Incomplete records are flagged and unconfirmed holdings stay out of totals.

## Reuse a paper strategy

The workstation preserves each run's [version 2 strategy pack](pack-format.md#prediction-market-paper-packs).
Its revision is the SHA-256 of the complete pack serialized as UTF-8 JSON with sorted keys, ASCII escapes
and no optional whitespace. This includes the forecast input version and each individual risk cap.
The revision appears in decision and order receipts. Repeating an arm for the same revision preserves
its state, holdings and funding. Use a new pack ID for a changed strategy.

An external model can supply a dated forecast by generating a pack with a source and input version. Review the file locally. The engine executes no code from a pack and needs no model service.

An authenticated client can validate without funding via `POST /api/v1/prediction-paper/validate` or post `{"pack": <pack object>}` to `/api/v1/prediction-paper/arm`
with the workstation CSRF token. The simple strategy form still accepts its existing fields.
To export, read `pack` and `pack_revision` from `GET /api/v1/prediction-paper/runs/{run_id}`.
This local read also works offline. An expired pack remains available for inspection.

## Compare strategies on recorded books

1. Open **Record and replay observations**. Capture 2–100 observations at increasing times, or import a recording. Use **Export recording** to save it before leaving the page. The recording and strategy together must fit within 2 MiB.
2. Use a forecast known and unexpired at the first observation. Choose a manual forecast, send a validated pack from the editor, or import a matching version 2 pack. **Replay recording** runs the same strategy and fill logic in a temporary ledger. Each replay is independent of other armed strategies and their caps.
3. Move the observation slider across the YES or NO path to inspect each decision, the bid and ask, and cash. A later observation can fill a decision or settle a position. The report flags gaps over 60 seconds and identifies the data source, model versions and hashes. Net P&L stays pending while a position is open or unresolved.
4. Choose **Pin as baseline**, change one rule, validate and send the new pack, and replay the same recording. Compare fills, fees, outcomes and individual decisions. Changing the recording clears the comparison. A replay cannot fund a workstation run or alter its cash.

## Work with Krell or MCP

Ask Krell to list public prediction markets, look up an exact market ID, or show local paper status. MCP exposes the same reads as `prediction_markets`, `prediction_market`, and `prediction_paper_status`. Use `prediction_pack_schema` to inspect the format and `draft` to save a strategy for review. Open **Prediction markets** to review the forecast and start the paper run.

## Data and simulation limits

The application reads public market data. It does not need an account, private key or funded wallet. Fees are estimates. Unknown schedules prevent entries. Depth observations support a local immediate-or-cancel model without queue position, hidden liquidity or an execution guarantee. Supported Polymarket settlement requires a resolved binary condition and a single identified winning token. An unsupported or ambiguous resolution remains visible for reconciliation.

The workstation polls public REST endpoints. It supports ordinary binary markets, and its paper matcher simulates immediate-or-cancel orders. Scalar payouts, combination markets, streaming, resting orders and funded exchange execution are outside this workflow. Historical trade prices and candles cannot reconstruct historical executable depth.

The versioned [Kalshi fee model](../src/krellbot/predictions/fees.py) and [Polymarket taker model](../src/krellbot/predictions/polymarket_fees.py) document the pricing inputs. The [prediction roadmap](milestones/M43.md) tracks the broader provider-account, export and owner-validation work.

## Kalshi trade and candle history

From a Kalshi market, open its history and choose an exact ticker, an interval and trades or candles. The downloadable JSON includes the requested interval, the first and last returned records, any gaps, the provider cutoffs and the tiers queried. Dates are UTC. A request covers up to seven days and 1,500 candle periods.

The workstation reads the current archive cutoffs before each request. For trades, it reads the tiers on either side of the **trade creation** cutoff, overlaps their boundary and deduplicates by trade ID. A continuing cursor after four pages of 500 trades per tier, or a repeated cursor, marks that tier's interval incomplete. Request smaller intervals to retrieve additional records. For candles, **market settlement** determines the tier, regardless of how old the requested bars are. The live and historical candle endpoints use different fields for trade prices and volume. Krellbot normalizes both and preserves missing trade prices. [Kalshi historical data](https://docs.kalshi.com/getting_started/historical_data) · [Historical trades](https://docs.kalshi.com/api-reference/historical/get-historical-trades) · [Historical candles](https://docs.kalshi.com/api-reference/historical/get-historical-market-candlesticks) · [Current candles](https://docs.kalshi.com/api-reference/market/get-market-candlesticks)

A completed response means the available pages were exhausted. A period with no returned prints or bars does not establish provider coverage or inactivity. The export contains neither historical book depth nor queue position. Simulated prediction fills require recorded book observations.
