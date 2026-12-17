# Paper trading event contracts

Choose **Browse markets** on the welcome screen, **Browse prediction markets** in Workspace, or **Prediction markets** in the header. You can also use **More → Markets** or search for either provider with Ctrl+K (⌘K on Mac). No crypto strategy or exchange key is needed.

Choose **Kalshi** or **Polymarket**, open a contract, and inspect its question, resolution rules, close time and YES/NO quotes. The URL identifies both the provider and market, so a saved link reopens that contract.

## Search across pages

Type a question fragment, outcome, group or ID to preview the loaded page.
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

## Read the book

Each quote has a price per contract and a quantity. Buying consumes asks. Selling consumes bids. Kalshi's complementary YES and NO bids represent the two sides of a binary contract. Polymarket publishes a separate book for each outcome token. Krellbot checks the condition and token identities before using either book.

Check the timestamp alongside the source. A stale snapshot or an empty side offers no current executable price. The rules and resolution source describe how the provider will determine the payout. Only ordinary binary markets with supported payoff, quantity, price and fee rules can generate paper fills.

## Start and follow a run

1. On an eligible open contract, choose **Paper trade this market → Enter a forecast**. Enter an independent estimate of the probability of YES, its source, observation time and expiry. For example, enter `0.65` for a 65% chance. Use local time and set an expiry within 30 days of observation.
2. Set simulated capital, maximum order quantity and minimum edge per contract. Each run funds its strategy once. Its capital is also its maximum exposure to loss. A different run cannot spend that allocation.
3. Choose **Start paper run**. Expand **Prediction paper runs** under **Prediction markets** or **Run** to check it. A tick compares the estimate for each leg with the cost of buying at the displayed executable size, including estimated taker fees. A favorable comparison can create a limit intent. The local matcher needs fresh depth observed after the decision to simulate a fill. An empty, stale or insufficient book can leave the strategy waiting or produce a smaller fill.
4. Inspect the decision and the order receipt. They show which leg was chosen, the filled quantity, fees and cash movement. A run with an open position holds it for the result. Pausing or stopping entries leaves the position visible. A stopped run can still reconcile a result.
5. After the provider finalizes the outcome, check the position for its payout and realized P&L. Close time, news and the last trade do not establish a winner. Missing or conflicting evidence leaves the position pending or unresolved. A repeated observation cannot pay the same result twice.

The normal unfiltered scheduler tick checks up to two prediction runs per invocation, starting with the least recently checked. You can also check a run from the workstation. An expired forecast must be replaced by a new run before opening new exposure.

## Reuse a paper strategy

The workstation preserves each run's [version 2 strategy pack](pack-format.md#prediction-market-paper-packs).
Its revision is the SHA-256 of the complete pack serialized as UTF-8 JSON with sorted keys, ASCII escapes
and no optional whitespace. This includes the forecast input version and each individual risk cap.
The revision appears in decision and order receipts. Repeating an arm for the same revision preserves
its state, holdings and funding. Use a new pack ID for a changed strategy.

An authenticated client can post `{"pack": <pack object>}` to `/api/v1/prediction-paper/arm`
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
only. It does not authenticate the sender.

## Share a strategy or replay observations

A version 2 event-contract pack pins one provider and one immutable market ID. It carries the forecast, input version, timestamps, minimum edge, quantity limit and separate capital and loss limits. The tightest capital or loss limit caps the simulated account. Import the pack on its contract page, review it and explicitly arm it. The Run view exports the strategy that actually funded a run. Its SHA-256 identifies the version recorded on decisions and orders. [Prediction pack format](pack-format.md)

On the contract page, capture successive observations and download the recording. Import the recording to replay it locally. Use at least two observations with increasing timestamps. A fill requires sufficient executable depth in a later observation. A later final result can settle the simulated position. The report identifies the source, model versions, recording and strategy hashes, and gaps over 60 seconds. The replay uses a separate temporary ledger. It cannot change the cash in an armed run.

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

### Review two contracts for research

Read the full resolution rules on both venues. Record the exact wording and settlement source, the source time zone, the UTC millisecond cutoff, the side representing the proposition, the void policy and how settlement pays out. Include ID values from the two contracts. An unknown term blocks equivalence. Identical titles cannot establish it.

For the authenticated, CSRF-protected local POST to `/api/v1/research/rule-review`, provide a `contracts` object containing `kalshi` and `polymarket`. Each contains `market_id`, `rules`, `source`, `timezone`, `cutoff_ms`, `orientation` (yes or no), `void` and `settlement`. Send null for unavailable terms. A preview returns the text and hashes, blocked fields, decision and pair digest without saving.

After reviewing both sides, submit the same object with top-level `sha256` and `decision` of `approve` or `reject`. Even exact terms need approval. A rejection revokes a prior approval. The decision applies to the submitted snapshot only and never enables orders or verifies future rule changes.

### Entry freeze

