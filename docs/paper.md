# Paper trading

Krellbot simulates orders and balances locally. No exchange key, deposit
or license is needed for a free starter. Online checks read public market
data. Recorded fills depend on the simulator’s assumptions.

This guide covers spot crypto packs. For Kalshi or Polymarket, choose
**Prediction markets** and follow the [event contract guide](prediction-markets.md).
Each forecast uses its own simulated allocation.

## Paper accounts outside Run

Runs in Run share one simulated wallet for each spot venue, and a scheduled
1.1 plan runs there too. A grid, basket or margin plan never opens in Run. In
**Strategies**, replay it on one recording, which keeps nothing, or start a
[forward paper account](forward-paper.md) on its validated revision. For
two-sided quotes, **Spot order books** in Run's advanced view offers
[Replay two-sided quotes](maker-replay.md) and a
[maker account](forward-paper.md#maker-accounts). A forward or maker account
keeps its own simulated balance and moves only when you send the next closed
bar or choose **Step on the newest book**, also while it closes. The
[Paper risk dashboard](#paper-exposure-by-capital-pool) lists each one as its
own pool.

A paper exit requires a finite positive quantity within the available
base balance. The quantity must still be positive after rounding. A
refusal leaves the position and its resting stop in place. Check the
holdings before trying again. If the simulated exit price rounds to zero
after slippage, the wallet keeps the position and its stop. Check for a
usable price before trying again. If the wallet already records a sale
with the same exit ID on that market, it refuses the repeat even if the
Outbox lost the record. A later position and its stop stay in place.

A paper buy cannot reuse an ID from a closed order or a resting order
on another market. A past fill alone cannot confirm a new position or
stop. Repeating a buy after its attached stop fires reports zero new
units and no resting stop. Check the wallet and order history before
trying a new order.

A paper buy checks the protective stop before spending cash. If the
quantity or trigger rounds to zero, the buy is refused. A repair during
a metadata outage keeps the supplied positive, finite terms.

## Recover an unreadable paper wallet

When several runs have stops on one market, the wallet checks the first
stop first. A fill removes only that order. The wallet then checks the next
stop against the same bar. Each sale keeps its own fill ID and trigger.
Before selling, the wallet requires distinct order IDs and enough units
for all those stops.

If a venue's wallet contains broken JSON, an unreadable balance or damaged
resting stop terms, its check reports an incomplete result. A saved stop
needs a market and finite positive values for price and quantity. Only a
sell order can trigger a simulated sale. The check refuses a stop larger
than the base balance before rounding. It also stops before recording a
fill if rounding takes the quantity or price to zero.
Repair the wallet before relying on its stops. Other venues continue
their checks. Keep the damaged file and restore a known good copy for
that venue before checking again.
Deleting the file can start a new account without the old positions or stops.

The synthetic rehearsal uses a separate wallet. If it cannot be read, status
and commands return HTTP 503. A running rehearsal checks again on the next
timer interval after repair. No app restart is needed.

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

### When a paper entry is held

A paper tick holds a new entry, and records why, when the strategy's order
history in the Outbox cannot rule out buying a bar it bought already. Exits
and stop repair are never held this way.

- `entry_bar_already_seen`: the strategy's last entry on this venue and
  pair was decided on this bar, or on a later bar that opened once this one
  had closed, and this entry would get a different order ID: another version
  decides that bar again (after an apply, say), or the feed went backwards.
  The original order ID still goes through normal Outbox recovery, which
  never sends it twice. A bar of a coarser timeframe that opened before the
  last entry's bar and closes after it, as after a stop and a start from 1h
  to 4h, is a new decision; one that opens with that entry's bar is held.
- `obligations_unavailable`: the history cannot be read whole (below), or
  it holds a record this build could not have written: unreadable JSON, a
  repeated key, a blank venue or pair, or an entry without its strategy,
  version or bar. An order resolved in Operations or by a later check stays
  in the history with its bar. The tick also holds the entry while the
  paper wallet shows a buy on the pair, made since the bar being decided
  opened or at no known time (the wallet holds no time for it, or one
  that is not a JSON integer above 0), that the history does not
  attribute to a strategy and a bar, and whose exact order ID the
  journal does not name for the same strategy, venue, pair and paper
  mode. That match can span rearming. It does not prove a particular arm
  generation. A buy under the order ID this entry would get is not held
  while the Outbox holds that ID, because the Outbox never sends it
  again. If a tick record was lost, the same version can recover a
  missing position from one matching buy while the wallet still holds
  its lot. A later sale on that market blocks this recovery even if
  unrelated units remain in the wallet.

Builds before v0.9.9 committed orders without their strategy, version and
bar (an order from v0.9.7 names only its kind, quantity, stop and pair;
one from v0.9.5 names no mode or venue either), and builds before the
Outbox left paper buys that no order names. That history holds nothing by
itself: a run started since applies revisions and buys next to it. A buy
it made is checked as above, so it holds an entry only while it may be a
buy of the bar being decided. Apply refuses with `obligations_unavailable`
while the paper wallet holds a buy the run made since it started, through
earlier applies, or one made at no known time, that neither the history
nor the journal shows. A stop and a start begins a new run.

Apply and the tick check at most 32,768 Outbox and resolution records plus
one overflow check, with a 64 KiB limit per payload and an 8 MiB total
payload budget. The budget covers paper orders on the same venue and pair,
including other packs there, plus resolutions for pending orders and
records of uncertain scope. Audit traffic, live orders and orders known
to belong to another venue or pair do not consume the budget.
Conflicting order scope keys hold entries, even if one value names
a different market. If order history exceeds the limits, both checks
refuse to rely on a partial history. A round trip adds a record for its
entry and one for an exit sell (a filled stop adds none). A record takes
about 220 to 310 bytes, more with a longer pack ID, pair or price. Once
records average more than 256 bytes, the 8 MiB budget runs out before
the record limit, so a venue and pair reach the limit after between
about 14,000 and 16,384 round trips across all strategies there. A
12-character pack ID on `SUIUSD` reaches the record limit first, at
16,384; a 32-character pack ID on a 20-character pair runs out of budget
after about 15,200. From then on, new paper entries there, and Apply for
runs there, stay held with `obligations_unavailable`. Krellbot deletes
no order records, and deleting them by hand can erase evidence needed
for recovery. To go on paper trading past the limit, run the strategy on
another venue or pair, or start paper runs in a new, empty data home
(`KRELLBOT_HOME`) and keep this one as it is.

The order indexes in `ops.sqlite` use SQLite's JSON functions, and every
build that writes there keeps them up, an earlier build after a rollback
included ([Upgrades](getting-started.md#upgrades)). Such writes were
verified with SQLite 3.45.1, 3.46.1 and 3.53.1. A runtime without the JSON
functions is untested and may fail to write. Keep a backup of the home
before upgrading.

### When a price read spans a candle close

A scheduled check reads each market's recent candles. It uses the candle
that is still forming only for prices, because its close can change until
the exchange settles it. A candle can close while that read is under way.
The strategy decides only on candles that had closed when the read began,
going by the earlier of the computer clock's readings just before and just
after the read. A candle that closed during the read is left to the next
check, and the check prints
`<venue> <pair>: skipped a candle that closed during the price read; the next check uses it unless a newer candle has closed by then`.
Each check decides only on the newest closed candle. So the next check
decides on the skipped candle's final close if it runs before the following
candle closes; if it runs later, it decides on that newer candle and the
skipped one is never decided.
Nothing is refused: stops, exits and Close position work as usual. If the
pack's timeframe cannot be read, the check records `fetch_error` with
`UnknownCandleTimeframe` for that market, as for any failed read
([ADR 0721](adr/0721-paper-candle-boundaries.md)). A paper run whose
strategy file can't be read uses the timeframe of the copy kept when it
started, and with no matching copy reads no candles at all (**Strategy
file can't be read**, below).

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
- **Strategy file can't be read.** Starting a paper run keeps a copy of the
  exact strategy it checked, under `run/managed-exits/`; a run started
  before copies were kept, or whose copy was damaged, gets one at its next
  check while its file is unchanged. If the strategy file is later deleted,
  or replaced by something Krellbot can't read (not a file, not JSON, cut
  short, over 1 MiB, not a JSON object), the run keeps managing its position from that
  copy: the stop, the strategy's exit, the holding time, profit sales and
  the trail run as started, and candles are read at the strategy's own
  timeframe, for **Close position** too. An edit made to the file before it
  was lost stops applying, so the started rules can sell at once or move a
  trailing stop. New buys are held (`strategy_file_unreadable`, recorded on
  each bar the copy decides and raised in Operations once per loss of the
  file) until the file can be read again: put it back, or stop and start
  the run, which is the way after a home move or restore.
  One bad read on a bar that buys, such as one taken while the file is being
  saved, costs that bar's buy. A file holding any JSON object is followed,
  as before. If the copy can't be read or no longer matches either, nothing is
  guessed: no candles are read for the run, online or offline, so Krellbot
  can't check its stop until the file is back. A limit buy that was waiting
  is left alone meanwhile: a check the copy decides cancels it, and if the
  file comes back first, it waits on from the next bar read, so a bar that
  crossed its price meanwhile doesn't fill it. New buys stay held
  (`strategy_rules_unavailable`), every check records it, Operations raises
  it once while it lasts, the exchange's other runs are checked as usual,
  and **Close position** sends nothing and says why. Put the original file
  back at the path the run was started from: after a home move too, that
  is the only way such a run recovers.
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
- **Close position** (`positions.close`, the pair typed back) runs the
  tick's exit now, under the venue's tick lock, without waiting for a bar.
  Like a strategy exit, it removes only this run's stops in the same
  wallet write as the sale. If pricing fails, protection stays in place.
  A sale that would leave another run's stop underfunded is refused.
  It sells only the strategy's quantity and journals what the paper venue
  executed (reason `close`). It then holds new entries with
  `closed_by_operator_at` until you resume new buys, or stop the run and arm
  it again. Before it answers, it runs the tick's
  [paper loss check](global-paper-loss.md) on the latest closed candle it
  read, so a sale that reaches a loss limit freezes new entries at once, as
  does loss evidence that is stale or cannot be read. The
  receipt then says so, or says that the check did not finish; the close
  stands either way. It refuses, writing nothing, while ownership is
  ambiguous, an order on the venue is unresolved, a tick is running, or
  nothing is owned.
  It closes only the run the panel showed, whose arm number the panel
  sends (a request that names none closes the run armed when it starts).
  If that run is armed again before the close marker is saved, the close is
  refused with `paper_run_changed`. If it is only stopped, the answer is
  `not_armed` when that happened before the close took the venue's tick
  lock, and `paper_run_changed` after. Either way nothing is cancelled or
  sold, and the panel reads that run's own market again, whatever is
  selected. The same run still armed there changes nothing. A run armed
  there now (stopped and armed again, or a revision applied in place)
  shows with a note that the run you reviewed was replaced and the close
  sent nothing. The panel then stays on that market, taking that read as
  its own, so run health, the owned position, **Refresh status** and later
  commands are for that run. Its pair must be typed again, and the
  refusal stays only after `paper_run_changed`. With nothing armed there,
  the panel says the run was stopped and that the close sent nothing and,
  as after its own Stop, looks for another run still going and shows it.
  If the read fails, the panel claims nothing and keeps the refusal. Once
  the close commits to the reviewed run, the sale can finish even if the run is stopped
  meanwhile ([ADR 0631](adr/0631-paper-close-reviewed-run.md)).
  It runs under the kill switch. On Hyperliquid and HollaEx it prices the
  sale from the venue's own public candles, the ones the run's tick reads.
  On live it is settled from the venue's record (see
  [live.md](live.md#close-position)).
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

Protective stops can act on a low seen while a candle is still forming. If
a read spans a close, the wallet counts as fully checked only the candles
that had closed when the read began and, for a stop just placed or
repaired, when it became active. A later check, also after a restart, still
compares that candle's final low with the stop. When a read returns lows
from two candles, the wallet checks them in time order and fills a resting
stop once.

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

In **Run** under Advanced, switching paper runs starts a position-age
check when the new heading appears. The old age disappears while the
journal is read. An answer for the previous run cannot replace the new
one. Age counts closed bars since the buy, so time alone never advances it.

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
A refusal from the paper status's commands goes once the status shown is
for another venue, pair or mode, or for no run, as when another market is
chosen while a read is under way.

### When the status was read

On Run, the paper status says when the panel last read it: **Status read,
as of** a local date and time with seconds. It is taken when the read was
asked, so a slow answer is never dated later than it was. Only a status
read the panel accepts sets it, whichever read that is: opening Run or
another market, an arm, **Refresh status**, the read after a confirmed
command or after a stop, or the reads after a refused close. A command, a
position or stop read, a failed read, or an answer overtaken by a newer
read or meant for another market never sets it. The resting stop keeps
its own time. Run health's **Last check** is something else: the time of
the run's latest market check in the journal, read again every 30 seconds,
so it can be hours old while the status was read a moment ago.

The earlier status and time stay, and the line starts with **Out of date**
and the reason, such as "Out of date: the last status read failed.", until a
status read succeeds, after:

- a failed refresh, or a failed read after a confirmed command or a
  refused close;
- a command whose outcome is not known (it is never sent again);
- a refusal that changed something, or does not say;
- a refusal that says the run shown is gone: `not_armed`,
  `paper_run_changed` or `stored_mode_not_paper`, from Pause, Resume, Stop
  paper run, Raise stop or Close.

Besides the read after a confirmed command, an arm or a stop, the panel
reads by itself only after a close: once after one that changed something,
and after one refused with `not_armed` or `paper_run_changed`, the run's own
market, then any market when nothing is armed there (see Close position).
Otherwise use **Refresh status**: no timer reads the status. Other refusals,
such as a frozen resume, a running tick or nothing to close, say nothing the
status shows, so it stays as it was.

A failed first read, a failed read for another market and a failed read
after an arm clear the status and its time: nothing old is shown in their
place. Live runs and statuses without a mode show no time, because the line
belongs to the paper run's controls. Age alone never marks the status out
of date: the time shows how old it is
([ADR 0421](adr/0421-paper-status-read.md)).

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

### Freeze new entries in Operations

Enter a reason and choose **Freeze new entries**. The banner on each page
shows the last confirmed state. A failed refresh shows a warning. Open
**What continues?** to see the actions that keep running and the local record
of work committed before the freeze. The summary counts registered paper arms
and retained buy fills by venue and market. Spot counts include every buy fill
each paper wallet has recorded; a wallet keeps all of its fills. Event counts
include earlier runs and settled contracts. Counts span
generations and do not measure current holdings. The summary omits the freeze
reason, forecasts and paths. A changed generation invalidates the read.

Below the counts, **Forward paper accounts** lists each
[forward paper account](forward-paper.md#during-an-entry-freeze) that holds
something now or holds cash back for a resting buy: its kind, venue, markets
and status, the exact amount of each asset it holds and the cash held back. It
shows no price, cost or result. A margin account shows its position's size and
side instead, such as `0.5 BTC short`, and never holds cash back. A freeze
stops these accounts' new buys, and a margin account's new short or long, but
closes nothing they hold. An account file that cannot be read makes the whole
summary unavailable, as a damaged arm or wallet does. Without such an account
the list and the `forward` field of
`GET /api/v1/operations/entry-freeze/committed` are left out.

**Release entry freeze** in Operations allows fresh decisions. It does not
resume paused runs. A busy or damaged gate reports a control error separately
from an invalid reason. Check the current state before retrying.

### Paper run health in Operations

**Paper run health** in Operations shows each paper run's health and next
check, updated while the page is open. See [Paper run health](operations-status.md).

### Reading the current pause state

On Run, an immediately available market status takes precedence over the fleet summary. A paused run therefore opens with **Paused** even when the earlier list still says **On**. When the status read is pending, the list can provide context. The pause control remains disabled until the current run can be confirmed.

## Paper exposure by capital pool

Open **Run → Advanced → Paper risk dashboard** to compare available
cash and the cost of open holdings. Refresh pools after a check or settlement.
A spot venue shares one wallet across runs. USD and USDT on that wallet have
separate rows. Each prediction run has a separate allocation. Kalshi uses USD
and Polymarket uses pUSD. Even two USD allocations remain separate. Each
[forward paper account](forward-paper.md) is a separate pool too. A grid,
basket or margin account is named by its kind, its plan's id while it holds
something, and the start of its revision, and what it holds is valued only from
the bars sent to it: a grid or basket holding at the close of the last bar, a
margin position at its collateral on the last mark. A
[maker account](forward-paper.md#maker-accounts) is named by its kind and the
start of its account id, and valued at the best bid of the last recorded book a
step read.

Open cost is the original cost of the remaining quantity before fees. A closed
position contributes no open cost. An event order can reserve cash before a
fill. Its reservation reduces available cash only in the order's allocation.
Unknown holdings stay unknown. A mismatch means recorded cash or holdings
disagree with ledger evidence. Review the affected pool before relying on it.
The authenticated local read is `GET /api/v1/paper/exposure`. It reports any
unavailable source independently and never converts between currencies. Its
sources are `spot` and `events`, and `forward` once a forward paper account
exists. Each
open position carries its latest observed price and how long that price stays
current. See [What a paper position is worth now](observed-paper-prices.md).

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

Use the exact Kalshi event ticker or Polymarket event ID. A single event sets its own limit. Include exactly the currencies of the selected events. A request holds at most 64 groups, 32 events in each group and 64 KiB. Loss limits are nonnegative fixed-point strings. Write a zero allowance as `"0"`, since `"-0"` is refused. Open market counts range from 0 to 10,000. All matching groups apply. An empty list clears the policy. A stale revision returns 409. Read the current limits before retrying. A busy store returns 503 with `store_busy` and changes nothing, so retry. A damaged ledger returns 503 with `family_risk_unknown` and also changes nothing. If the change is saved but its usage cannot then be read, the PUT returns 503 with `family_policy_saved_usage_unknown` and the saved `revision`. The new limits apply. Read them again before another change. If the newest saved policy is damaged, both routes return 503 and every new prediction paper entry is refused. The PUT cannot replace that policy. It needs a manual repair.

Loss usage includes open cost, fees, losses realized per contract and owner, and worst-case pending purchase cost including fees. A pending sale adds nothing. Selling or settling releases open cost. Realized losses and fees still consume allowance. A total equal to a limit is allowed. An order above a cap is refused or cancelled before a simulated fill. Exits and settlement continue. External inventory never counts.

A provider can move a market to another event. The market then counts once toward every limit on either event. While a limit covers either event, new entries in that market are refused as `family_identity_changed`. Without such a limit, nothing changes.

An unknown unit means a position or pending purchase in that currency has no event identity that can be counted. This covers open, closed and settled positions, because their realized losses still count. Every limit in that unit is then unknown. `unknown_markets` names each one by provider, market and run, with the reason `no_event_identity` or `invalid_event_identity`. Earlier releases recorded no event identity. After an upgrade, every position and purchase they recorded is `no_event_identity`. A check of its run records the event its market has now. The hourly check, when turned on, reaches each such run in turn. The observation worker skips a paused or stopped run that holds nothing. Check any run that `unknown_markets` still names yourself: expand **Prediction paper runs** under **Prediction markets** or **Run**, find the run by its ID and select **Check market now**. This also works for a stopped run. An invalid identity needs a manual repair. A family with an unresolved settlement shows unknown loss. Only its own limits become unknown. An unknown limit refuses new entries.
