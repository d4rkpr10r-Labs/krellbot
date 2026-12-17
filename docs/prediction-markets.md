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

## Read the timing estimate

A quote’s age starts at its book observation. A run’s last check is when
the workstation finished checking, even if that check failed. When a
decision has no book timestamp, its age stays unknown.

**Prediction paper runs** estimates each run’s next turn from the current
schedule and queue. For example, six eligible runs across both providers
share two checks per hour. The first two get the next slot, the next two
get the following hour, and a full rotation takes three hours. Paused or
stopped runs with a position or reservation still use slots. The order can
change after a manual check, a new run or a busy provider. Refresh the runs
after a slot passes to see what actually happened.

One check can request two books. An entry requires a fresh observation
later than the decision and before the forecast expires. If a retained
signal ages past its limit, the simulator requires a new decision. Even
when time remains, the contract may close first or lack executable depth.
An open setup with a known close rechecks the local schedule when the
earliest slot passes. It does not order or fetch new quotes.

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

The workstation polls public REST endpoints. It supports ordinary binary markets, and its paper matcher simulates immediate-or-cancel orders. Scalar payouts, combination markets, resting orders and funded exchange execution are outside this workflow. Historical trade prices and candles cannot reconstruct historical executable depth.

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

### Save contracts across pages

Choose **Watch** beside a Kalshi or Polymarket search result. **Open watchlist** brings back both providers after a restart. The two counts describe the saved contracts in this workstation home. A title and save time are bookmarks only. Select the contract to check its current rules, quote time and available depth. A missing book remains unknown. **Remove** forgets the bookmark without stopping or changing a paper run.

### Entry freeze

A workstation freeze blocks arming, resuming and buying on Kalshi and Polymarket.
The local API returns HTTP 409 with code `kill_switch_engaged` for an arm or
resume attempt. Checks can still read resolutions and settle existing positions.
A signal saved before a freeze is invalid even after release and restart. A check
that loses the race after reserving cash cancels the order and releases the
reservation without filling it. Fills committed earlier stand.

### Record a forecast before testing it

A new paper run registers its first prediction for that contract at the resolution horizon, even if it never buys. A new strategy name, update or retry cannot replace it. The workstation also accepts research declarations without arming. Use the authenticated session and CSRF header to POST to `/api/v1/prediction-forecasts`. Include provider, market_id, horizon, source, input_version, probability_yes as a decimal string, as_of_ms and expires_at_ms. For an explicit skip send a null probability and a short lowercase skip_reason such as `insufficient_history`. A reply of `registered: false` preserves the earlier record.

Horizons are `resolution`, `1h`, `24h` and `7d`. The last three require at least that much time between registration and cutoff. GET the same path to inspect pending, skipped and resolved records. POST only provider and market_id to `/api/v1/prediction-forecasts/observe` to check the public outcome. Missing results, conflicting outcomes, late declarations and voids have no binary target. The registry does not report trading returns.

### Freeze a forecast evaluation

The authenticated POST route `/api/v1/prediction-forecasts/split` takes `cutoff_ms` and a nonnegative `embargo_ms`. Use UTC milliseconds. Choose the boundary before inspecting results. The first valid split fixes the cohort in this home. Its response includes training rows, partition counts and a SHA-256 digest. Related events across providers stay together. Unsupported outcomes, missing groups and forecasts spanning the boundary are purged from scoring while remaining in the registry.

Keep the digest. Submitting `{"reveal":"<digest>"}` to this route opens that exact test set permanently. This ends fitting against the locked study. Reopening a reveal returns the same snapshot. New declarations and policy edits cannot silently change the old test set.

### Capture watched observations

From an authenticated workstation session, POST a JSON object such as `{"kalshi":5,"polymarket":5}` to `/api/v1/prediction-watchlist/capture` with the session CSRF header. This makes a single pass over due contracts, even during an entry freeze. Omit a provider or set its budget to zero to leave it untouched. Each provider accepts up to ten **capture attempts** per pass. An attempt can require several public requests for terms, fees and depth. A failed read spends an attempt.

GET the same route to see each contract’s latest sequence, capture time, gap, rule digest, close and next due time. An empty history is unknown. A pass prioritizes the oldest due time and breaks ties by earlier close. The next observation is due after 15 seconds. The remaining count is due work beyond the budget. A gap is a missing observation. Never treat it as evidence of a fill or an unchanged book. The home-local archive is separate from paper orders. Reopening the workstation resumes the same sequence.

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

### Read forecast scores

GET `/api/v1/prediction-forecasts/scores` in the workstation session. Before reveal, only training scores and the size of the test set are available. The Brier score averages squared probability errors. Lower is better. Paired scores compare the same contracts with the recorded YES midpoint. Difference is midpoint error minus forecast error. Unmatched forecasts contribute to the overall forecast score only. No profit or simulated fill enters these statistics.

Ten equal-width calibration bins include probability 1 in the final bin. Spread buckets are at most two cents, over two through five cents, and over five cents for unit contracts. The 95% interval resamples event groups 1,000 times with seed 4703. With fewer than two groups uncertainty is unknown. Always check paired coverage.