A workstation freeze blocks arming, resuming and buying on Kalshi and Polymarket.
The local API returns HTTP 409 with code `kill_switch_engaged` for an arm or
resume attempt. Checks can still read resolutions and settle existing positions.
A signal saved before a freeze is invalid even after release and restart. A check
that loses the race after reserving cash cancels the order and releases the
reservation without filling it. Fills committed earlier stand.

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
| Ordered decisions | Replay response's events array in recorded order |
| Cash ledger | Final isolated account, including positions, orders, fees and funding |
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

### Simulate two legs independently

After approving the two exact snapshots, use the local authenticated POST `/api/v1/research/paired-simulation` with `contracts` from that review, UTC millisecond `at_ms`, decimal-string `quantity`, `kalshi_side` of `yes` or `no` and an `observations` object. Name both `kalshi` and `polymarket`. Each value is a captured frame, null for absent evidence, or a quote object with `quote` and `observed_ms`. The second side is the opposite of the first.

The study checks rules, close time, Polymarket source and native token identity. Kalshi settlement-source review relies on the operator’s declaration. Each price level estimates a separate immediate purchase. Recorded size caps every fill. A quote never supplies size. Check **unmatched** even when both books filled something. Seven simulated contracts on one leg and two on the other would leave five unmatched on the first. USD and pUSD charges stay separate. No account, order or settlement is created.

Each new purchase must meet the venue’s order minimum. If you request five contracts and two fill, the remaining three cannot start another purchase at a minimum of five. The study keeps the first fill and its fee, shows the minimum on that leg and leaves three unmatched if the other leg filled all five. A remainder of exactly five can use the next price level.

### Shortlist related questions

The authenticated local POST `/api/v1/research/candidates` accepts a UTC reference time `at_ms`, up to 16 `kalshi` items and 16 `polymarket` items, plus an `exclude` list of two-element arrays (Kalshi ticker followed by Polymarket ID). Each item has a `title`, its Q-03 `terms` and a captured `frame` or null. A shared vocabulary and matching numerical thresholds nominate pairs. The text comparison cannot confer equivalence.

Inspect orientation, shared words, blocked rule fields and the review digest. Local rejection removes the pair from subsequent scans. Recheck any updated terms. Quotes show the displayed ask, minimum order size, estimated fee and cost in each venue’s own settlement currency. They do not assume available size. Stale frames or unsupported fees stay unknown. Only the separate two-leg study evaluates recorded size.

### Compare two venues from the workstation

Open **Markets → Compare two venues** and try the synthetic example. You can also download its JSON format and substitute your own research snapshots. Keep prices, quantities and rate fields as decimal strings. Files stay on the local workstation. The file alone has no authority to approve a match.

Select a candidate, compare the verbatim rules, sources and cutoffs and inspect each indicative cost. Confirm only after checking both sets of terms, then **Approve exact terms** to make that decision locally. A mismatch or unknown field blocks approval. Rejection suppresses this exact pair and revokes any previous decision. Rejection does not change any order.

Compare the recorded YES labels, event identifiers, Polymarket condition
and the separate YES and NO asset IDs before consenting. A changed
condition, swapped outcomes or revised label needs a fresh local decision.
A later book for the same contracts can use that decision. Its available
quantities, fees and unmatched amounts are checked again.

The workstation sends `X-Krellbot-Pair-Review: native-pair/v2` to the
`candidates`, `rule-review` and `paired-simulation` routes under
`/api/v1/research/native-v2/`. Review includes both observations and the
comparison time. Simulation includes the exact approval `sha256`. The
original routes under `/api/v1/research/` cover declarations only. Their
`review_scope` is `declarations_only` and cannot authorize a native study.

Select the Kalshi side and enter the number of contracts per leg. **Simulate pair** computes independent recorded fills. The synthetic five-contract example has three matched and two unmatched on Polymarket. Changing size or direction clears the previous result. The study does not fund either side or imply that two prices were executable together.

**No opposing asks** means neither direction has two usable prices. The
shortlist keeps a local review of the rules separate from the missing
quote pair. A reviewed simulation can still show one-sided exposure.
Kalshi requires USD and Polymarket requires pUSD. A recording with a
different or absent currency cannot supply a quote or fill for that leg.
Both unmatched amounts must agree with the recorded fills before the
workstation displays the result.

Each venue's market update, book timestamp, capture and comparison time
must all fall within its trading hours. Opening counts and closing does
not. A book from before opening can still be recent. In that case the
shortlist withholds the quote and shows `unverified_frame`. Supply a
snapshot from the open session before approving the pair. A study using
an earlier approval reports the affected leg as `ineligible` and keeps
the other venue's simulated fill unmatched.

Kalshi fee terms must cover the comparison time as well as the capture.
A waiver can expire or a known fee change can take effect while a book
is still fresh. At that instant the ask may remain visible, but the fee
and cost are unknown. The simulated Kalshi leg remains unfilled and any
other fill stays unmatched. Supply a new fee observation before trying
a later comparison. The settlement review remains separate.
