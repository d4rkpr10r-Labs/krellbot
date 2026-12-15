# Paper trading

Krellbot simulates orders and balances locally. No exchange key, deposit
or license is needed for a free starter. Online checks read public market
data. Recorded fills depend on the simulator’s assumptions.

This guide covers spot crypto packs. For Kalshi or Polymarket, choose
**Prediction markets** and follow the [event contract guide](prediction-markets.md).
Each forecast uses its own simulated allocation.

When a new start would replace a running revision, keyboard focus moves
to the comparison heading as the question opens. Review the changes
before confirming or cancel to leave the current run alone.

## Choose a paper account

Scheduled spot strategies in Run use a shared venue wallet. For grid, basket or
margin plans, open the validated revision in Strategies and choose
[Forward paper account](forward-paper.md). For maker quotes, select a venue and pair
under Run → Spot order books → Record watched pairs and open **Forward quotes**.
These accounts use separate simulated balances. They require a manual check for each
observation, including while closing. The Paper risk dashboard reports holdings,
marks and loss policy by pool. Replay starts a separate simulation.

## Check a paper market

The Run picker uses the same coverage list as the local paper service.
Coverage applies to the exact exchange, instrument and candle interval.
A listed public source means Krellbot can request those candles. Automatic
checks also need a working scheduler. A file-only market uses a local CSV.
An unlisted combination has no verified coverage.

The authenticated local read `GET /api/v1/paper/capabilities` separates
that list from the scheduler state and the most recent recorded checks.
A check records an attempt. It does not guarantee a price or a fill. An
absent check means the check time is unknown. The paper fee is the taker
estimate on each side, without a fee-token discount. Slippage is separate.
The history fetch flag refers to the Research download form.

Kalshi and Polymarket identify each binary contract by provider and market
ID. The workstation reads public book snapshots and estimates taker fees
from the applicable schedule. Missing fee evidence blocks new entries.
The standard hourly scheduler checks up to two eligible event runs per
invocation. Predictions in offline mode get no scheduled quote checks.

## Arm a pack in paper mode

```
krellbot arm tests/fixtures/packs/sma_cross.json \
    --venue kraken \
    --mode paper \
    --paper-balance 1000
```

The arm step records the pack path, the sha256 of its bytes, the venue,
the pair, the cap from the pack's `risk.max_account_pct`, and the starting
cash. It refuses if the cap cannot meet the pair minimum. It never places
an order.

A second pack on the same venue+pair is refused — only one armed pack
per (venue, pair).

## Run a tick

```
krellbot tick --venue kraken \
    --offline-candles tests/fixtures/candles/kraken_SUIUSD_1h_sample.csv
```