## Compare paper checks with replay

Under **Replay this pack**, run an exact replay or a variant. Select
**Why different?** to open the earliest difference. Check the market, time,
pack hash and decision on both sides. A changed pack counts as unmatched
even if the trade looks identical. Choose any **Replay index** and use
**Rerun decision** to inspect that check and the simulated balance then.
Changing inputs clears the old comparison.

Send the saved pack and recording to the authenticated replay endpoint again
with the replay's `recording_sha256` and
`"comparison":{"scenario_sha256":"<scenario digest>"}`. The workstation
reads local paper checks for this pack ID in insertion order. It compares
each with the replay check at the same zero-based index. Timestamps are
compared exactly, including the end of each check and every book read.
A paper check can consume two books while a replay checks one recorded
observation. Differences describe evidence and cannot establish cause.

The first difference includes both sides where available. Divide each
category count by `total`, the longer sequence length. Data, timing, gate
or decision, fill, cost and settlement can overlap. Unmatched includes a
different pack revision, provider, event, market or native token mapping,
extra checks and incomplete evidence, including older paper checks. An
unchanged ending balance cannot hide a reordered decision.

Add `"rerun_index":1` inside `comparison` to rebuild the first two checks
in an isolated temporary account and return only index 1 and its balance.
The entire recording and scenario are validated before simulation. The
engine sees only one observation at a time and stops at that index.

## Stress a replay with queue and latency assumptions

**Simulate queue and latency** is off by default. Enable it to test the
same recorded events against competition for visible depth. Enter contracts
ahead from 0 to 1,000,000 (up to two decimal places) and an order latency
from 0 to 60,000 whole milliseconds. The authenticated replay API accepts
`"execution":{"queue_ahead":"9","latency_ms":1000}` alongside the strategy.

The strategy makes its decision against the original book. The matcher waits
for a strictly newer book whose timestamp is at least the chosen latency past
the intent. This can leave an order waiting when the recording ends. On the
first eligible book, competing orders consume the specified quantity from
the best prices first on the selected outcome. Existing price, fee, risk,
expiry and size rules still apply. With 10 contracts at the limit, nine
ahead and two requested, at most one fills there.

This is a sensitivity check. Public snapshots cannot establish actual queue
position, cancellation priority or arrival time. The evidence manifest
records the assumptions and `prediction-paper-queue-v1`. Disable the setting
to reproduce the default immediate-or-cancel simulation.

### Run continuous observation

Start `python -m krellbot.application.observation_scheduler --kalshi-reads 10 --polymarket-reads 10` in the intended workstation home. Use `--once` for one pass or press Ctrl+C to stop the foreground worker. No automatic installation occurs. Running the worker checks existing armed paper runs, including simulated entries if permitted. Freeze new entries to keep observing without new purchases. It also checks paused or stopped positions awaiting settlement. Offline mode makes no public reads.

Each pass tries two eligible runs and one due watch per provider, then waits one second. Limits apply independently to each provider’s public requests in a rolling second. Failures spend a slot. Repeated checks within a minute reuse the same trading key. The output lists checked runs, captures, gaps and due work still waiting. A zero count does not certify a current book. Manual reads and other processes can also consume provider capacity.

### Check observation age and provider delays

The worker’s `age` section counts watched markets, unknown books and the shortfall against the under-30-second target. Missing observations count toward the shortfall. A null p95 means that coverage is incomplete or the watchlist is empty. Age uses the older timestamp of the market and the book. After a rate limit, the worker waits for at least the provider’s retry delay. Repeated failures double the delay from one to 64 seconds. The pause survives restart. The next pass can still serve the other provider. A failed later book cannot justify a fill.

### Watch-only capture sessions

1. Save contracts with **Watch**. To record spot too, add Coinbase or Kraken pairs in **Record watched pairs**.
2. Open **Markets → Local book age · Continuous capture**. Choose a transport. REST is the default. **Compare** probes both sources and stores the REST book. **Auto** follows the measured choice below. Streaming follows the workstation’s existing optional Kalshi authentication settings.
3. Choose whether to include watched spot pairs. Select **Start continuous capture**. Each pass checks at most one due watch per venue. Zero observations can mean no watches are due. Refresh the local readings to check age, fallback counts and missing data. Existing watch activity alerts still apply.
4. Select **Stop capture** to change settings or finish. Closing the panel, leaving Markets or hiding the tab also stops new requests. Returning never restarts a session. Other tabs must wait until the active pass finishes and the session ends. If a stop request was lost, wait 30 idle seconds before trying again.

The watch session only collects observations. It cannot start or advance a paper run. The separate foreground command above can perform paper checks.

#### Session API

An authenticated POST to `/api/v1/observation-session` with `{"action":"start","mode":"rest","spot":false}` returns a temporary ticket. Choose `rest`, `stream`, `auto` or `compare`. Include spot only when you want to read watched Coinbase and Kraken pairs as well as saved Kalshi and Polymarket contracts. Each subsequent POST with `action` set to `step` and the same `ticket` runs a single bounded pass. Use `stop` to revoke it. The workstation session and CSRF checks apply to every call. Keep the ticket private.

