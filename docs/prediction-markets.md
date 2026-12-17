# Paper trading event contracts

Choose **Browse markets** on the welcome screen, **Browse prediction markets** in Workspace, or **Prediction markets** in the header. You can also use **More → Markets** or search for either provider with Ctrl+K (⌘K on Mac). No crypto strategy or exchange key is needed.

Choose **Kalshi** or **Polymarket**, open a contract, and inspect its question, resolution rules, close time and YES/NO quotes. The URL identifies both the provider and market, so a saved link reopens that contract.

The provider, the contract search and any open contract come first. Use
**Paper runs**, **Wallets**, **Feed** or **Watchlist** under the page title
to move to that section further down. The button moves keyboard focus there
and scrolls to it. It does not open the section, read anything, change your
search or leave the current contract. Use the controls in the section when
you want to read saved information or request an update.
[Page order and jumps](adr/0411-markets-first-viewport.md)

## Search across pages

Type a question fragment, outcome, group or ID to preview the loaded page.
For Polymarket, the preview and cross-page search both accept a market ID
or a condition ID.
Choose a category, series or event where available. You can also limit the
list to contracts closing within an hour, a day or a week. Press Enter
or choose **Search across pages** to apply the filters from the start
of the selected provider's list. **Next page** continues that search.
**Clear filters** leaves search. Each provider keeps its own filters when
you open a contract and return.

Each request searches up to eight provider pages and returns up to 20
matches in the workstation. The status shows how many contracts and pages
were checked. Missing close times are excluded from time filters and
counted separately. Results cover only the fields in public list data.
For example, Kalshi may supply the YES outcome and event ticker without
the full question. Opening a contract still fetches its details and book.
The list can change while you page. A busy provider can leave a partial,
dated list on screen while the workstation retries.

The authenticated list endpoint accepts `q` (case-insensitive substring),
`group` (case-insensitive exact match) and `closes` (`1h`, `24h` or `7d`).
The local server applies the filters. Providers receive only ordinary
public list requests. [Search bounds and evidence](adr/0401-market-search.md)

## Try an example without a feed

Choose **Try an offline replay → Compare example strategies** on the browse screen. Each strategy starts with $10 of simulated cash and the same 62% chance of rain. At observation 3, the strategy willing to pay up to 50¢ buys YES at 48¢. The 45¢ strategy stays out. At observation 5 the synthetic market settles NO, so the purchased contracts pay zero. Check the cash and estimated fees to see how much the entry cost. The example uses a temporary ledger and leaves your paper accounts unchanged.

## Narrow the list

Use **Sort by** and **Activity and timing filters** to find a recent listing, a tight YES spread or a contract near close. Filters and sorting apply to the displayed page. Krellbot remembers each provider's search and page while you inspect a contract. Times use the snapshot clock. Closing time can precede resolution. Missing values sort last and fail numeric filters.

- On Kalshi, volume counts contracts and liquidity sums displayed size at the best YES bid and ask. **Load categories** looks up the series for up to five events per click. These labels filter the current page. Clear the loaded label or search text to search across pages.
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

A run buys only from a market update and a book read at or after the market's opening time, for a contract that settles in its venue's own cash: USD on Kalshi, pUSD on Polymarket. A check that fails this shows **before open time** or **settlement unit mismatch** and buys nothing. A waiting decision is dropped when a later update names another unit or moves the opening past the reads behind it, or when its saved read times are damaged. That check shows **settlement unit mismatch**, **before open time** or **invalid observation time**. When an earlier refusal applies, such as a closed market or a stale book, the check shows that refusal's reason instead, and the decision is dropped all the same. The next check decides again from fresh reads. A decision that has already lapsed, after 60 seconds or a change of fees, is dropped without a refusal as before, and the same check decides again. When only the check's own update or book was read before the opening, the decision keeps waiting. These refusals reserve no cash and use no depth. The rule covers new buys only: a position the run already holds is still watched. See [ADR 1168](adr/1168-paper-execution-window.md).

A Polymarket run keeps the condition and outcome-token pair of its first check whose book read confirms it: both outcome books read in that check carry the market's condition and token IDs. A listing that changes only its protocol version keeps the same pair. When a later check finds another condition or token pair, the run shows **market identity mismatch**. It buys nothing and drops a waiting decision, even if it holds nothing, because its forecast was checked against the earlier books. If it holds nothing, a new run of that market can trade the new listing. A position the run holds shows no current value and pays no result until the market lists its pair again, because the listing no longer describes what was bought. It is then valued again and paid once, even during an entry freeze. With a pUSD loss limit, entries freeze, and after each release the next check freezes them again. To trade before the pair returns, save the loss policy without its pUSD limit, then use **Operations → Release entry freeze**. Kalshi runs are not affected. See [ADR 0619](adr/0619-prediction-condition-binding.md).

While one run holds a position in a Polymarket market, or has an order there that has not finished, another run whose check reads a different pair shows **market held by another run** and reads no book. A run that holds nothing never stops another run.

A run started before this check takes its pair from the checks behind its orders or its waiting decision. A position bought with v1.0.0-beta.3 or earlier, which recorded no pair, keeps the first pair a later valuation read confirms. Until then it is valued and paid on whatever the market lists, and other runs of the market show **market held by another run**. When the records are missing, damaged or name two pairs, the run shows **market identity unverified**. Its position then shows no value and pays nothing until the records are restored.

## Read the timing estimate

A quote’s age starts at its book observation. A run’s last check is when
the workstation finished checking, even if that check failed. When a
decision has no book timestamp, its age stays unknown.