The scheduler reads public, venue-native candles and instrument rules for the markets in the [exchange coverage table](milestones/M45.md#coverage-by-market). The same table lists the exact market symbol for each pack. Orders and balances are simulated locally. Other registered paper venues can run using an offline candle CSV.

The first-run wizard can save a BTC/USD strategy for Kraken (`XXBTZUSD`)
or Coinbase (`BTC-USD`). It shows the exchange, market, one-hour timeframe,
and simulated USD starting balance before the run is armed. Existing saved
SUI/USD strategies remain available. The Run form indicates whether the
selected market has scheduled candles, needs offline replay, or has not yet
been verified. The BTC paper markets in the exchange table support 1h, 4h and 1d. Gate, OKX, Bybit and KuCoin also cover ETH and SOL against USDT on those intervals.
Kraken ETH/USD (`ETHUSD`) and Coinbase ETH/USD (`ETH-USD`) have fixture
coverage at 1h, including public response parsing, instrument minimums and
increments, the venue fee model, simulated fills, and metadata refusals.

The paper acceptance suite exercises one spot market per registered venue
using pinned candles and instrument rules. For each market it validates and
arms a strategy, checks the simulated fill and balance in the workstation,
and confirms that the release refuses live arming and live ticks.

| Tested pair | Venues |
| --- | --- |
| `XXBTZUSD` (BTC/USD) | Kraken |
| `BTC-USD` | Coinbase |
| `BTCUSDT` | Binance, Bybit, Ourbit, Toobit, XT, MEXC, Bitget, HTX, BTCC |
| `BTC-USDT` | Gate, Pionex, OKX, KuCoin, Deepcoin, LBank, Crypto.com |

The tick engine:

1. Acquires `<home>/run/<venue>.lock`. If another tick is already running,
   prints `another tick running` and exits 0.
2. Loads the license cache and the armed-pack config.
3. Snapshots the paper venue.
4. For each armed pack on that venue: if the pack owns base on the pair
   and no stop is resting on the pair, place a stop. If placing the stop
   fails, market-exit the owned qty in the same tick.
5. Acts on the latest closed bar. Missed bars are coalesced by replaying
   every candle into `evaluate.run`, so indicator state includes them.
6. Entry when `Target.long`, owned qty is 0, entries are allowed, and the
   sized qty meets `ordermin` and `costmin`.
7. Exit only when the evaluator says `exit` and the pack owns qty. A flat or warmup bar does not sell.
8. While long and already in, calls `raise_stop` only if the new stop is
   strictly above the resting stop.
9. Journals one `kind=tick` record per pack per bar.
10. If entries are blocked by the license gate, prints
    `License lapsed or unreachable: entries off, exits on`.

### When a public request spans a candle close

The price in a forming candle can change until the exchange confirms
the close. If a scheduled signal read crosses an interval boundary, a
bar closes or expires during the read, or the clock moves backward,
the scheduler records `fetch_error` with `CandleIntervalChanged` in
the journal. `UnknownCandleTimeframe` means it could not establish the
pack interval. The check makes no strategy decision for that bar. Wait
for the next scheduled check or start a fresh check. The new observation
must still pass the exchange's confirmation and freshness checks.

## Stop, pause, Stop paper run and the kill switch

This is what the engine does today.

- **Protective stop.** An entry rests a stop computed from the signal bar's
  close. The signal bar is the latest closed bar, the one on which the entry
  condition fired. A `pct` stop is `close * (1 - pct/100)` and an `atr` stop
  is `close - mult * ATR(len)` on that bar. The fill price is not used. On later
  bars the stop is only raised, never lowered. While the entry condition
  still holds and the exit condition does not, the tick recomputes it from
  that bar's close and calls `raise_stop` when the new price is strictly
  above the resting stop. On a flat bar the stop stays where it is.
- **Missing stop.** If the pack owns base and no stop rests on the pair, the
  tick re-places one with the pack's own stop rule on the latest closed bars
  (`run._stop_price`). A `pct` stop uses `close * (1 - pct/100)`. An `atr`
  stop uses the entry rule, `close - mult * ATR(len)`, and is never placed
  below the stop recorded at entry (the committed entry intent's `stop` in
  `ops.sqlite`). If the rule gives no price (too few candles, a rule the
  engine cannot read), the tick re-places the stop recorded at entry, or
  places no stop when none was recorded. It journals
  `stop_price_unavailable` and Operations raises a critical alert. If
  placing the stop fails, the tick market-exits the owned qty.
- **Pause new buys** sets `entries_paused`. It stops new entries only.
  Exits, stop repair and `raise_stop` keep running.
- **Changed strategy file.** When a numbered paper run starts, the workstation
  keeps a local copy of the checked rules. Removing or replacing its active
  file holds purchases. Operations → Journal says which rules remain
  available. The journal records `paper_rules` as
  `pinned_exits_only` when the verified copy can still supply the candle
  interval, timed exits and protective raises. If the resting stop also
  disappears, repair uses the entry record and raises the critical
  `stop_price_unavailable` alert described above. A later check can raise
  the restored stop. Restore the original strategy bytes to make
  the next eligible entry possible. Any pause or freeze still applies.
  If neither copy matches, automatic strategy exits cannot be verified.
  An offline check records `unavailable`. An online check without a trusted
  interval cannot fetch candles. Restore the original file before relying on
  the strategy to manage exits.
- **Stop paper run** ends new buys. The default keeps managed exits.
  The run leaves the active list. With a position, its pinned strategy
  continues to check exits, repair its stop and raise it on paper ticks
  until flat. Keep the scheduler running or supply fresh candles manually.
  A stopped computer cannot check exits. For an immediate sale, choose
  **Close position**, confirm the pair and stop the run after the sale.
  If the sale is refused, the existing run stays in place.
  Starting another revision of the same strategy transfers management to
  that revision. A different strategy cannot take a held position.
  Historical records from earlier builds alone cannot confirm protection.
  A verified open scheduled position keeps its spent budget, original
  ceiling, first fill and completed profit targets when you start it again.
  A lower cap applies immediately. The new revision sets exit rules and
  intervals. After a partial profit sale, new buys stay off until flat
  even if you remove the targets. An earlier waiting buy is discarded.
  If the wallet and journal
  cannot confirm the open lot, check Operations for `schedule_unknown`,
  `holding_age_unknown` or `basis_unknown`. Existing protection, ordinary
  exit signals and manual close remain available.
- **Close position** (`positions.close`, the pair typed back) runs the
  tick's exit now, under the venue's tick lock, without waiting for a bar.
  It cancels the pair's stop, sells exactly the quantity the strategy owns
  (never other holdings of the same coin) and journals what the paper venue
  executed (reason `close`). It then holds new entries with
  `closed_by_operator_at` until you resume new buys, or stop the run and arm
  it again. It refuses, writing nothing, while ownership is ambiguous, an
  order on the venue is unresolved, a tick is running, or nothing is owned.
  It runs under the kill switch. On live it is settled from the venue's
  record (see [live.md](live.md#close-position)).
- **Kill switch, paper.** New paper arms are refused with
  `kill_switch_engaged`. Every paper tick suppresses entries and journals
  `kill_switch: true`, while exits, stop repair and `raise_stop` run.
- **Kill switch, live.** A live tick does what a paper tick does: it sends
  no new entry and journals `kill_switch: true`, while exits, stop repair,
  `raise_stop` and reconcile run. The tick still needs
  `KRELLBOT_ENABLE_LIVE=1` and an operator grant. Live arms, promotion and
  live preflight are refused with `kill_switch_engaged`. After a home
  restore, the restore fence sends nothing at all until you release the
  kill switch. This release is paper-only, so `check_live_tick` refuses a
  live tick before it reaches the kill switch, with
  `live_disabled_paper_only_release`.

## Costs

| Venue    | Taker fee | Slippage |
| -------- | --------- | -------- |
| Kraken   | 40 bps    | 5 bps    |
| Coinbase | 120 bps   | 5 bps    |

A market entry fills at `pricing_close * (1 + buy_slip)`. A market exit
fills at `pricing_close * (1 - sell_slip)`. When the candle reader still
includes the in-progress bar, `pricing_close` is that forming close (not
only the last closed close); otherwise it is the latest closed close. A
stop fill lands at `min(stop, open) * (1 - sell_slip)` before any signal
fill on the same bar. Strategy evaluation still acts on closed bars only.

Protective stops can act on an observed low while a candle is still forming.
If a read spans a close, the wallet remembers only candles already closed
at both ends of the read as fully checked. When placing or repairing a
stop, it also leaves any close after activation eligible for inspection.
A later observation can still
trigger the stop on a newly reported lower low, even after a restart. If
the response includes both the provisional low and the next candle's low,
the wallet checks them in time order and fills a resting stop only once.

### Reading a paper tick

The forward paper ledger shows **Bar close v1**, the pack timeframe and
the pricing assumptions on newly recorded ticks. The model describes a
pricing rule even when no order filled. **Executable size unknown** means
bars cannot tell you whether the simulated quantity was available at that
price. The monthly model evidence is stored separately under
`$KRELLBOT_HOME/paper-fill-models/`. The original journal and daily-loss
cash-flow keys stay unchanged. Missing or mismatched declarations show
an unknown model, including on older ticks.
Compare the [backtest fill rules](backtest.md#fill-rules) before comparing
the two sets of fills.

## State file

The paper venue's state lives at
`$KRELLBOT_HOME/run/paper-<venue>.json` and is written via
`paths.atomic_write`. A crash mid-write leaves the previous file intact
and never leaves a stray `.tmp` sibling.

Each tick checks the directories for its locks, wallet, observed prices
and fill model evidence. Missing directories are created as needed.
Existing directories still require the same locks and durable writes.
See [ADR 1171](adr/1171-paper-parent-directories.md).

```
{
  "venue": "kraken",
  "balances": {"USD": "...", "SUI": "..."},
  "open_orders": [
    {"coid": "...", "pair": "SUIUSD", "side": "sell",
     "qty": "...", "stop_price": "..."}
  ],
  "recent_fills": [
    {"coid": "...", "pair": "SUIUSD", "side": "buy",
     "qty": "...", "price": "...", "ts_ms": 0}
  ]
}
```

## Kraken validate-only

Paper ticks use public market data or a local replay. They simulate fills
without reading exchange credentials or calling a private exchange API.
The separate Kraken validate-only smoke in [the live qualification
milestone](milestones/M10.md#owner-gates) checks a signed request with
`validate=true` without submitting an order.

## Inspect

```
krellbot status [--venue kraken]
krellbot journal --tail 10
```

`status` prints one row per armed pack:
`pack_id pack_version venue pair cap stop mode requires_license`.

`journal` prints the most recent N journal records (newest last). Each
record has the canonical keys: `ts`, `kind`, `venue`, `pack`, `bar_ts`,
`detail`.

In **Run** under Advanced, switching to another paper market starts its
chart request as soon as the confirmed run appears. The chart area shows
“Reading paper chart…” while it loads. A late response for the previous
market cannot replace the selected market's simulated P&L or position.

## Disarm

```
krellbot disarm --venue kraken --pair SUIUSD
```

Disarm removes the armed record. The paper state file is left on disk
until you delete it manually.

## Raise the stop

```
krellbot stop --venue kraken --pair SUIUSD --price 12.50
```

Raises the resting stop on the armed pack. The new stop must be strictly
above the current stop — the engine never lowers a stop.

## What this phase does NOT do

- Does not place a real order. Paper only.
- Does not require a license for fixture or community packs.
- Does not lower a stop.
- Does not sell more base than this pack's journal says it filled.

### Reading the current pause state

On Run, an immediately available market status takes precedence over the fleet summary. A paused run therefore opens with **Paused** even when the earlier list still says **On**. When the status read is pending, the list can provide context. The pause control remains disabled until the current run can be confirmed.

## Paper exposure by capital pool

Open **Run → Advanced → Paper risk dashboard** to compare available
cash and the cost of open holdings. Refresh pools after a check or settlement.
A spot venue shares one wallet across runs. USD and USDT on that wallet have
separate rows. Each prediction run has a separate allocation. Kalshi uses USD
and Polymarket uses pUSD. Even two USD allocations remain separate.

Open cost is the original cost of the remaining quantity before fees. A closed
position contributes no open cost. An event order can reserve cash before a
fill. Its reservation reduces available cash only in the order's allocation.
Unknown holdings stay unknown. A mismatch means recorded cash or holdings
disagree with ledger evidence. Review the affected pool before relying on it.
The authenticated local read is `GET /api/v1/paper/exposure`. It reports any
unavailable source independently. No conversion rate or current price is implied.

## Event family limits

A family includes all contracts under one provider event. Both outcomes and every paper run share its allowance. Link related events explicitly, including events on different venues. This describes exposure without assuming identical settlement rules.

Read `GET /api/v1/paper/family-risk` in the local session. The response contains native families, policy revision, limits and one usage row per limit in request order. To replace the policy, send the current revision and the full list to `PUT /api/v1/paper/family-risk` with the workstation session, loopback origin and CSRF header. For example, an initial policy can limit two related events to one open market across both venues.

```json
{
  "revision": 0,
  "limits": [{
    "events": ["kalshi:KXTEST-26DEC", "polymarket:12345"],
    "max_loss": {"USD": "12.50", "pUSD": "10"},
    "max_markets": 1
  }]
}
```

Use the exact Kalshi event ticker or Polymarket event ID. A single event sets its own limit. Include exactly the currencies of the selected events. Up to 64 groups of 32 events fit within a 64 KiB request. Loss limits are nonnegative fixed-point strings. Open market counts range from 0 to 10,000. All matching groups apply. An empty list clears the policy. A stale revision returns 409. Read the current limits before retrying.

Loss usage includes open cost, fees, losses realized per contract and owner, and worst-case pending purchase cost including fees. Selling or settling releases open cost. Realized losses and fees still consume allowance. An order above a cap is refused or cancelled before a simulated fill. Exits and settlement continue. Unknown units mean identity or settlement evidence is missing. Refresh the affected run with a new observation before relying on that limit.

## Entry freeze generation

The authenticated local read at `GET /api/v1/operations/entry-freeze` reports
`schema_version`, `generation` and `engaged`. It omits the operator's reason.
The generation starts at zero. It advances on every freeze and on release
of an engaged freeze. A malformed generation reports `null` and holds
entries. A snapshot is informational. For an entry writer the gate must
still be clear at the same generation when the transaction commits.
See [ADR 0031](adr/0031-entry-freeze-generation.md).

An entry freeze also prevents the direct paper arm command, a resume from
Operations, and entry requests from MCP clients and Krell. A Krell confirmation
for an arm or resume made before a freeze needs a fresh request after release.
The scheduler still visits armed packs. It discards a signal if the generation
changed before the local paper purchase, even when the freeze was released
during that tick. Protective stops, exits, manual close, reconciliation,
prediction settlement and isolated research continue.

When switching markets, the position chart starts the new read as soon as it displays the market’s loading state. Old responses cannot replace the new chart. A delayed read leaves the market visible with a loading message.

### Stops and a pending installment

A pause or stop accepted before the next paper purchase commits holds that purchase. Look for a skipped installment marked paused. Its budget remains unspent. The existing protective sale can still run. This applies to both locally armed and signed alert strategies.

Hyperliquid and HollaEx paper positions support the same choice between keeping managed exits and closing with a typed pair. Close uses the public candle source of the selected venue and the strategy's managed quantity. Residual base dust remains in the local wallet.

### Public wallets in the risk dashboard

Hyperliquid spot uses a separate USDC pool. HollaEx spot uses USDT. Its public tier sets the simulated fee, charged in BTC on buys and USDT on sells. The screen explains the fee basis before the public read. The ledger accounts for the BTC charge and any remaining dust when a managed exit sells less than the total wallet balance.

The risk dashboard includes these paper wallets even after removal of a run. A loss limit uses only observations within its configured age. An expired bar with a residual holding makes that value stale and blocks new entries when the loss policy applies. Existing exits continue. Operations shows scheduled checks for the supported public instruments.