An outstanding read can finish. Closing the tab stops further requests. A lost ticket expires after 30 idle seconds. The session does not advance paper accounts or install a service. The command-line worker has separate permissions to check paper accounts.

### Read local book age

Open **Markets → Local book age** and refresh after the observation worker
runs. The last 2,048 public book requests are grouped by provider, market
and native identity. Timestamps show the last request. Transport p95 stays
unknown when delivery is missing. This measures age at delivery, excluding
time until the next poll. Local receipt age omits upstream latency. Closed
contracts and failures before book lookup are outside this report.

REST remains the default. With `--book-mode compare` each due book also
probes streaming under the configured budgets and archives only the REST
result. A spot probe adds one subscription per budgeted watch. Missing readings count as unknown.
Use `--book-mode auto` to follow the displayed choice. Stream qualification
requires 30 fresh paired readings within one day and lower streaming p95.
The paired p95 columns use only the qualifying sample. A fallback resets
eligibility. [ADR 0410](adr/0410-local-observation-age.md) documents the scope.

### Stream and REST book evidence

The capture adapter accepts full Kalshi order book snapshots, paired Polymarket token book events, Coinbase snapshots and Kraken v2 books. It falls back once to the existing REST read for disconnects, stale data, wrong instruments, unreadable messages and incremental updates. A failed REST read stays a failure. No old book fills a gap. Counters distinguish completed stream reads, REST attempts and fallbacks.

Streams without a native book clock use local receipt time. Polymarket uses the older of its two native book times. These observations do not authorize any change to paper positions. An unknown, incomplete or tied transport comparison leaves REST selected.

### Public book subscriptions

The foreground observation worker accepts `--book-mode stream` for explicit, bounded full-book subscriptions. The usual spot and event budgets still apply. Each due watch gets its own subscription and closes after a complete snapshot. No delta is reused across checks. The worker reports cumulative successful stream reads, REST attempts and fallbacks under `transport`. Market identity, fees and contract metadata still come from the usual public reads. The offline setting suppresses all public subscriptions.

A refusal, disconnect or invalid message falls back to REST within the remaining provider budget. If the budget is exhausted the sample stays missing. Kalshi may require authentication for the websocket handshake. This public mode sends no credentials and falls back on refusal. An observed receipt time cannot establish upstream network delay. Existing paper checks use the ordinary providers independently.

An event subscription spends a public request slot before connection. A fallback read needs another available request. A spot budget counts due watches per venue, so a single watch can attempt one subscription and one REST request. It never retries a second time in the same pass.

#### Optional Kalshi stream authentication

The observation worker can use a separately provisioned market-data-only identity when the provider requires handshake authentication. Leave `KRELLBOT_KALSHI_BOOK_AUTH` unset for keyless operation. To opt in for streaming, the worker process must have the value `keyring` and access to the dedicated OS keyring service `krellbot:kalshi-book-read` with entries `id` (UUID) and `pem` (the RSA private key). Keep secret material out of pack files, shell arguments and environment values. Restrict the identity at the provider before enabling it. The application cannot infer or change account permissions.

The subscription uses the fixed Kalshi market data socket only. Authentication is never sent to another venue, REST, an order endpoint or a proxy. A failed attempt uses the public fallback when budget remains. Disable the opt-in to return to keyless subscriptions. The ordinary public REST mode has no keyring requirement.

### Alerts for watched markets

Save the contract, then select **Watchlist unusual activity** for the desired chat destination in Operations. The foreground observation worker compares the latest two consecutive public YES midpoints. An absolute change of at least ten percentage points can raise an alert. A longer move in Discovery need not qualify. A manual scan of an unsaved market, an offline example, missing depth, a gap or changed terms cannot establish the comparison. After saving a watch again, collect two fresh books.

The worker uses the existing opt-in notification settings. Each destination receives the occurrence at most once after successful delivery. Delivery attempts use the existing retry schedule. A busy sender leaves the alert available for the next pass. The local alert is visible for 24 hours. No additional market request or simulated order is needed.

Polymarket recordings keep separate copies of the contract and order-book identifiers even before saving a file. A change to either outcome token invalidates the comparison on the same capture path used for REST, streaming and fallback. The serialized evidence stays unchanged.

### Read foreground worker health

Open **Operations → Paper run health** while the optional observation command is running. The hourly scheduler has its own capacity, last checks and estimates. A separate line identifies the last single pass or continuous worker pass, its configured read budgets and any offline or failed result. A completed pass counts runs checked, captures, gaps and due work still waiting. The watched book age and under-30-second shortfall describe the evidence at that pass. Incomplete coverage leaves p95 unknown. If every watched book has an observation, the report checks the nearest-rank p95 against the number outside the target.

This report cannot establish whether the process is still running. It becomes stale after 30 seconds. Missing or invalid reports, including a time ahead of the workstation clock, show unknown. Opening Operations neither launches the worker nor refreshes its report.