**Prediction paper runs** estimates each run’s next turn from the hourly
schedule and queue. It does not know about the optional observation worker,
which checks runs more often while it is running. See
[Run continuous observation](#run-continuous-observation). For example, six eligible runs across both providers
share two checks per hour. The first two get the next slot, the next two
get the following hour, and a full rotation takes three hours. Paused or
stopped runs with any position, even a settled one, or a reservation still
use slots. The order can change after a manual check, a new run or a run
that is busy with another check. Refresh the runs
after a slot passes to see what actually happened.

One check can request two books. An entry requires a fresh observation
later than the decision and before the forecast expires. If a retained
signal ages past its limit, the simulator requires a new decision. Even
when time remains, the contract may close first or lack executable depth.
An open setup with a known close rechecks the local schedule when the
earliest slot passes. It places no order and fetches no quotes.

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

### Replay this pack

In **Prediction paper runs**, expand **Replay this pack** on an armed, paused or
stopped run. Check its saved revision, forecast input version, dates, order size,
market and run limits, and maximum loss. Import observations for the same
contract or capture them there, then select **Replay recording**. The first
observation must fall inside the forecast window. A forecast that expired
yesterday can still replay observations from when it was current. Each replay
starts with the tightest saved cap and no positions. It never resumes or
changes the saved run.

An authenticated client can post the recording and
`"strategy": {"pack": <saved pack>, "pack_revision": "<saved SHA-256>"}` to
`/api/v1/prediction-replay` with the workstation CSRF token. The handler
recomputes the canonical revision and checks the instrument before simulation.
Each event identifies its pack revision. A matching digest checks consistency
only. It does not authenticate the sender. While a forecast split is locked,
a market it withholds is not replayed. See
[Freeze a forecast evaluation](#freeze-a-forecast-evaluation).

## Share a strategy or compare recorded books

1. Open **Record and replay observations**. Capture observations at increasing times, or import a recording within the existing upload limits. Use **Export recording** to save it before leaving the page. The recording and strategy together must fit within 2 MiB.
2. Use a forecast known and unexpired at the first observation. Choose a manual forecast, send a validated pack from the editor, or import a matching version 2 pack. **Replay recording** runs the same strategy and fill logic in a temporary ledger. Each replay is independent of other armed strategies and their caps.
3. Move the observation slider across the YES or NO path to inspect each decision, the bid and ask, and cash. A later observation can fill a decision or settle a position. The report flags gaps over 60 seconds and identifies the data source, model versions and hashes. Net P&L stays pending while a position is open or unresolved.
4. Choose **Pin as baseline**, change one rule, validate and send the new pack, and replay the same recording. Compare fills, fees, outcomes and individual decisions. Changing the recording clears the comparison. A replay cannot fund a workstation run or alter its cash.

## Work with Krell or MCP

Ask Krell to list public prediction markets, look up an exact market ID, or show local paper status. MCP exposes the same reads as `prediction_markets`, `prediction_market`, and `prediction_paper_status`. Use `prediction_pack_schema` to inspect the format and `draft` to save a strategy for review. Open **Prediction markets** to review the forecast and start the paper run.

## Data and simulation limits

The application reads public market data. It does not need an account, private key or funded wallet. Fees are estimates. Unknown schedules prevent entries. Depth observations support a local immediate-or-cancel model without queue position, hidden liquidity or an execution guarantee. Supported Polymarket settlement requires a resolved binary condition and a single identified winning token. An unsupported or ambiguous resolution remains visible for reconciliation.

The workstation polls public REST endpoints. It supports ordinary binary markets, and its paper matcher simulates immediate-or-cancel orders. Scalar payouts, combination markets, streaming, resting orders and funded exchange execution are outside this workflow. Historical trade prices and candles cannot reconstruct historical executable depth.

The versioned [Kalshi fee model](../src/krellbot/predictions/fees.py) and [Polymarket taker model](../src/krellbot/predictions/polymarket_fees.py) document the pricing inputs. The [prediction roadmap](milestones/M43.md) tracks the broader provider-account, export and owner-validation work.

## Kalshi fee estimates

For each open market, the workstation checks the series, event overrides
and any market waiver. During a waiver the paper order receipt shows when
it ends. Cash rounding still applies. At $0.50 for five contracts with a
standard multiplier, the estimated taker fee is $0.0875, or $0 during
a waiver. The paper account starts a fresh decision when fee terms change.
An expired quote or an unknown schedule prevents the entry. Open positions
can still settle.

New recordings identify the model and the deadlines used. Older Kalshi
recordings lack waiver information and keep their original assumption of
no waiver. Replay shows the recorded model when available. For older
recordings it labels the November 2026 model as an assumption. Unknown
versions and mixed fee models cannot be replayed.
[Dated schedule and assumptions](adr/0505-kalshi-waivers.md)

## Kalshi trade and candle history

From a Kalshi market, open its history and choose an exact ticker, an interval and trades or candles. The downloadable JSON includes the requested interval, the first and last returned records, any gaps, the provider cutoffs and the tiers queried. Dates are UTC. A request covers up to seven days and 1,500 candle periods.

The workstation reads the current archive cutoffs before each request. For trades, it reads the tiers on either side of the **trade creation** cutoff, overlaps their boundary and deduplicates by trade ID. A continuing cursor after four pages of 500 trades per tier, or a repeated cursor, marks that tier's interval incomplete. Request smaller intervals to retrieve additional records. For candles, **market settlement** determines the tier, regardless of how old the requested bars are. The live and historical candle endpoints use different fields for trade prices and volume. Krellbot normalizes both and preserves missing trade prices. [Kalshi historical data](https://docs.kalshi.com/getting_started/historical_data) · [Historical trades](https://docs.kalshi.com/api-reference/historical/get-historical-trades) · [Historical candles](https://docs.kalshi.com/api-reference/historical/get-historical-market-candlesticks) · [Current candles](https://docs.kalshi.com/api-reference/market/get-market-candlesticks)

A completed response means the available pages were exhausted. A period with no returned prints or bars does not establish provider coverage or inactivity. The export contains neither historical book depth nor queue position. Simulated prediction fills require recorded book observations.

### Preview and import a price window

In **Historical trades and candles**, select **Trades and candles together**. Set the time range and candle interval, then choose **Preview data window**. Check the exact bytes, data source, UTC times, missing pages and intervals without a candle before saving. Each candle runs from just after the previous candle's closing time up to and including its own, so a trade exactly at a closing time belongs to that candle. The window works the same way between its start and end times. Trades where a candle is missing stay unmatched, with one exception for New York days. A daily candle that closes at midnight UTC covers exactly the 24 hours before it. One that closes at midnight New York time starts where the previous candle closed if that was at most 25 hours earlier, so days of 23, 24 or 25 hours all join up. If no candle closed in those 25 hours, it is taken to start 25 hours before it closes. So after a missing New York day, trades in up to its last two hours count toward the next candle, and those hours are not shown as without a candle. The file keeps the prints at the start time or after the end time, and a candle closing at the start time, but the counts leave them out. Provider notes about missing candle ends can include the left boundary even when the first observed candle covers it.

**Import this window** saves the previewed JSON to `prediction-windows/<sha256>.json` inside the workstation home. If an import fails, try again: a repeated import never rewrites a saved window, and it replaces a broken file with the same name. **Download imported window** verifies its SHA-256. A process restart or eight newer previews can expire the pending import. Preview again if needed. A combined window can occupy up to 4 MiB. Choose a smaller range if the window is too large or pages are missing. The archive cannot authorize simulated fills or replace an observation recording.

For Kalshi and Polymarket recordings, **Import recording** shows a local preview before replay. Check the transmitted byte count, gaps over 60 seconds and how many observations have an order book. The 60-second threshold is a visual aid only. The replay service still validates the file and decides whether a quote can support a simulated fill. **Preview recording** has the workstation check a file of any size as a replay would. See [Check a recording before replay](#check-a-recording-before-replay) and [ADR 0815](adr/0815-price-window.md).

### Review two contracts for research

Read the full resolution rules on both venues. Record the exact wording and settlement source, the source time zone, the UTC millisecond cutoff, the side representing the proposition, the void policy and how settlement pays out. Include ID values from the two contracts. An unknown term blocks equivalence. Identical titles cannot establish it.

For the authenticated, CSRF-protected local POST to `/api/v1/research/rule-review`, provide a `contracts` object containing `kalshi` and `polymarket`. Each contains `market_id`, `rules`, `source`, `timezone`, `cutoff_ms`, `orientation` (yes or no), `void` and `settlement`. Send null for unavailable terms. A preview returns the text and hashes, blocked fields, decision and pair digest without saving.

After reviewing both sides, submit the same object with top-level `sha256` and `decision` of `approve` or `reject`. Even exact terms need approval. A rejection revokes a prior approval. The decision applies to the submitted snapshot only and never enables orders or verifies future rule changes.

### Simulate two legs independently

After approving the two exact snapshots, use the local authenticated POST `/api/v1/research/paired-simulation` with `contracts` from that review, UTC millisecond `at_ms` up to 253402300799999, decimal-string `quantity` up to 1,000,000, `kalshi_side` of `yes` or `no` and an `observations` object. Name both `kalshi` and `polymarket`. Each value is a captured frame, null for absent evidence, or a quote object with `quote` and `observed_ms`. The second side is the opposite of the first. A `quote` is the price of that leg's own side: with `kalshi_side` of `yes`, the Polymarket quote is its NO price.

Version 1 requires each captured leg to equal the single reviewed term set: the rule text and close time exactly, and Polymarket's resolution source. Real venues word their rules differently and close at different times, so no unedited Kalshi and Polymarket pair can yet produce a recorded-depth result. Results so far come from synthetic or edited captures. They are not market evidence.

For Kalshi, the reviewed `rules` must equal its primary rules, a blank line, then its secondary rules. An empty part is left out, with no blank line. For Polymarket, `rules` must equal its primary rules and `source` its secondary rules, which name the resolution source. The reviewed `cutoff_ms` must equal each venue's close time. The study also checks native token identity. Kalshi settlement-source review relies on the operator's declaration.

Each leg is one immediate purchase across its recorded levels. A capture taken after `at_ms` is refused. The book and the market observation must each be at most 60 seconds older than `at_ms`, and each must be read at or after the market's opening time. A recent read from before opening does not count, so take a new capture once the market is open. Each venue's reads are checked against its own opening time. A quote must also be at most 60 seconds old, and not dated after `at_ms`. The quantity must suit each venue's captured step and minimum. Kalshi counts in steps of 0.01 contracts with a minimum of 0.01. Polymarket counts in steps of 0.01 with the market's own minimum order size. At each level the fill rounds down to the step, so size below one step is skipped. One malformed level on the leg's side of the book refuses the whole leg, even a level the purchase would not reach: off the price grid or out of order, bids included. A best bid at or above the best ask also refuses it. Fees round per fill as one paper order does. Kalshi fee terms must come from a capture that records waivers, and they must still apply at `at_ms`. A waiver or known fee change that ends at or before `at_ms` refuses that leg. Each leg must settle in its own venue's cash. Recorded size caps every fill. A quote never supplies size. A leg that bought something lists the fee terms it used under `fee_schedule`, as a paper order records them, so a zero fee during a waiver shows its `waiver_until_ms`. Check **unmatched** even when both books filled something. Seven simulated contracts on one leg and two on the other would leave five unmatched on the first. USD and pUSD charges stay separate. No account, order or settlement is created.

A leg's `status` is `filled` or `partial` when it bought something. Otherwise it gives the reason:

- `missing`: the observation is null.
- `invalid`: the observation cannot be read, or does not match its venue, market, outcome tokens or fee fields. A price at or outside 0 and 1, a repeated price or a level without size anywhere in the book is also `invalid`.
- `quote_only`: a quote without recorded size.
- `invalid_quote`: a quote outside 0 to 1, more than 60 seconds old or dated after `at_ms`.
- `source_change`: Polymarket's resolution source differs from the review.
- `terms_change`: the rule text or close time differs from the review.
- `ineligible`: the capture is dated after `at_ms`, or at `at_ms` the market is not open (paused or closed, for example), not yet open or past its close time. A combination market, an unsupported payoff or unsupported settlement bounds is also `ineligible`, and so is a book or market observation read before the market's opening time. A capture without a readable opening time is `invalid`. See [ADR 1164](adr/1164-paired-trading-windows.md).
- `currency_mismatch`: the market does not settle in its own venue's cash (USD on Kalshi, pUSD on Polymarket) or names no currency.
- `settlement`: a result, settlement value or settlement time is recorded.
- `no_depth`: no book, no asks on the leg's side, or nothing fills.
- `stale`: the book or the market observation is more than 60 seconds older than `at_ms`.
- `fees_unknown`: no fee terms were captured.
- `fees_unverified`: the Kalshi capture does not record waivers.
- `fees_expired`: a Kalshi waiver or fee change ends at or before `at_ms`.
- `quantity_rule`: the quantity does not suit the venue's step or minimum.
- `invalid_depth`: a malformed level on the leg's side of the book.
- `crossed`: the best bid is at or above the best ask.

`basis` is `quote_only` when either leg has only a quote. Otherwise it is `recorded_depth` when both legs filled something, and `unmatched` when they did not.

### Shortlist related questions

Open **Markets → Compare two venues** to run it from the workstation. The library function is `scan` in `krellbot.application.cross_venue`. The route is the authenticated, CSRF-protected local POST `/api/v1/research/candidates`. Send exactly four fields:

- `kalshi` and `polymarket`: up to 16 contracts each. Each contract has a `title` of up to 512 printable characters, its rule-review `terms` (`market_id` and the seven terms above) and a captured `frame`, or null. In a title, a no-break space or any other space character counts as a space. A market can appear only once in its list.
- `exclude`: up to 256 pairs to skip. Each pair is a Kalshi ticker, then a Polymarket ID.
- `at_ms`: the UTC reference time in milliseconds, up to 253402300799999. Quotes are as of this time, not now.

Titles only nominate a pair. The two titles must share a word, and the shared words must be at least half of all their words. Common words such as "will", "above" and "not" do not count, and nor does a word ending in n't, such as "won't" or "isn’t". So a question and its opposite can still pair up. The numbers in both titles must match, in order. A number keeps its sign, a percent and a k, m or b scale. So "100k" matches "100,000" but not "100". "5%" does not match "5", ".5" does not match "5", and "-1" does not match "1". A pair is dropped when it is excluded, or when its exact terms were rejected in rule review. A shared word never shows that two rules are the same. At most 256 pairs are compared, and each capture is checked once.

Each candidate shows the shared words, the review decision and digest, and the blocked fields. `equivalent` is true only when the exact terms were approved, both venues are `current` and one direction has a quoted ask on each venue: Kalshi YES with Polymarket NO, or Kalshi NO with Polymarket YES. An outcome with the status `no_depth`, `invalid_depth`, `crossed` or `quantity_rule` has no quoted ask, whatever asks its book records. Any other outcome has a quoted ask, and an ask counts whatever its size and fee status. A quoted ask is a price only, so a study of an `equivalent` pair can still match nothing, for example when fee terms are missing or the recorded size is below one step. Quoted asks are not a blocked field, so their absence never stops an approval, and an approval stays when its pair is not `equivalent`. An approval covers only the exact terms it was made on. `orientation` is `same` only when the pair is `equivalent`, and `unknown` otherwise. Titles never decide it, and the declared orientations do not either. Each contract has one declaration for all its partners. Two questions such as "Chiefs win" and "Eagles win" exclude each other, but both can lose, so they are not two sides of one bet. `declared_orientation` shows each venue's declaration, `yes` or `no`, or null when it is unknown. It is what was declared, not a check. A pair whose declarations differ stays on the list for review. Rule review blocks `orientation` for it, so it cannot be approved as it is.

Each venue has a `status`. `current` means its capture passed the same checks as a two-leg study leg. The capture's rule text and close time equal the reviewed terms, and on Polymarket its source does too. The capture was taken no later than `at_ms`. The market is open at `at_ms`, settles in its own venue's cash and has no result. The book and market observation are at most 60 seconds old, and both were read at or after the market opened. Otherwise the status is `missing`, `invalid` or the study's reason, such as `terms_change` or `stale`. A venue that is not `current` adds `unverified_frame` to the blocked fields. No capture checks the other terms. The timezone, void, settlement and orientation terms on both venues, and the Kalshi source, are declarations only.

For a `current` venue, each outcome shows its best ask, the venue's `minimum` order, and the estimated `fee` and `cost` of one order of that minimum, in the venue's own currency. Its status is then `estimated`, and `fee_schedule` shows the fee terms behind the fee, as in the two-leg study. During a Kalshi fee waiver the fee is 0 and `fee_schedule` shows `waiver_until_ms`, when the waiver ends. The fee rounds as one paper order does. A Kalshi order of 0.01 contracts at 0.50 costs 0.0052 USD, and 0.0002 of that is fee. That is not a rate per contract, so do not scale it. Missing, unversioned or expired fee terms leave the fee, cost and `fee_schedule` empty, with the status `fees_unknown`, `fees_unverified` or `fees_expired`. An outcome without usable depth shows only `no_depth`, `invalid_depth`, `crossed` or `quantity_rule`. USD and pUSD are never added together. The shortlist never uses recorded size, so it claims no fill. Only the two-leg study uses size. Nothing here places an order, paper or live, or saves anything.

### Bind a review to both captures

The three routes above review and study the declared terms. Three more routes also bind what each capture is: `candidates`, `rule-review` and `paired-simulation` under `/api/v1/research/native-v2/`. Each is the same authenticated, CSRF-protected local POST, and each needs exactly one `X-Krellbot-Pair-Review` header with the value `native-pair/v2`. A request without that header, with another value or with the header twice is refused. The routes above refuse the header. The workstation panel still uses the routes above.

From each capture the server reads the event, the series, the recorded YES label and the settlement cash. On Polymarket it also reads the complete instrument: the condition and the YES and NO token IDs, in that order. That instrument must be valid for the market, and the book's copy of it must match. These two identities and both sets of declared terms make one digest, in its own format, `native-pair/v2`. A decision on the declared terms alone never counts for a native review, and a native decision never counts for the routes above.

`candidates` takes the same four fields as the shortlist route. Each candidate adds `native`, with each venue's identity. A venue's identity is null when its capture cannot be read, or when its YES label or cash is not text, is longer than 1,024 characters or holds a character that UTF-8 cannot encode, such as a lone surrogate. Such a pair cannot be approved, and the rest of the batch still answers. The candidate's `review`, `review_sha256` and `blocked` come from the native review.

`rule-review` takes `contracts`, both captures under `observations`, named `kalshi` and `polymarket`, and `at_ms`, up to 253402300799999. Add `sha256` and `decision` to decide. The body can be up to 256 KiB, as for the study. The answer adds `native` to the fields of the declared review, and its `format` is `native-pair/v2`. A candidate and a review of the same captures at the same `at_ms` give the same digest and blocked fields. `unverified_frame` is blocked when a capture has no identity, or fails a check of the two-leg study at `at_ms`. `yes_label` is blocked when a YES label is blank, a placeholder such as `unknown` or `n/a`, or holds a character that is not printable, other than a tab or line break. Either one stops an approval. A rejection still works. It revokes that exact pair, with those identities, and hides it from later native scans. A declared term that holds a character UTF-8 cannot encode gets the route's fixed 400, and no decision on it is saved.

`paired-simulation` takes the fields of the two-leg study and `sha256`, the approved native digest. The study works the digest out again from both captures and refuses the request unless the two match and the digest is approved. A capture that is null, cannot be read or holds only a quote has no identity, so it refuses the study. The result has the `format` `paired-research/v2` and the `review_scope` `native-pair/v2`, both inside the data that `result_sha256` hashes.

A new condition, swapped outcome tokens, another YES label, event, series or cash, or another market needs a new approval, even when the declared terms and every copy in the capture change together. New prices, sizes and fees keep the approval. The study checks them again, as the study of declared terms does, so a stale capture still fills nothing. These checks cover the captures you supply. They cannot show that a local file came from either venue. See [ADR 1311](adr/1311-native-pair-review.md).

### Compare two venues from the workstation

Open **Markets → Compare two venues**. Try the synthetic example, or choose your own JSON batch in the same format as the shortlist route above. **Download example format** shows that format. A batch can be up to 2 MiB. It stays on this computer, and it cannot approve anything by itself.

Real venues word their rules differently, so no unedited Kalshi and Polymarket pair can be approved yet. Approval needs the same rule text on both sides. The example is synthetic. It was captured from test fixtures, not from the venues.

Choose a pair to review. The panel shows each venue's terms as declarations. A current capture checks only the rule text and close time, and on Polymarket the source. Each of those terms says when it matches the capture. The other terms are marked as declared. The panel says **Same bet** only when the exact pair is approved, both captures are current and one direction has a quoted ask on each venue. Otherwise it says the pair is not shown to be the same bet. **No quoted opposing asks** means neither direction has a quoted ask on both venues. Approval cannot supply a price.

Each quote is a price without size, for one order of the venue's minimum, in that venue's own cash. A zero Kalshi fee during a waiver shows when the waiver ends. USD and pUSD are never added.

To approve, choose **Approve exact terms…**. The confirmation shows the pair digest. Tick the box to say you checked both sets of terms against the venues' own rules, then choose **Confirm approval**. The panel sends that exact digest and reads the pair back with a fresh scan. **Reject this pair** revokes an approval of those exact declared terms and hides the pair from the panel's later scans. A native review of the same pair is a separate decision: the rejection neither revokes a native approval nor hides the pair from a native scan. Neither button places an order.

For an approved pair with both captures current, choose the Kalshi side and the number of contracts per leg, then **Simulate pair**. This works without quoted opposing asks too. The panel shows each leg's fill and cost in its own cash, and how many contracts on each venue have no partner. A leg can fill nothing, for example when its side of the book has no asks or no fee terms were captured. In the synthetic example, five contracts per leg match three, and two Polymarket contracts stay unmatched. Changing the side or the number clears the result.

The panel checks every answer against what it asked. An answer that breaks a rule above shows nothing. If a decision cannot be confirmed, the panel hides the list until **Scan again** reads the reviews back. A read-only Tailscale session cannot run any of this, because every step is a POST. Closing the panel forgets the batch and any result.

### Entry freeze

A workstation freeze blocks arming, resuming and buying on Kalshi and Polymarket.
The local API returns HTTP 409 with code `kill_switch_engaged` for an arm or
resume attempt. Checks can still read resolutions and settle existing positions.
A signal saved before a freeze is invalid even after release and restart. A check
that loses the race after reserving cash cancels the order and releases the
reservation without filling it. Fills committed earlier stand.
### Save contracts across pages

Choose **Watch** beside a Kalshi or Polymarket search result. **Open watchlist** brings back both providers after a restart. The two counts describe the saved contracts in this workstation home. A title and save time are bookmarks only. Select the contract to check its current rules, quote time and available depth. A missing book remains unknown. **Remove** forgets the bookmark without stopping or changing a paper run.

### Capture watched observations

In the workstation, open the watchlist and choose **Capture due Kalshi watches** or **Capture due Polymarket watches**. Each press makes one pass with a budget of five attempts on that venue, so up to 70 public requests to Kalshi or 25 to Polymarket. Saving a watch, opening the watchlist, checking coverage and reviewing a range never capture. The answer names how many watches were checked, captured, recorded with a gap and still due. An answer the page cannot check is shown as unknown, never as a capture.

From an authenticated workstation session, POST a JSON object such as `{"kalshi":5,"polymarket":5}` to `/api/v1/prediction-watchlist/capture` with the session CSRF header. This makes a single pass over due contracts, even during an entry freeze. Omit a provider or set its budget to zero to leave it untouched. Each provider accepts up to ten **capture attempts** per pass. On an open contract, an attempt makes up to 5 public requests to Polymarket, or up to 14 to Kalshi, which can read up to eight pages of fee changes. A closed contract takes one or two. A pass with both budgets at ten can therefore make up to 190 requests. A failed read spends an attempt. Offline fixture mode refuses capture, so fixture data never enters the archive.

GET the same route to see each contract’s latest sequence, capture time, gap, rule digest, close and next due time. It also says whether that latest row is verified. A verified row has no gap, or a missed interval, and holds one version 1 observation of that very market, stored exactly as capture writes it, taken at that time and labelled as the venue’s public data or as a fixture. On Polymarket its condition and two distinct outcome tokens must also be valid and match its book. The check does not compare the observation with the row’s stored rule digest or close, as **Review range** and discovery do. A row whose stored digest or close is missing or differs still counts. An empty history is unknown. Among contracts due when a pass starts, it first takes those never attempted or at least a minute past due, oldest due time first. Next come those whose known close is still ahead, earliest close first, then the rest, oldest due time first. A contract is due again 15 seconds after its last observation or failed read. A capture that lands 15 seconds or more after its due time records a missed interval. The remaining count is due work beyond the budget. A damaged or empty archive is refused, never replaced by an empty history. After an interrupted capture, status reads can fail until the next capture pass recovers the archive. To start a new history, move `markets/observations-v1.sqlite3` and every file beside it whose name begins with that name out of the Krellbot home together. Capture is refused while its `-journal` or `-wal` file stays behind. A gap is a missing observation. Never treat it as evidence of a fill or an unchanged book. The home-local archive is separate from paper orders. Reopening the workstation resumes the same sequence.

### Check a range for offline replay

In the workstation, open **Watched recording** under a contract in the watchlist, or under **Replay this pack** in a prediction paper run. **Check local coverage** shows the latest sequence, whether it was captured, captured late or failed, or whether its recorded evidence could not be verified, and when it is next due. A contract with no capture shows its coverage as unknown. **Review range** checks the latest range, or the first and last sequence numbers you enter. The review shows the sequences and why the range starts there, the recording preview, the contract terms digest and, on Polymarket, the condition and token digest. It also shows the file size, which is always within the replay import's 256 MiB less 64 KiB. Changing a sequence number clears the review.

**Download recording**, and **Use in paper replay** in a paper run, send the reviewed sequences and SHA-256 back. The page hashes the bytes it receives, one MiB at a time, and saves or replays them only when their size and SHA-256 match the review. Any refusal or mismatch clears the review, so the next attempt starts from a new one. If the archive changed since the review, the route's own `recording_changed` message shows. **Use in paper replay** passes the file to the replay's streaming import with the reviewed digest, which the replay checks again. Choosing another file afterwards clears that digest, but a digest you typed stays. Replaying it gives the same digests as importing the downloaded file. A replay is a paper simulation of recorded prices, not market performance. Every refusal code shows in plain words with the next step. A code the page does not know shows that what happened is unknown. See [ADR 0911](adr/0911-watch-replay-controls.md).

POST `provider` and `market_id` of a watched market to `/api/v1/prediction-watchlist/recording` with the session cookie and CSRF header. A request without them, or from another origin, gets 403 before its body is read. A read-only Tailscale session is refused, as for every other POST. The body can be up to 1 KiB, and the route takes no query parameters. This local review checks up to 100 recent consecutive observations ending at the latest sequence. It stops at a failed read, a missed interval, a gap of 30 seconds or more, or changed terms, and `boundary` names the reason: `capture_gap` or `terms_changed`. It also starts after the latest observation that replay refuses on its own, and then names `observation_refused`. A capture keeps what the provider published, so a stricter replay check can refuse an observation stored intact. Otherwise it is `archive_start`, or `recent_limit` when 100 observations were reached. A range whose earlier observations were deleted is a `capture_gap`, never the start of the archive. If the latest attempt failed, or replay refuses the latest observation, select an earlier range. Include both `first_sequence` and `last_sequence` for an exact inclusive range of up to 10,000 observations, which answers `selected`. Every observation in it must be archived, from one capture source and under the same terms.

The answer gives the range, its `bytes` and `sha256`, and the counts and times a preview reports. Add the returned sequence endpoints and `sha256` to the request to download those exact bytes as a v1 recording. A preview or import of the file reports the same digest. Keep the digest separately. Two observations are required to replay. The JSON replay route reads at most 2 MiB, strategy included, so send a larger file to the streaming import, as the replay panel does for any file over 2 MiB less 64 KiB. An export never exceeds 256 MiB less 64 KiB, so it always fits that import with its options line. Public observations can carry redistribution restrictions. See [ADR 0910](adr/0910-watch-recording.md).

The route reads only the local archive, calls no provider and saves nothing. Each read is a short statement of its own, so a capture pass waits for one read at most. One review or download runs at a time. A check stops at its next observation when its request ends or the workstation stops, and the next request can start once it has stopped. A download ends when its connection takes nothing for 60 seconds, or as soon as the workstation stops. The file then stays short of its length, so compare its size and SHA-256 with the review before using it. The operating system takes bytes in bursts of up to about a third of its send buffer, so a slow client must still read a few megabytes a minute. Past the session checks, every answer has `Cache-Control: no-store`, and each refusal has a fixed code and message. `invalid_request` has two messages: `Expected a JSON object with unique properties.` for a body that is not one, and `Choose a watched market and at most 10,000 consecutive observations.` for any other malformed request.

| Status | Code | Meaning |
| --- | --- | --- |
| 400 | `invalid_request` | The body or query is not a market and an optional range and digest |
| 413 | `payload_too_large` | The body is over 1 KiB |
| 404 | `watch_not_found` | The market is not on the watchlist |
| 404 | `observations_not_found` | The archive holds no observation of the market |
| 409 | `forecast_withheld` | The sealed forecast holdout withholds the market, groups an event that any archived observation of it names with a withheld forecast, or cannot read such an event |
| 409 | `capture_gap` | The range holds a missing, failed, late or deleted observation, or ends after the latest |
| 409 | `terms_changed` | The terms or the capture source change within the range |
| 409 | `observation_unverifiable` | A stored observation is not exactly as a capture pass saves it, or a chosen range fails replay's checks between observations |
| 409 | `observation_refused` | Replay refuses an observation of the chosen range on its own, or the latest observation without a range |
| 409 | `private_content` | A stored observation holds text that looks like a credential or a local path |
| 409 | `recording_changed` | The range no longer has the requested `sha256` |
| 413 | `recording_too_large` | The range, or one observation, is larger than an import reads |
| 409 | `export_busy` | Another review or download is still running |
| 409 | `export_stopped` | The request ended before its check did |
| 409 | `capture_busy` | Another connection holds the archive. Retry after the `Retry-After` header |
| 409 | `capture_interrupted` | A crash left an archive write unfinished. The next capture pass clears it |
| 409 | `watchlist_unreadable` | The saved watchlist cannot be read |
| 503 | `capture_unavailable` | The archive cannot be read |
| 503 | `forecasts_unavailable` | The forecast records, holdout or family links cannot be read while they could withhold the market |
| 503 | `storage_error` | Temporary storage for the file is unavailable |
| 503 | `workstation_stopping` | The workstation is stopping |

While the holdout is sealed, the route refuses every market whose forecast the list withholds, and every market that any of its archived observations, in any range, places in an event the split joins to a withheld forecast, test or purged alike. This includes groups joined by earlier or current family links. A recording receipt saved before the lock cannot bypass the refusal. Before anything else, it reads about half a kilobyte of every archived observation of the market and the full text of one observation per set of terms. Nothing prunes the archive, so this grows by about 1 GB of reads, about three seconds with a warm cache, for each year of 15-second captures. An observation whose event cannot be proven refuses the market until the holdout is revealed. Once the holdout is revealed, these markets export as any other.

### Run continuous observation

In **Markets**, open the watchlist and choose **Start continuous capture**. While the page stays open, the workstation runs one pass of the observation worker at a time, the next a second after the last one ends. Each pass checks at most one due watch on each venue, within the worker's limit of 10 public requests a second per provider, and skips a venue that the worker paused after provider failures. It never checks or changes a paper run and reads no spot book. The panel shows when the last pass ended, what it checked and captured, the gaps it recorded, the watches still due, any paused venue, and when the next pass starts.

Capture runs only while the page is open. **Stop continuous capture**, leaving Markets, closing the watchlist, hiding or closing the page, an ended session, a refusal or an answer the page cannot read stops it, and the page does not retry. A pass under way may finish, and the panel says so and shows its result.

One collector captures in a home at a time. While the terminal worker below runs, the page has nothing to start: **Start continuous capture** answers `terminal_worker_active`, and a page already capturing stops with the same words. A terminal worker that starts while a page's pass is under way waits for that pass to end, printing one `waiting` line if the wait lasts, then goes on. A page never stops it. Each pass of the page, in any tab, holds a lock of its own, so a second pass at the same time answers `observation_pass_running`. Every capture, **Capture due** included, holds the capture lock, so a pass that meets another capture answers `capture_busy`. No two captures run at once, and a watch is captured again only once it is due. The page's passes count requests in the terminal worker's request windows and keep its provider pauses, which are stored in the home and survive a restart. The page stops on each of these answers and says why. See [ADR 0918](adr/0918-continuous-capture-page.md).

The page sends `POST /api/v1/prediction-watchlist/observation-pass` with an empty JSON object of at most 256 bytes, behind the session, CSRF, origin and host checks. A pass takes no settings: its budgets, venues and markets are the worker's defaults and the watchlist. A body of more than 256 bytes answers 413 `payload_too_large`. Any other body, or any query parameter, answers 400 `invalid_request`. While the workstation stops it answers 503 `workstation_stopping`, and in offline fixture mode 403 `prediction_offline`, reading nothing. While a terminal worker runs it answers 409 `terminal_worker_active`, while another page pass runs 409 `observation_pass_running`, and while another capture runs 409 `capture_busy`, each reading nothing. An unreadable watchlist answers 409 `watchlist_unreadable`. An archive that cannot be read or written, or any other failure, answers 503 `capture_unavailable`. A pass answers its `attempts`, `captured`, `gaps` and `backlog`, as **Capture due** does, and the venues it found `paused`. It reports no observation age.

To keep observing with the workstation closed, or to check paper runs and record spot books too, start `python -m krellbot.application.observation_scheduler --kalshi-reads 10 --polymarket-reads 10` in the intended workstation home. The worker uses the home named by `KRELLBOT_HOME`, or `~/.krellbot` when that is not set. Use `--once` for one pass or press Ctrl+C to stop the foreground worker. No automatic installation occurs. Only one worker runs in a home. A second one prints `observation_worker_active` and exits. That includes `--once` while another worker runs. Running the worker checks existing armed paper runs, including simulated entries if permitted. Freeze new entries to keep observing without new purchases. It also checks paused or stopped positions awaiting settlement. Offline mode makes no public reads.

Each pass tries two eligible runs and one due watch per provider, then waits one second. A run that can still buy is checked every minute. A run that holds a position, has an unresolved settlement or still reserves cash is checked every four minutes. So is an armed run that cannot buy now because entries are frozen or its market was not open at the last check. An armed run that can never buy again and holds nothing is checked once an hour, as the platform scheduler does, so that a later correction is still seen. That is an armed run with nothing held, unresolved or reserved, whose position has settled or whose forecast has expired. With a paper loss limit, a run on the four-minute pace is checked one minute before its price would be too old, but never more often than once a minute. If a check could not refresh a held price, the next minute tries again while the price is still fresh. A check adds a row to the run's paper ledger when the run has a position, settled or not, or when its market is not open. A run with no position on an open market adds none. While the worker checks a run, a request to pause or stop that run can be refused as busy. At one request per second a check can take about 15 seconds. Try again when it ends.

Each limit is the number of public requests that may start in any rolling second for that provider, from 1 to 100. A request that finds the second full waits for a free slot instead of failing. It is refused as `local_read_budget` only after two seconds without one. Failures spend a slot. The worker records each slot before the request starts. An unreadable record counts as full for one second and is then replaced. If the clock steps back, spent slots free within a second. At one request per second the slowest Kalshi check still ends about 15 seconds after its first read, well inside the 60 second price limit. Slow replies add to that time.

Repeated checks within a minute reuse the same trading key. The output lists checked runs, captures, gaps and due work still waiting. **Operations** shows the last pass of either collector, the page or the terminal worker, under **Continuous capture**. See [Continuous capture](operations-status.md#continuous-capture). A run that fails is listed under `failed` with the class of its error, and the other runs and captures go on. A zero count does not certify a current book. Manual reads and other processes can also consume provider capacity.

### Check observation age and provider delays

Each pass reports an `age` section. A market's age is the time since the older of its last market observation and its last book. A watch misses the target once its age reaches 30 seconds. The section counts watched markets, closed or settled markets, unknown ages and the shortfall. A closed or settled market has no book to age, so it is left out of the p95. An open market without a book counts as unknown. So does a market not yet read, a failed latest read, a latest recording that is not verified as coverage describes, a capture stamped ahead of the local clock and a book more than 60 seconds older than its capture. A latest observation that is damaged, not stored exactly as capture writes it, or over 2 MiB, which is never parsed, reads unknown for its own market only. Damage to the row’s other fields still stops the whole report, as before. An older row is never used in place of the latest row, and nothing in the history is changed or deleted. See [ADR 1172](adr/1172-observation-identity.md). Unknown markets count toward the shortfall. The p95 is the nearest-rank value. It is null while any market is unknown, and when no watched market is still trading.

The worker pauses a provider only after a rate limit, another error reply from the provider, or a transport failure such as a timeout or a failed connection. A missing market, an unreadable reply or the worker's own wait never pauses a provider. The first failure pauses the provider for one second. Each further failure in a row doubles the pause, up to 64 seconds. After a rate limit the pause also lasts at least the provider's Retry-After. The worker reads at most 60 seconds from that header, and no pause lasts more than 64 seconds. A successful read ends the run of failures. The pause survives restart. An unreadable pause record pauses the provider for one second and is then replaced. If the record cannot be replaced, the provider is not paused. If the clock steps back, a pause still ends within 64 seconds.

While a provider is paused, the worker starts no checks or captures for it. The other provider carries on. The output lists paused providers under `paused`. A request already under way waits for a pause that ends within two seconds. A longer pause refuses it at once as `provider_backoff`. If the pause record cannot be written or removed, for example while a scanner holds it, the worker keeps the reply and skips that pause. A failed later book cannot justify a fill.

### Stream book snapshots

Krellbot does not connect to any order book stream yet. No screen, worker or recording uses stream data, so every book Krellbot shows or records still comes from a REST read. A library (ADR 0406) can check single snapshot frames from Kalshi, Polymarket, Coinbase and Kraken. It takes only a whole book. An incremental update, a wrong instrument, a crossed book, a message cut short or with a repeated key, an invalid sequence and a frame received more than 15 seconds ago are refused. Each refused frame or failed stream read falls back to exactly one ordinary REST read, with that read's own limits and request budget. A stream book names the clock that dates it. Without a provider book time, its age starts at local receipt. Until a versioned stream format exists, a stream book is shaped so that capture, paper runs and the book screens all refuse it: none of them can record, price or show one. Nothing measures transports yet. The library holds the rule a later measurement would follow: keep REST unless at least 30 paired measurements show a strictly lower stream p95. Kalshi's stream needs a signed handshake even for public data, so keyless public reads cannot use it. Connecting to streams, choosing a transport by measurement and recording stream books are not built yet. Stream data never changes a paper position, and Krellbot claims no timing or execution advantage for it.

### Find watched markets worth a look

The discovery feed marks watched markets that are moving, new or closing soon. It reads only local captures and never fills in a price. [Discovery rules](discovery.md)

### Record a forecast before testing it

A new paper run registers its first prediction for that contract at the resolution horizon, even if it never buys. A new strategy name, update or retry cannot replace it. The workstation also accepts research declarations without arming. Use the authenticated session and CSRF header to POST to `/api/v1/prediction-forecasts`. Include provider, market_id, horizon, source, input_version, probability_yes as a decimal string, as_of_ms and expires_at_ms. For an explicit skip send a null probability and a short lowercase skip_reason such as `insufficient_history`. A reply of `registered: false` keeps the earlier record for that horizon. You also get it once any horizon of the contract has a recorded outcome, because a later forecast could not get a binary target.

Horizons are `resolution`, `1h`, `24h` and `7d`. GET the same path to inspect pending, skipped and resolved records. POST only provider and market_id to `/api/v1/prediction-forecasts/observe` to check the public outcome. Missing results, conflicting outcomes, late declarations and voids have no binary target. The registry does not report trading returns.

A settled forecast gets a binary target only if the workstation saw the market still open, with no result, after you registered it. For `1h`, `24h` and `7d` that reading must come at least that long after registration. For `resolution` any later reading counts. The record shows the latest such reading as `undecided_ms`. A paused, closed or determined market proves nothing. The record shows the first such reading after registration as `not_open_ms`, and later open readings no longer count. The provider's close and settlement times never count, because a result can be public before them. Without that proof the forecast is marked `late`, even if it was registered before the provider's settlement time. Each check of a paper run records a reading. For a research declaration with no paper run on the contract, check the outcome while the market is still open.

Once a registered forecast has recorded a reading that shows an outcome, no forecast on that contract declared at or after that reading can get a binary target, on any horizon. A reading taken while no forecast on the contract was registered does not count, nor does one the workstation could not save to the forecast record. An outcome is a result, a settlement value or time, or a determined, disputed, amended or finalized status. Such a forecast is still registered and is marked `late` when the market settles. This also applies to paper runs, to repeated readings, after a restart, and when a reading stamped before your declaration arrives after it. The record shows the earliest such reading as `decided_ms`. A forecast registered after it carries the same time, or its own registration time if the clock has stepped back. Any other reading stamped before registration is ignored, so a pause or close without an outcome does not count against a later forecast.

An open reading is still only the provider's claim. A result can be public while Polymarket still accepts orders, or shortly before Kalshi closes a market early. Polymarket readings are stamped when the reply arrives, so a proof can reflect a state older than its stamp.

A Polymarket forecast is scored only on the condition and outcome-token pair it was first read under. It keeps the pair of the first reading, at or after registration, that an outcome check or a paper check records for it. A listing that changes only its protocol version keeps the same pair. Polymarket can list a market ID again with another condition, or with its outcome tokens the other way round. A reading of that listing never records an outcome and never counts as an open reading. It can still record that the market showed a result or was not open, which can only stop a forecast from being scored. The forecast stays pending until a reading of its own pair shows the result, and a forecast that never sees its pair again is never scored. A relisting before the first reading goes unnoticed, so check the outcome right after you register a research declaration. A pending forecast saved by an earlier build takes the pair of its next reading and keeps the proof it already has, whichever listing that came from. One whose outcome is already recorded keeps no pair and is read as before. Kalshi forecasts keep no pair. After a rollback, an earlier build ignores the pairs and records an outcome from whatever the market lists. If a kept pair cannot be read, an outcome check of its contract answers 503 `forecasts_unavailable` and records nothing, and a split is refused with `holdout_unavailable`. See [ADR 0913](adr/0913-forecast-condition-binding.md).

An outcome check marks a recorded outcome `disputed` when a reading of the forecast's own pair conflicts with it. Another result does, a void or an unresolved final included. So does a final whose close or settlement time is at or before the open reading that proved the lead time, because the forecast would then be late. A reading stamped after a settled result's reading also disputes it when it shows the market trading again or names another event. Late, void and unresolved outcomes have no target, so those two readings leave them as they are. Those two readings are not compared with a Polymarket outcome that an earlier build recorded without a pair, because the reading may be of another listing. A close moved anywhere else disputes nothing, because Kalshi markets can close early and a Polymarket end date is only planned. Nor does a settlement time after the reading that reports it, which [ADR 0914](adr/0914-settlement-clock.md) reads as the clocks disagreeing. The same final read again, a field the provider leaves out, a failed read, a reading of another Polymarket pair and a paper check dispute nothing. The two later readings change only the outcome and its target. The declaration and the first outcome's time, close, event and proof stay, and the reading's event joins `events`, as every reading's does. As before, a dispute for another result, and any later final of a disputed record, records that final's time, close and event. A later agreeing reading never undoes a dispute. A disputed forecast is never scored, and a new split purges it. A split locked earlier keeps the outcome it sealed. The panel checks a contract only while one of its forecasts is pending, and that check reads every horizon of the contract, so nothing reads a settled contract again on its own. The route checks any declared contract. Checking only the contracts you got wrong can remove only losing forecasts, so those scores are not an honest sample. See [ADR 1204](adr/1204-forecast-disputes.md).

### Estimate a forecast from past outcomes

Krellbot can work out a forecast from counts you type. In **Forecast evaluation** in Markets, while the split is unlocked, open **Estimate a forecast from past outcomes**. For one Kalshi or Polymarket contract, enter how many comparable cases have resolved, how many of them resolved YES, where those counts come from, the time the counts are as of and when the estimate expires, both in UTC. **Review estimate** shows every value that would be registered: the contract, the resolution horizon, the YES probability, the method, the input version, your source and both times. It also shows both times in your browser's time zone, so a local time entered as UTC is visible before anything is registered. **Register forecast** registers exactly those values. **Cancel** registers nothing.

The estimate is (YES cases + 1) ÷ (all cases + 2), rounded half to even at 12 decimal places. It starts from even odds, as if one YES and one NO had already been seen, so 0 of 10 gives 1/12 and no estimate is 0 or 1. Near either end the panel shows more digits, such as 99.995% for 19,998 of 19,998, so it never reads 0% or 100%. Cases run from 1 to 1,000,000. The input version records the method and the counts, such as `past-outcomes-v1/8-of-10`. The counts and the source are your own claim. Krellbot checks neither, sends nothing to another service and prepares no order or paper run. Count only cases resolved by the counts' time, and leave out the contract itself.

The route is `/api/v1/prediction-forecasts/estimate`, with the same session and CSRF header. POST `{"inputs": {...}}` with provider, market_id, cases, yes, source, as_of_ms and expires_at_ms to get the forecast and its `sha256`. Nothing is registered. POST the same inputs with `"confirm": "<sha256>"` to register. The workstation works the forecast out again and registers it only if the digest still matches, through the same registry as a typed declaration with the same refusals. Changed inputs answer 409 `estimate_changed`. Inputs it cannot take, including an estimate that has expired since the review, answer 400 `invalid_estimate`. A busy store answers 409 `forecasts_busy`, and damaged forecast records answer 503 `forecasts_unavailable`. None of them registers anything. Sending a confirmation again answers `registered: false`. A registered estimate is an ordinary forecast: the rules that decide whether any forecast is scored decide for it too. The panel offers the estimate only before the lock. After the lock the route still accepts one, as the declaration route does. The list withholds it like any other later declaration, and it never joins the frozen sample.

### Freeze a forecast evaluation

The authenticated POST route `/api/v1/prediction-forecasts/split` takes `cutoff_ms` and a nonnegative `embargo_ms` below `cutoff_ms`. Use UTC milliseconds. Choose the boundary before inspecting results. The first valid split fixes the cohort in this home. Its response includes the training rows, the number of training and held-back rows, and a SHA-256 digest. It does not say how the held-back rows divide between test and purged.

Records of the same provider event stay together. Each record lists in `events` every event that a reading of its market named. Once its outcome is recorded, the record joins all of them, so a market the provider moved to another event stays with its siblings in each. A pending record joins no group. A record saved by an earlier build joins the event saved with its outcome and any event a later reading names. The registry knows an event only from its own readings, so if the provider moved a market before the registry read it, the earlier event is unknown. After a rollback, an earlier build forgets a record's `events` when it records an outcome or a dispute for it. A split locked after that can separate the record from a related record in an earlier event. Events linked in any saved revision of the event family limits stay together too, across providers and through other linked events, even after you remove the link. Only each revision's events are read. If a revision has a group whose events are empty or cannot be read, every new split is refused with 503 `family_risk_unknown` until the ledger is repaired or restored from a backup, because a missing link could let related events straddle the split. A whole group trains only if every record in it was registered before the cutoff, and its last close and recorded outcome come before the cutoff minus the embargo. A test row's source time and registration are both at or after the cutoff. Only a settled forecast with a probability and its stored proof of lead time is scored. Pending, skipped, late, void, unresolved and disputed records are purged from scoring but stay in the registry. So are forecasts that span the boundary. A purged record keeps its group out of training only if it was registered at or after the cutoff, or it closed or got its outcome at or after the cutoff minus the embargo. A void or late record that ended before that does not, and a pending record keeps no group out. The split is refused unless it has at least one training row and one test row.

While the split is locked, GET `/api/v1/prediction-forecasts` shows each record outside training with its declaration only. Its outcome is `withheld`, and its outcome time, target and evidence fields are null. The record omits `close_ms`, `event_ticker` and `events` rather than returning them as null. This also applies to forecasts registered after the lock. If the holdout or a registry record cannot be read, the list answers 503 `forecasts_unavailable` with no records. An outcome check answers the same and records nothing when a record of its contract cannot be read. A new declaration answers the same and registers nothing when an outcome of its contract cannot be read. A paper arm on that contract is refused. This includes text that is not UTF-8 and a record holding NaN or an infinite number. A damaged holdout record does not stop outcome checks from recording their readings.

Keep the digest. Submitting `{"reveal":"<digest>"}` to this route opens that exact test set permanently. This ends fitting against the locked study. Reopening a reveal returns the same snapshot. New declarations, readings and policy edits cannot change the locked set. The reveal returns the outcomes sealed at the lock, even if a later reading disputes one in the registry, so compare the two before scoring. A damaged holdout record refuses the split with `holdout_unavailable`. If another write holds the local store, the route answers `holdout_busy` and changes nothing. Try again shortly.

While the split is locked, a withheld market is not replayed. A market is withheld when the forecast list withholds its forecast, or when an event that any observation in the recording names joins a withheld forecast's group, through the same events and family links as for watch export. This covers the replay route, the streamed import, a comparison with a saved paper run and its `rerun_index`, and making or verifying a prediction experiment draft. Discovery offers no trial of such a market. The replay routes answer 409 `forecast_withheld`, or 503 `forecasts_unavailable` while the forecast records, the holdout or a family link cannot be read, in the same words as watch export. The refusal comes before the replay runs, so it is the same whatever the result. A recording and its digest saved before the lock cannot bypass it. A paper run on that market still ticks, settles and shows its decisions. With no locked split, or once it is revealed, a replay gives the same answer as before, byte for byte. See [ADR 0829](adr/0829-replay-withheld-markets.md).

Apart from those refusals, watch export and the frozen study, the lock hides results only in the forecast list and the forecast scores:

- A market page and the `prediction_market` read in Krell or MCP still show the provider's status, such as finalized. The page's book and trade history can show the result. A paper run shows the settlement it pays.
- A `registered: false` reply to a new horizon can show that its contract has a recorded outcome. Whether a record appears in training can show that a related later forecast has one. Neither shows which outcome. A refused split can show that no later forecast was scorable.
- Restoring a backup taken before the lock removes the lock and the mask. After a rollback, an earlier build ignores both, so its forecast list shows every result.
- It cannot hide results you have already seen.

### Score forecasts made after the fact

You can score forecasts written down elsewhere, or after the event, without adding them to the registry. In the workstation, use **Unverified forecast history** in Markets (see below). Otherwise POST the document to `/api/v1/prediction-forecasts/history` with the session cookie and CSRF header. A read-only Tailscale session is refused, as for every other POST. The body can be up to 2 MiB with 1 to 2,000 rows. Here is a complete synthetic example:

```json
{
  "format": "forecast-history/v1",
  "rows": [{
    "provider": "kalshi", "market_id": "KXDEMO-26DEC-T1", "horizon": "resolution",
    "probability_yes": "0.8", "source": "offline notes", "input_version": "demo-1",
    "as_of_ms": 1000, "declared_ms": 1100, "expires_at_ms": 1500,
    "close_ms": 2000, "event_ticker": "KXDEMO-26DEC", "family": "demo",
    "result": "yes", "outcome_ms": 3000, "reading": null
  }]
}
```

Its Brier score is 0.04. It has no reading, so it has no midpoint and counts as unmatched.

Each row has the fields of a forecast declaration: provider, market_id, horizon, probability_yes, source, input_version, as_of_ms and expires_at_ms. They follow the same rules, so the expiry is within 30 days of `as_of_ms`. For a skip, send a null probability and a short lowercase `skip_reason`. Each row also has these fields, with times in UTC milliseconds:

- `declared_ms`: when the forecast was made. It must be at or after `as_of_ms` and before `expires_at_ms`.
- `close_ms`: when the market closed. It must be in the past, and at least the horizon after `declared_ms`. For `resolution` it must still be later than `declared_ms`.
- `event_ticker`: the provider's event. `family`: your own code, up to 80 letters, digits, `_` or `-`, for events that belong together.
- `result`: `yes`, `no`, `void` or `pending`. `outcome_ms` is when it was known: at or after the close and in the past, or null when pending.
- `reading`: null, or one recorded observation of the same contract, in the recording format an exported recording or the capture archive uses.

Each forecast can appear once. Every horizon of one contract must give the same event, family, close, result and outcome time.

A reading gives a midpoint only if it passes the checks a frozen split makes on its reading. It must come at or before `as_of_ms`, and before `declared_ms` and the close. Its market and book must be no more than a minute old at `declared_ms`, and neither may be read before the market's opening time. The market must be open and tradable and settle in the venue's own unit, the event must match, and the book must have both sides, no crossing and prices on the market's grid. Its `source` must be the provider's public data label, such as `Kalshi public data`. A reading that does not qualify leaves the forecast unmatched. A reading that cannot be read refuses the whole document, and so does a Polymarket reading whose outcome tokens are not valid.

This is weaker than a frozen split. The lock takes the latest reading in the capture archive, and if that one fails, the forecast stays unmatched. Here you choose the reading, so any reading from the minute before `declared_ms` that passes gives a midpoint. Nothing checks where a reading came from. Its prices, capture times and source label are as the document gives them. A Fixture reading relabelled as public data, or a book typed in by hand, gives a midpoint and a `difference` that look real.

Skipped, pending and void rows are counted in `excluded` and never scored. The other rows are scored as frozen scores are, with the same fields in `scores`. Rows that share a provider event or a family form one event group for `interval`.

The answer says what it rests on:

- `made` is `after_the_fact`. These forecasts were not registered on this workstation before their outcome.
- `registry` is `untouched`. Nothing is saved. The forecast registry, frozen split and capture archive are not read or changed, and these scores never mix with registered forecasts.
- `basis` says what each part rests on. `document_bytes` and `reading_bytes` are `sha256`: a digest identifies those bytes and nothing more. Every other part is `declared`: it comes from the document, and nothing confirms it is true. These are `times`, `probabilities`, `outcomes`, `events`, `reading_contents` and `midpoints`. Reading contents are everything a reading holds, such as its prices, capture times and source label. The midpoints are worked out from those prices.
- `input_sha256` is the digest of the parsed document. `readings` lists the `frame_sha256` of each reading that gave a midpoint. It is the digest of the reading's one observation, so you can compare it with your own captures. `result_sha256` is the digest of the rest of the answer. Each digest is the SHA-256 of UTF-8 JSON with sorted keys, ASCII escapes and no optional whitespace, written as 64 lowercase hex characters. The same document always gives the same answer.

A digest shows which bytes were scored. It cannot show when a forecast was made, that a reading came from a provider or that an outcome is right. The lead time is checked only against the close you declare, and a result can be public before the close. These scores are not a track record and do not qualify a strategy. No fill, order, balance or profit enters them, and they do not show an edge or market performance.

A document that breaks any rule answers 400 `invalid_history` with one fixed message. This includes extra or missing fields in the document, a row, a reading or its observation, NaN, infinite numbers, booleans or decimals where a time belongs, and a lone surrogate such as `\ud800` in any text. Send the body as UTF-8. Bytes that cannot be decoded answer 400 `invalid_request`, as does a body that is not a JSON object or repeats a key. A larger body answers 413 `payload_too_large`.

### Read forecast scores

Open **Forecast evaluation** in Markets to read them, or GET `/api/v1/prediction-forecasts/scores` in the workstation session. Before a split is locked it answers `{"state":"unlocked"}`.

While the split is locked, you get scores for the training forecasts only. `counts` gives the training and held-back totals, as the lock did. Nothing shows a test score, the test count or any other detail of a held-back forecast. After the reveal, the reply adds the test scores and the test and purged counts.

The Brier score is the mean squared error of the YES probability, with 1 for YES and 0 for NO. Lower means smaller errors. Each horizon of a contract is a separate forecast. The registry keeps the first forecast for each horizon and refuses later ones, so a forecast cannot be revised. No fill, order, balance or profit enters any score.

The lock saves a market midpoint with each training and test forecast. It is the middle of the best YES bid and ask in the last reading the workstation captured before the forecast. That reading must come at or before the forecast's `as_of_ms`, and before its registration and the market's close. Its market and book must be no more than a minute old at registration, and neither may be read before the market's opening time, as in a replay. A read exactly at the opening counts. The market must be open and tradable and settle in the venue's own unit (USD on Kalshi, pUSD on Polymarket), and the book must have both sides, no crossing and prices on the market's grid. A Polymarket reading must keep valid outcome tokens and, for a forecast that keeps a pair, be of that pair in either protocol version. Only public provider data counts, never fixture data. Capture times come from this computer's clock. If it steps back after a forecast is registered, a capture taken later can carry an earlier time and be saved as that forecast's midpoint.

If the last reading failed, does not qualify or cannot be read, the forecast has no midpoint. An earlier reading never takes its place. A reading that only came late still counts.

The midpoint, spread, capture time and SHA-256 of the reading are saved in the locked split. Later captures, edits or a removed archive cannot change a score. Without an archive every forecast is unmatched. If the archive exists but cannot be read, the lock answers 503 `capture_unavailable` and locks nothing. If another connection holds the archive, the lock answers 409 `capture_busy` at once and locks nothing. Try again shortly. Do not move the archive to get past it, because the lock would then save no midpoints. If a crash left an archive write unfinished, the lock answers 409 `capture_interrupted` and locks nothing. The lock only reads the archive, so it cannot clear that write. The next capture pass clears it, and then the lock can go ahead. The lock reads the archive in one snapshot. A capture pass waits up to five seconds to save, so a very long lock read can make one capture pass fail. A split locked before midpoints were saved stays readable, with every forecast unmatched. A split keeps the midpoints it saved, so one locked before a build checked the opening time and unit keeps a midpoint from a reading that fails those checks today. The capture archive, while it keeps that reading, can find it by the saved SHA-256, but nothing rechecks the midpoint.

Paired scores use only forecasts with a midpoint. `difference` is the midpoint's Brier score minus the forecast's, on those forecasts. It is the mean of each forecast's difference, rounded once. A positive difference says the forecasts had smaller errors on this sample. It does not show an edge. Unmatched forecasts count only in the overall score. Always check `paired` and `unmatched`.

There are ten calibration ranges of 10 percentage points each. Each range includes its lower edge, and the last one also includes 100%. Spread ranges are at most 2 cents, over 2 up to 5 cents, and over 5 cents. An empty range has a count of 0 and null values, which mean unknown.

`interval` resamples whole event groups 1,000 times with seed 4703, and keeps every forecast of a group together. It gives the 2.5% and 97.5% values of the paired difference. With fewer than two groups that have a midpoint, it is null. The same locked split always gives the same interval.

Scores use the outcomes sealed at the lock. A later dispute or correction in the registry does not change them, so compare the forecast list first. A damaged holdout or training record answers 503 `forecasts_unavailable` with no scores. Held-back records are scored only after the reveal. Until then, damage that only scoring would find in one leaves the reply unchanged. After the reveal it answers 503.

### Check the coverage floors

GET `/api/v1/prediction-forecasts/assessment/scores` in the workstation session. It reads the same locked split as the scores route. It checks the training forecasts, and the test forecasts after the reveal, against three floors:

- at least 100 scored forecasts;
- a saved midpoint for at least 80% of them;
- at least 30 event groups among the forecasts with a midpoint.

Each floor is checked in whole numbers, so 199 midpoints for 250 forecasts (79.6%) misses it. A sample below any floor gives its counts and `"coverage_only": true`. `missed` names each floor it misses, with the number `required` and how many it is `short`. For midpoints, `required` is 80% of the scored forecasts, rounded up. Such a sample gives no Brier score, difference, interval, calibration or spread figures.

A sample that meets every floor gives the same figures as the scores route, with `"coverage_only": false`. Only revealed test forecasts get a `comparison`. It is `lower_error` when the difference and its whole interval are above zero, and `higher_error` when both are below zero. Anything else is `inconclusive`. Training never gets one, because you fitted against it. A comparison describes this frozen sample only. It does not show an edge or predict returns.

Before the reveal, the answer has no test figures. Of the held-back forecasts it shows only their total, as the scores route does. Damaged records answer 503 `forecasts_unavailable` in the same cases as the scores route. **Forecast evaluation** in Markets does not read this route yet, so it still shows figures for samples below a floor. The scores route still gives every figure, for checking the arithmetic.

### Evaluate forecasts in Markets

Open **Forecast evaluation** in Markets. Nothing is read until you open it, and closing it drops what it showed. It shows four separate steps.

1. **Declare forecasts.** Arming a paper run declares its forecast. Research declarations use the route above, or **Estimate a forecast from past outcomes** while the split is unlocked. The panel lists every declaration by contract and horizon, with its source, input version, data time and expiry. If those cannot be read for one declaration, its line says so and the rest of the list still shows.
2. **Check outcomes.** **Check outcome for** a pending contract reads that contract from its provider. It never takes a typed result. A forecast scores only if a reading showed its market still open after you declared it. A check reads every horizon of the contract. A reading that contradicts a settled result marks it **Disputed**, and it is never scored.
3. **Lock the split.** Enter the cutoff in UTC and the embargo in whole minutes, then choose **Review lock**. The list shows declaration times in UTC, like the cutoff. The review shows the exact boundary. It also shows the cutoff in your browser's time zone and how many listed forecasts were declared before it and at or after it, so a local time entered as UTC is visible before anything is sent. **Lock split permanently** sends it. **Cancel** sends nothing.
4. **Reveal the test set.** **Review reveal** shows the full frozen sample digest. **Reveal test scores permanently** sends that digest and no other.

While the split is locked, the list shows which declarations are in training and which are not. It shows no outcome for any of them. The panel shows training scores only. It never shows a test score or count before you reveal that digest.

Each score says what it is measured on. It gives the number of settled forecasts, how many have a midpoint, how many event groups they come from and how many have none. The split facts give the training count and the held-back total. After the reveal they give the test and excluded counts. The interval shows only with at least two event groups. With one group the panel says why there is none. A calibration range with fewer than 10 forecasts shows no YES share, because so few events cannot show calibration. No figure is a profit, a return or market performance.

The panel checks every answer against what it asked. An answer with a field it does not expect, a count that does not add up or a value out of range shows nothing. So does a lock or reveal answer for another boundary or digest. Then refresh before you do anything else. If the workstation does not answer a check, lock or reveal, or fails it with no reason the panel knows, the panel says it cannot tell whether anything changed and shows nothing until a refresh. When the workstation accepts a change, the panel reads the forecasts again. If that read fails or does not match the change, the panel still says the change happened and says what could not be read. It then shows no step until you refresh, so it never offers a lock or reveal again from what it showed before. The panel describes every refusal in its own words. A refusal the route sends before it changes anything keeps what the panel showed. A busy store, archive or provider says how long to wait. Unreadable forecast records show nothing.

### Check a forecast history in Markets

Open **Unverified forecast history** in Markets to score a forecast history file without the API. Choose a `forecast-history/v1` file of 1 byte to 2 MiB, then **Score file**. Nothing is sent before that. Closing the panel drops the file and the answer. The panel sends the file's own bytes to `/api/v1/prediction-forecasts/assessment/history`. That route scores the document as `/api/v1/prediction-forecasts/history` does and refuses the same documents with the same answers. Nothing is saved, and the file never joins your declared forecasts, the frozen split or their scores.

The route then checks the scores against the coverage floors above. Below any floor the answer gives `"coverage_only": true`, the counts and `missed`, and the panel shows only those. A file that meets every floor gives the figures with `"coverage_only": false`. It never gets a `comparison`, because the file declares its own times, outcomes and readings and nothing kept its forecasts from being fitted to them. The answer's `format` is `forecast-history-assessment/v1`. It keeps `made`, `registry`, `basis`, `input_sha256`, `excluded` and `readings`, and has no `result_sha256`. For every figure and that digest, POST the same file to the route above.

The panel shows the file name, how many rows were scored, skipped, pending or void, how many scored forecasts have a midpoint and from how many event groups, and the parsed document's SHA-256. It labels every result unverified. Its figures describe that file only. They are not an edge, a track record or market performance. An answer in another format, with a field the panel does not expect, or whose counts, readings or missed floors disagree shows nothing. The panel describes every refusal in its own words. A read-only Tailscale session cannot score a file, because it is refused every POST.

## Revisit a saved simulation

When running a recording, select **Keep this replay in local history** to
save its inputs on this workstation. The copy includes the forecast source.
Keep sensitive text out of the recording and strategy. Ordinary replay
without this option leaves no history entry.

Open **Markets → Replay history** and choose the reference shown after saving.
Entries start closed. Opening one checks the saved bytes, reruns the simulation
in isolation and compares its evidence. An unavailable or sealed replay cannot
show a verified result. Matching hashes cannot certify where the data came from.

Expand a decision to inspect the order limit, requested quantity, best ask and
size on that observation, fill cost, fee, remaining cash and position. Recorded
size precedes any simulated queue adjustment. The decision that sets a limit
can use a different book from the later fill. Unknown values are never zero by
assumption. Files stay in the local home under `event-replays` until removed. Home backups exclude these private copies.
See [ADR 1125](adr/1125-local-event-replay-history.md).

## Compare and export replay evidence

Under **Replay this pack**, load a recording and select **Try a variant** to
change the YES probability, minimum edge, contracts per order or any of the
three capital and loss limits. **Replay variant** runs an isolated copy.
Changing decimal precision changes the effective revision. Clearing the
checkbox restores the saved pack. The manual replay form has its own label.

**Export replay evidence** downloads a local JSON manifest. Its seven SHA-256
values cover canonical JSON, using the same encoding as pack revisions.

| Name | What the digest covers |
| --- | --- |
| Pack | Original saved pack, or generated manual pack |
| Effective pack | Full v2 pack used by the simulator after edits |
| Recording | Entire recording, including observation order |
| Scenario | Both pack digests, recording digest, input mode, model versions and validated changes |
| Ordered decisions | Replay response's events array in recorded order, including the effective pack revision on every event |
| Cash ledger | Final isolated account, including positions, fees, funding and orders, each with the pack revision that placed it |
| Metadata | Provider, contract, declared data source, first and last timestamps, count and gap count |

The replay API returns this manifest under `evidence`. For a variant, include
`changes` beside the saved pack and its revision in the strategy, for example
`{"risk.max_loss":"2.00","minimum_edge":"0.03"}`. The response's top-level
`pack_sha256` always names the effective pack. Legacy `strategy_sha256` on
manual requests still names the original form configuration.

The manifest excludes raw recordings, forecast source text and account data.
It identifies inputs for a separate reproduction. Compare the saved pack,
effective pack, recording and scenario first. Compare decisions and cash
only after matching those inputs. A matching final balance alone says
nothing about the order of decisions.

Every event records the effective pack revision, and so does every order. A
variant's decision digest therefore never matches a replay of the exact saved
pack, and its cash digest differs whenever the variant placed an order, even
when no decision or amount changed. An account without orders records no
revision. Matching decision digests mean the same effective pack made the
same decisions. Matching cash digests mean the same final account. To see
whether a variant changed a decision or an amount, compare the listed events
and the ending cash, fees and P&L.

## Check a recording before relying on a replay

If you have earlier evidence, paste its **Recording SHA-256** into
**Expected recording SHA-256** before replay. The authenticated API accepts
the same optional value as `recording_sha256` beside `recording` and
`strategy`. A mismatch refuses the replay. With no independent digest,
structural checks cannot prove that the observations are original.

Polymarket captures keep the condition ID and both outcome token IDs with
each market and book. A changed token, mixed event or inconsistent market
stops replay. Older files missing those IDs cannot establish which
token supplied each ladder. Keep the original for inspection and capture
fresh observations for new simulations. Only locally captured recordings
can be exported from the recording panel.

Capture times must strictly increase. A forecast already expired at the
first observation is refused. If it expires during replay, an earlier
pending decision cannot fill. A repeated, absent or empty later book cannot
supply fills. Check the decision list for the reason. Local replay under an
entry freeze remains available in its own temporary ledger.

Each observation is checked against its own opening and close. A decision
or fill never uses a market record or book read before the opening time,
even when the capture ended after it. The decision list then says
**before open time**, unless an earlier check already refused it, and a
pending decision waits for a later book. A capture at or after the close
says **past close time**, or **not open** when its record already says
closed. A recording is refused when it settles in a unit other than its
venue's: USD for Kalshi and pUSD for Polymarket. Nothing is converted. It
is also refused when a later observation moves the opening time past a
book the replay could already use. Preview, import and replay give the
same refusal.

### When a result is unverifiable

A paper position reads **unresolved** with `future_settlement` when the
provider reports a final settled more than five seconds after its own
observation. It reads `open_with_outcome` when an open contract reports a
result, a settlement value, even zero, or a settlement time. It reads
`settlement_unit_mismatch` when a final names a unit other than its venue's
own: USD on Kalshi, pUSD on Polymarket. Only a final must name that unit. A
non-final read in another unit is not a contradiction. Nothing is
converted. See [ADR 1174](adr/1174-paper-settlement-unit.md). A position
already unresolved for another reason keeps that reason. Cash, inventory
and any earlier payout stay unchanged. While the position is unresolved,
its strategy buys nothing.

Each check reads the contract again. A check that reads the contradiction
again leaves the position unresolved. If the position was never settled and
only such reads left it unresolved, the first newer non-final read without
a contradiction gives it that read's ordinary state: open while the
contract is open, otherwise pending. A pending position waits for the
final. Only a final in the venue's unit pays, once, even under an entry
freeze, and only if it was read no more than five seconds before any
settlement time it reports. A position settled before, even at a zero
payout, or unresolved for another reason, stays unresolved until such a
final.

With a paper loss limit set, an unresolved position has no value, so the
check that reads it freezes every new entry on the workstation, as for any
position that cannot be valued. The freeze stays after the position
recovers or its final pays. Release it with
**Operations → Release entry freeze**. While the position is still
unresolved, the next check freezes entries again. An event family limit
that covers the event refuses entries with `family_risk_unknown` while the
position is unresolved.

The five seconds cover Kalshi's HTTP Date, which rounds a read down to
whole seconds, and a small difference between clocks. If this computer's
clock trails by more than five seconds, `krellbot doctor` warns. A run
then waits for the excess before it settles. A recording made with that
clock can hold a final dated after its observation. Such a recording is
refused whole, and its settlement window cannot be captured again. Correct
the clock before you record a settlement.

A run makes no entry on an open contract that reports an outcome and drops
its own waiting decision. Another run's waiting decision on that contract
fills only on a newer read without a contradiction. The contract page shows
the reason. Discovery offers no trial over such a capture.

Preview and replay refuse a recording if any observation holds such
evidence, judged by the market's own observation time, not the capture
time. Keep the original for review and capture a new window.

## Compare paper checks with replay

Under **Replay this pack**, run an exact replay or a variant. Select
**Why different?** to open the earliest difference. Check the market, time,
pack hash and decision on both sides. A changed pack counts as unmatched
even if the trade looks identical. Checks are numbered from 1, as in the
replay's list of events. Each category shows its count and the check where
it first appears, so a gate difference behind an early timing difference
stays visible. A category reads "at least" while any check is unmatched,
"first seen at" when an earlier unmatched check could hide an earlier
difference, and "Unknown" when the run has no paper checks. Times are local,
to the millisecond. A fee shows its unit only when the recording names it.
The comparison reads paper checks once. Compare again to include newer ones.
Choose any **Replay check** and use **Rerun decision** to inspect that check
and the simulated balance then. Changing inputs clears the old comparison.

Send the saved pack and recording to the authenticated replay endpoint again
with the replay's `recording_sha256` and
`"comparison":{"scenario_sha256":"<scenario digest>"}`. The workstation
reads local paper checks for this pack ID in insertion order. It compares
each with the replay check at the same zero-based index. Checks pair by
order, not by time, so a recording captured separately from the paper
checks differs in timing at every index. Timestamps are compared exactly,
including the end of each check and every book the strategy read. A paper
check can consume two books while a replay checks one recorded
observation. A book read only to value a held position, for its current
value or a paper loss limit, is not evidence, because the strategy does
not use it. Differences describe evidence and cannot establish cause.

Data compares the market and each book both checks read, in order. A book
only one check read, for example while entries are paused, counts as a
timing difference. Captured recordings keep 20 levels on each side of a
book, so a deeper paper book counts as a data difference. Settlement covers the
market's provider status, lifecycle, result, settled time and settlement
value. It also covers the position's status, settled quantity, payout and
realized P&L. A lifecycle change counts there rather than under data. A
holding check paired with a filled one also counts there.

The first difference includes both sides where available, and it can be
an early timing difference. `first_divergence` gives the first index of
each category and `first_unknown` the first unmatched index, each null
when there is none. Divide each category count by `total`, the longer
sequence length.
Data, timing, gate or decision, fill, cost and settlement can overlap.
Unmatched includes a different pack revision, provider, event, market or
native token mapping, a decision stored under a different request ID,
extra checks and incomplete evidence, such as older paper checks or input
a check could not hash. An unchanged ending balance cannot hide a
reordered decision.

Add `"rerun_index":1` inside `comparison` to rebuild the first two checks
in an isolated temporary account and return only index 1 and its balance.
The entire recording and scenario are validated before simulation. The
engine sees only one observation at a time and stops at that index.

### See why a paper run waits

In **Prediction paper runs**, open **Why is the paper run waiting?**. It
replays one of two made-up examples, one for Kalshi and one for Polymarket.
They are not market data, and their result is not market performance.

Each example starts with 100 in paper cash (USD for Kalshi, pUSD for
Polymarket). Its forecast gives YES a 90% chance. It asks for five YES
contracts at 0.50 each.

1. **Replay the repeated book.** The second check returns a book with the
   same timestamp. The decision waits and no cash is spent.
2. **Replay a later book.** This book was recorded two seconds after the
   decision. It still offers enough size at the limit, so all five
   contracts fill. The guide shows the remaining cash and fees. The
   position stays open and its settlement is unknown.

Both steps send the bundled examples to the local replay route, which uses
a temporary account. No provider is contacted. No saved run, schedule or
paper balance changes.

A contract's paper setup offers the example for that contract's venue only,
above the setup fields: **Try a made-up Kalshi example first** or **Try a
made-up Polymarket example first**. Try it before you enter a forecast or
import a pack. It has no venue choice and changes no field in the setup.

A waiting run card names the provider whose newer book it needs. It shows
the estimated next check, or says the time is unknown. The estimate depends
on the scheduler, busy providers and the run rotation.

A waiting decision is kept for up to 60 seconds. A check in that time can
fill it only from a book observed after the decision. On the hourly
schedule it lapses before the next check, so that check makes a new
decision from fresh quotes. An observation worker can check sooner. A
later book can still have worse prices or too little depth.

An entry freeze drops a waiting decision for good. The decision cannot
fill, even after a release. While the freeze lasts, checks make no entry.
If the freeze was engaged and released since the decision, the next check
makes no entry, and a check after that can decide again. If the card
cannot read the freeze status, it says it cannot tell whether the entry
can fill.

### Read a run's first fill

Once a run fills, its card explains the first order that filled from that
order's own paper receipt. Amounts are in USD on Kalshi and pUSD on
Polymarket.

- **First fill** gives the YES or NO contracts bought, with the size asked
  for when fewer filled, their cost and fees, and how many seconds later
  than the decision the venue stamped the book that filled them.
- **Why it bought** gives the minimum edge after fees in the run's saved
  strategy. While the check that filled the order is still the run's last
  decision, it adds the decision's estimated edge. That decision can come
  from an earlier check that kept it waiting. A later check replaces the
  last decision, so the estimate no longer shows. The estimate is recorded
  at 8 decimal places: when the minimum is 0 and the estimate rounds to 0,
  the card leaves it out.
- **Maximum loss** is the cost plus fees: what the purchase loses if its
  side pays nothing.

The gap between the decision and the book compares two clocks, so it is
not a measured delay. The decision's time comes from this computer. The
book's time comes from the venue: on Polymarket, the earlier of its two
outcome books' timestamps; on Kalshi, the response's date, in whole
seconds, or the time this computer received the response if that is
earlier. A paper order fills only from a book stamped later than its
decision.

The card adds the receipt's fills exactly and never uses a later quote. If
the sizes, fees, cash and times on the receipt do not agree, or it belongs
to another run, the card reads **First fill · unknown** and shows no
amounts. If another strategy revision made the order, as in some older
runs, or the last decision contradicts the order or the minimum edge,
**Why it bought** reads unknown. **Paper order receipts** still lists every saved amount.
See [ADR 0818](adr/0818-first-paper-decision.md).

## Stress a replay with queue and latency assumptions

**Simulate queue and latency** is off by default. Enable it to test the
same recorded events against competition for visible depth. Enter contracts
ahead from 0 to 1,000,000 (up to two decimal places) and an order latency
from 0 to 60,000 whole milliseconds. The authenticated replay API accepts
`"execution":{"queue_ahead":"9","latency_ms":1000}` alongside the strategy.

The strategy makes its decision against the original book. The matcher waits
for a strictly newer book whose timestamp is at least the chosen latency past
the intent. This can leave an order waiting when the recording ends, or until
the market closes. The default replay matches the first newer book. The
ledger still checks that book, with its market, time, fees and price grid,
and the receipt records its times. Depth that the book the order arrives at
no longer shows at the same price is removed. A level off the price grid
within the order's limit keeps its depth, because the ledger refuses an
order that reaches such a level either way. Competing orders then take the
chosen quantity from the best prices on the selected outcome. The market must
still be open and the forecast current when the order arrives. With 10
contracts at the limit, nine ahead and two requested, at most one fills
there. An order that the default replay fills can still be refused. For
example, competition can push it onto an off-grid level that the default
fill never reached. The assumptions never give a decision more contracts or
better prices than the default replay, and never let it pass a check that
the default replay fails. This holds for each decision, not the whole run.
A missed entry can lead to a cheaper later fill, and filling less can end
with more cash.

This is a sensitivity check. Public snapshots cannot establish actual queue
position, cancellation priority or arrival time. The evidence manifest
records the assumptions and `prediction-paper-queue-v1`. Disable the setting
to reproduce the default immediate-or-cancel simulation.

## Large local recordings

Use **Import recording** for UTF-8 v1 files with up to 10,000 observations
and 50 price levels on each side of each outcome. Less depth remains less
depth. Capture still keeps 20 levels, and paired simulation still accepts
20. The panel checks larger files when you preview or replay them, shows
100 decisions per page and keeps the selected file for comparison and reruns.

Allow free disk space for the uploaded file, a working copy of its
observations and a local simulated ledger. The working copy stores each
character outside printable ASCII as an escape. Text in other alphabets
takes two or three times its size there, and the copy can reach six times
the size of the file.

A large replay takes time. One import of a file with 10,000 observations
and 50 levels, whose strategy bought once and then held, took 73 seconds on
a shared machine. Keep the page open until it ends. If the page
closes, the connection drops or the workstation stops, the replay stops at
its next observation and its temporary files are removed. The workstation
runs one large import at a time. Another one is refused until the first
ends. A preview holds the same place.

The 2 MiB JSON API stays available. For larger recordings, use the same
authenticated session and CSRF header with
`POST /api/v1/prediction-replay/import`. Send a single UTF-8 JSON line
containing the replay options without `recording`, a newline, then the
original recording bytes. The line can use 64 KiB including its newline.
The complete body can use 256 MiB. A larger `Content-Length` is refused
before any of the body is read. Each observation is limited to 2,097,152
decoded characters. A byte order mark at the start of the recording is
ignored. Duplicate fields, truncated files, extra content or invalid depth
reject the whole request before the first check. An upload that sends
nothing for 60 seconds is refused with status 408. A second import while
one runs gets status 409. If the workstation stops during an upload or a
replay, the request gets status 503 with code `workstation_stopping`.

A replay still running 15 seconds after the whole file passed its checks
answers with status 200 at once. The body then receives a space every 15
seconds, so the request is never silent for longer, and ends with the same
result as the 2 MiB request. A replay that fails after that point ends the
body with an `error` object instead. It holds `code`, `message` and
`status`, the status the request would have had. Read the body to the end
and check for `error`, not only the status line. Refusals of the file
itself come before the first byte of the response and keep their own
status. So does a refusal by a locked forecast split.

Each replay starts a fresh, temporary account and checks every observation
in order, with the engine a paper run uses. Within one replay, that engine
keeps the account it last read from saved ledger entries and applies only
newer ones, so it does not rebuild the whole account at each check.
Decisions, cash and hashes stay the same. The copy is discarded with the
replay's temporary files when the replay ends or stops. A paper run never
uses it.

### Check a recording before replay

After **Import recording**, choose **Preview recording** for a file of any
size. A small file also shows an immediate summary from the browser. Treat
that summary as provisional. A larger file is not read in the browser, so
it shows only its name and size until you preview or replay it.

The preview sends the same recording text a replay sends and makes every
check a replay makes of the file: format, market, fees, depth up to 50
levels, capture times, Polymarket token IDs and duplicate fields, within the
import's limits on the body, each observation and their number. A small
file must be valid UTF-8. It reports the bytes received, the
declared source, provider and market, the first and last UTC times, gaps
over 60 seconds, how many observations have an order book and the
**Recording SHA-256**. It names no title, outcome or result. A single
observation can be previewed. A replay needs at least two. An order book
count cannot establish queue position or a fill.

After a preview, **Replay recording** sends the file again with that
digest. A file whose contents changed since the preview is refused before
any simulation. Formatting alone can change the byte count without
changing the digest. The preview cannot tell whether the file changed
before it was chosen. Paste a digest from independent earlier evidence into
**Expected recording SHA-256** for that. If it differs from the preview, the
panel refuses the replay. Clear the recording or import another file to
discard the preview.

The authenticated, CSRF-protected endpoint is
`POST /api/v1/prediction-replay/preview`. Send the recording file alone as
`application/octet-stream`, without a replay options line. The body can use
256 MiB, as an import can, and a larger `Content-Length` is refused with
status 413 before any of the body is read. An upload that sends nothing for
60 seconds gets status 408. A preview while another import or preview runs
gets status 409. A file the replay would refuse gets status 400 with code
`invalid_recording`. A preview answers only once its checks end, with status
200 and the summary, or with a refusal and its own status. If the client
leaves or the workstation stops, it stops at its next observation. The
workstation stopping gives status 503 with code `workstation_stopping`. A
preview calls no provider, starts no simulated ledger and saves nothing in
the workstation home.
