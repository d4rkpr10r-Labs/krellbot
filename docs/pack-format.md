# Pack format

A pack is a JSON file. One file, one pack. Put it in `~/.krellbot/packs/`.

The client reads the file. It does not execute code from it. A pack is not an order.

Legacy packs (`id` + `public_label` only) still list but do not run.
Spot packs use numeric schema version 1 or 1.1. Event contracts use their
[own format](prediction-markets.md). A [joint pack 3](btc-event-study.md#joint-pack-3)
binds one BTC/USD spot input to one event contract and replays only in isolated
paper. Nothing can arm it, and pack discovery skips it.

## Using and sharing a saved pack

Strategies offers a validated pack only what its kind supports. Spot packs and
plans follow [where each behaviour runs](trading-modes.md#where-each-behaviour-runs).
An event contract pack 2 or a joint pack 3 never opens in Run and is never
backtested. Export an event pack, open its contract in **Prediction markets**,
choose **Paper trade this market**, then **Strategy setup** → **Import a
strategy pack**, and choose the file. Inspect a joint pack under **Joint BTC
paper experiment** in Prediction markets. Until a revision is validated, none
of these is offered, and the Prediction markets hint shows only while the
editor holds the validated revision unchanged.

Give each field one value in each object. Strategies refuses to save JSON that
names a field twice in one object, such as two `max_account_pct` values or an
escaped spelling of the same name, and keeps the text as typed. It does not
open a pack file that does so, and **Import a strategy pack** in Prediction
markets refuses one before any preview. Separate objects, such as two markets,
may use the same names. See [ADR 0720](adr/0720-unambiguous-pack-input.md).

**Export pack** in Strategies downloads the saved revision on screen as its
exact stored bytes, through a read-only route that needs the workstation
session. The browser checks that their SHA-256 is the revision id before it
saves `pack.json`. While the editor has unsaved edits, it downloads the text as
typed instead, and that text is not checked. A saved file that is too large or
cannot be read, one that no longer hashes to its id, and one that holds a local
path, a credential or a private note are refused and not sent. To share such a
revision, remove the text in the editor, save, and export again.

**Export** in the library writes a whole strategy as one strategy file. It is
refused when the strategy is too large for one file, and when any revision
saved under that id, its saved date or a research result holds a local path, a
credential or a private note. The refusal names the newest revision that does,
and the field, when it is one of the pack's own, such as `label` or `origin`.
To share the strategy, copy its newest spot revision as new, remove any path,
credential or note from the copy, save it and export the copy. Importing a
strategy file creates drafts of its spot revisions only, leaves event and joint
revisions out, and changes nothing already on this computer.

This check looks for known shapes; it is not a guarantee. Read a file before
you share it. It refuses:

- local paths: `C:\…` or `C:/…`, `\\server\…`, `//server/share`, `smb://…`,
  `/home/you/…`, `~/…`, `$HOME/…`, `%USERPROFILE%\…` and `file:/…`;
- credentials: a password or key-like username in a web address (for example,
  `https://user:password@…`), any user information in a forecast source, and Slack,
  Discord and Telegram webhook addresses, a label named for a credential such
  as `client_secret=`, `api key:`, `Password:` or `seed phrase:`, and a long
  key-like value after `Bearer`, a name ending in `token` or `key`, or a name
  holding `secret` or `credential`;
- private notes: a label such as `private notes:`.

An ordinary word after `token`, `secret` or `Bearer` ("Token = SOL", "My
secret: patience"), a slash between words or numbers ("SMA 10 / 30") and a
Reddit name such as `/r/algotrading/` still export. It still lets through, for
example, an ordinary-looking password after a bare label (`secret: hunter2`), a
relative path (`../data/x.csv`), a key far from its label and a label of more
than two words (`API key (read only): …`), and it refuses by mistake, for
example, "Password: none needed" and words between slashes ("Plan B: /buy/
dips"). [ADR 1010](adr/1010-pack-export-and-routing.md) gives the full rule and
more examples of both; neither list is complete.

A saved revision is used only as the bytes it was saved with: its id is their
SHA-256. If its file in the Krellbot home is later replaced or damaged,
opening, validating, researching, exporting and starting it are refused with
`revision_changed`, and an import does not count it as already here.
Krellbot never saves over that file. Move `<id>.json` out of the drafts
folder (keep it if you want to look at it), then save the revision again:
it is stored as a new draft. Any other rules save as a new revision, even
from the changed one. The library still lists such a revision until it is
used. Krell may still show its confirmation card for one, but confirming it
starts nothing. A paper start runs a copy of the checked bytes, so a later
change to the draft file does not reach that run. Apply revision instead
moves a run to the revision's draft file, which the run then reads on each
check. A paper run reads at most 1 MiB of its strategy, so a larger
revision can be opened, validated and researched but not run on paper. A
change to the details file beside a revision alone (`<id>.meta.json`) is
not checked. See [ADR 0719](adr/0719-draft-identity-on-use.md).

## Spot execution plans (1.1)

In **Strategies → Technical JSON**, start with a v1 document, change
`schema_version` to `1.1` and add this top-level `execution` object. Or open a
complete plan from **Strategies → Plan examples**
([trading modes](trading-modes.md#start-from-a-plan-example)).

```json
{
  "entries": [
    {"order_type": "market", "time_in_force": "ioc", "weight_bps": 6000},
    {"order_type": "limit", "time_in_force": "gtd", "timeout_bars": 4, "limit_price": "35.1", "weight_bps": 4000}
  ],
  "take_profits": [
    {"gain_bps": 500, "weight_bps": 3000},
    {"gain_bps": 1000, "weight_bps": 7000}
  ],
  "trailing_stop_bps": 120,
  "budget_schedule": {"every_bars": 6, "installment_quote": "12.50", "cap_quote": "100"}
}
```

This example splits 12.50 quote units across successive six-bar slots up to 100 total.
The entry rule gates the installment. The plan allocates 60% to an immediate
market order and 40% to a limit order expiring after four bars. Its targets
sell 30% at a 5% gain and 70% at a 10% gain. The trailing stop distance is
1.2% from the high since entry. The existing risk limits still apply. The
total is per arm. A new arm, such as after an applied revision or a stop and
a start, begins its budget only from a flat position: it buys nothing while
the run holds a position bought before it.

- `entries` is required. Each list contains 1–50 rows whose integer
  `weight_bps` total exactly 10,000. Rows keep their order.
- For [isolated margin replay](margin-replay.md), add `execution.margin`
  to a single-market pack without a mode, with one immediate-or-cancel
  market entry. Choose `linear_perpetual`, long or short, or
  `spot_margin_short`, an integer leverage from 1 to 100,
  `"collateral": "isolated"` and `"model": "isolated_mark"`. Its only risk
  rules are the account cap and a percentage stop. It cannot combine with
  a schedule, the limit model, time exits, take profits, a trailing stop, a
  grid or a basket. Strategies runs it in its own replay, on recorded
  contract terms, marks and funding or borrow rates, and in a
  [forward paper account](forward-paper.md) on bars you send. It cannot be
  armed in Run or backtested.
- For [basket replay](basket-replay.md), add `execution.basket` to a
  rebalance pack with one immediate-or-cancel market entry, choose the
  market that drives its signals and set `model` to `basket_next_open`.
  Its targets total exactly 100. Its only risk rules are the account cap
  and a percentage stop: no ATR stop and no protections. A basket cannot
  combine with a schedule, the limit model, time exits, take profits, a
  trailing stop or a grid. Strategies runs it in its own replay and in a
  [forward paper account](forward-paper.md) on bars you send. It cannot be
  armed in Run or backtested.
- For [grid replay](grid-replay.md), pair two or more GTC limit entries with
  `grid.sell_limits` and choose `grid_cross` or `depth_constrained`. A grid
  cannot combine with a schedule or independent profit and trailing rules.
  **Strategies** can replay it on a recording and run it in a
  [forward paper account](forward-paper.md) on bars you send. It cannot be
  armed in Run or backtested.
- Only limit orders specify a `limit_price`. Both order types can use
  immediate-or-cancel (`ioc`) or fill-or-kill (`fok`). Limit orders also
  accept good-till-cancelled (`gtc`) and good-till-date (`gtd`). Only
  `gtd` requires and permits `timeout_bars`.
- For [scheduled limits and time exits](trading-modes.md#limits-and-time-exits),
  set `"limit_model": "close_confirmed_v1"` to run limit entries in a
  scheduled paper plan. Optional `time_exit_bars`, an integer from 1 to
  1,000,000, sells the position that many bars after its first buy. Both need
  a `budget_schedule` and neither combines with a grid. The limit model needs
  at least one limit entry.
- Optional take-profit gains must be strictly increasing from 1 to 1,000,000
  basis points. The optional trailing distance is 1–9,999 basis points.
- A schedule is optional. Bar counts are integers from 1 to 1,000,000.
  Prices and amounts are positive fixed-point strings with at most 12 digits
  on each side of the decimal point. One installment must fit within the cap.
- Weights, gains, the trailing distance and bar counts are written without a
  decimal point: `4000.0` is refused.

**Validate** checks the signals and order instructions. The paper engine
accepts [recurring market buys](trading-modes.md#recurring-paper-buys-in-11),
including [weighted entries, profit sales and trailing protection](trading-modes.md#weighted-entries-and-profit-sales).
A plan with any unsupported instruction, including the combined illustration
above, stays inspection-only. A scheduled limit entry runs once the plan names
its limit model, which the illustration does not. The v1 backtester refuses execution plans.
Saving or importing a bundle creates drafts only. A changed instruction changes the pack digest and
invalidates the previous evidence binding. The original v1 document and its
digest stay unchanged. See the [execution schema](../src/krellbot/pack/schema-execution-v1.1.json).

## DSL packs

Required keys: `schema_version`, `id`, `version`, `label`, `author`, `timeframe`,
`indicators`, `entry`, `exit`, `risk`, `markets`. Optional: `origin`, `mode`,
`parameters`. No other key is allowed, at the top level or inside any object.

- `schema_version` is `1`.
- `id` is lowercase letters, digits, and dashes; 1 to 32 characters.
- `version` is `MAJOR.MINOR.PATCH`.
- `timeframe` is `1h`, `4h`, or `1d`.
- `label`, `author`, `origin` are at most 120 characters each.
  Use public text in shared metadata, including forecast source labels.
  Symbols such as `BTC/USD` and public HTTPS references can identify a
  source. Leave out local paths, network shares, private notes and
  credentials, including usernames in URL authorities. A path inside brackets or after a colon can also block
  export. Correct the revision locally and review the new digest before
  sharing. [Metadata checks](adr/0827-portable-metadata-boundaries.md)
- `mode` is optional trading-mode metadata (`dca` / `grid` / `rebalance`). Packs
  without `mode` stay valid. Built-in mode ids, labels, and validation rules are
  documented in [Trading-mode packs](trading-modes.md).
- `indicators` is a map of names to whitelist functions: `sma`, `ema`, `wma`,
  `vwma`, `stdev`, `roc`, `efficiency_ratio`, `hma`, `power_mean`, `atr`,
  `highest`, `lowest`, `roofing_filter`. Each has its own `len` (2 to 600).
- `entry` and `exit` are conditions. A leaf is `[left, op, right]` where `op`
  is one of `>`, `<`, `>=`, `<=`, `crosses_above`, `crosses_below`. Conditions
  nest with `{all: [...]}` or `{any: [...]}` up to depth 3.
- `risk.max_account_pct` is an integer 1 to 100. `risk.stop` is either
  `{type: pct, pct: number}` or `{type: atr, len: int, mult: number}`.
- `markets` is 1 to 4 items of `{venue: kraken|coinbase|binance|gate|pionex|okx|bybit|kucoin|ourbit|toobit|xt|mexc|deepcoin|lbank|bitget|htx|btcc|cryptocom|binanceus|phemex|bingx|coinex|bitmart|weex, pair: ...}`.
- `parameters` is optional. It declares the numbers a sweep may vary; see
  [Sweep parameters](#sweep-parameters).

### Markets venue allow-list

Pack `markets[].venue` is a closed allow-list. Undocumented venue ids must be
rejected by pack validate (`krellbot.pack.lint.check` / the pack JSON Schema
enum). Do not admit a new id in the schema without updating this section.

| Venue id   | Spot class        | Pair spelling (canonical) | Example wave pair |
|------------|-------------------|---------------------------|-------------------|
| `kraken`   | Kraken spot       | Venue asset-pair alt/name | `SUIUSD`, `XXBTZUSD` |
| `coinbase` | Coinbase Advanced | `BASE-QUOTE` product id   | `BTC-USD` |
| `binance`  | Binance-class spot| Concatenated `BASEQUOTE` (no hyphen); uppercase alphanumerics | `BTCUSDT` |
| `phemex` | Phemex spot | BTC/USDT spot product `sBTCUSDT` | `BTCUSDT` |
| `bingx`, `bitmart` | BingX and BitMart spot paper | Dash-separated pack pair | `BTC-USDT` |
| `coinex`, `weex` | CoinEx and WEEX spot paper | Concatenated pair | `BTCUSDT` |
| `binanceus` | Binance.US spot | Concatenated USD pair on the US venue | `BTCUSD` |
| `gate`     | Gate spot         | Pack `BASE-QUOTE`; venue `BASE_QUOTE` | `BTC-USDT` |
| `pionex`   | Pionex spot       | Pack `BASE-QUOTE`; venue `BASE_QUOTE` | `BTC-USDT` |
| `okx`      | OKX spot          | `BASE-QUOTE` instId           | `BTC-USDT` |
| `bybit`    | Bybit spot        | Concatenated `BASEQUOTE` symbol | `BTCUSDT` |
| `kucoin`   | KuCoin spot       | Pack and venue `BASE-QUOTE` | `BTC-USDT` |
| `ourbit`   | Ourbit spot       | Concatenated `BASEQUOTE` symbol | `BTCUSDT` |
| `toobit`   | Toobit spot       | Concatenated `BASEQUOTE` symbol | `BTCUSDT` |
| `xt`       | XT spot           | Pack `BTCUSDT`; public symbol `btc_usdt` | `BTCUSDT` |
| `mexc`     | MEXC spot         | Concatenated `BASEQUOTE` symbol | `BTCUSDT` |
| `deepcoin` | Deepcoin spot     | Hyphenated `BASE-QUOTE` instId | `BTC-USDT` |
| `lbank`    | LBank spot        | Pack `BTC-USDT`; public symbol `btc_usdt` | `BTC-USDT` |
| `bitget`   | Bitget spot       | Concatenated `BASEQUOTE` symbol | `BTCUSDT` |
| `htx`      | HTX spot          | Pack `BTCUSDT`; public symbol `btcusdt` | `BTCUSDT` |
| `btcc`     | BTCC spot         | Pack and public symbol `BTCUSDT` | `BTCUSDT` |
| `cryptocom` | Crypto.com Exchange spot | Pack `BTC-USDT`; public symbol `BTC_USDT` | `BTC-USDT` |

`binance` is the first Binance-class spot venue id. Pack pairs for Binance use
the exchange symbol spelling (e.g. `BTCUSDT`), not `BTC-USDT` or `BTC/USDT`.
The shared pair pattern still allows an optional `-QUOTE` form used by
Coinbase; Binance packs must use the no-hyphen form above.

### Venue protocol (paper-capable adapter)

A paper-capable spot adapter for an allow-listed venue id implements the
`Venue` protocol in `src/krellbot/venues/base.py` behind an injectable
Transport (fakes in CI; no live credentials in tests). Methods a
paper+preflight path relies on:

- `rules(pair) -> PairRules`
- `snapshot() -> Truth` (balances, open orders, recent fills)
- `place_entry_with_stop(coid, qty, stop, *, pair) -> OrderRef`
- `place_exit(coid, qty, *, pair) -> OrderRef`
- `cancel_stops(pair)`
- `raise_stop(pair, new_stop)`
- `order_by_coid(coid) -> OpenOrder | None`
- `check_key() -> KeyPerms`

Adapters live under `src/krellbot/venues/` (`kraken.py`, `coinbase.py`,
`binance.py`, `gate.py`, `pionex.py`, `okx.py`, `bybit.py`, `kucoin.py`, `ourbit.py`, `toobit.py`, `xt.py`, `mexc.py`, `deepcoin.py`, `lbank.py`, `bitget.py`, `htx.py`, `cryptocom.py`). Qualified live venues for the distribution product path are
`kraken` and `coinbase` (see `docs/live.md`). `binance`, `gate`, `pionex`, `okx`, `bybit`, `kucoin`, `ourbit`, `toobit`, `xt`, `mexc`, `deepcoin`, `lbank`, `bitget`, `htx`, `btcc`, and `cryptocom` stay paper-only.
BingX, BitMart, CoinEx and WEEX use public spot instrument metadata and local USDT wallets. Simulated taker fees are deducted in quote currency at 10 basis points for BingX, BitMart and WEEX, and 20 for CoinEx. These are fixed paper assumptions. CoinEx and WEEX publish a base minimum and Krellbot also enforces a local 1 USDT dust floor. BitMart uses the larger of its buy and sell minimums. WEEX must supply its explicit price and size increments. CoinEx and WEEX refuse a published standard taker rate that differs from the modeled rate. [Venue rules and fee sources](milestones/M45.md)

Binance.US uses a separate USD wallet and US public endpoints. See [exchange coverage](milestones/M45.md) for scheduled and research-only markets.
BTCC paper trading uses public instrument rules and the local simulator.
Qualified live remains owner-gated behind `PAPER_ONLY_RELEASE`; agents keep
that flag True.

The engine never reads a pack file as code. Indicators and stops are computed
locally. The engine evaluates the last bar only and returns a single decision:
long or flat, plus a stop price.

```json
{
  "schema_version": 1,
  "id": "trend-follow",
  "version": "1.0.0",
  "label": "Trend follow",
  "author": "krellbot",
  "origin": "Written on this machine.",
  "timeframe": "1h",
  "indicators": {
    "sma20": {"fn": "sma", "src": "close", "len": 20}
  },
  "entry": ["close", ">", "sma20"],
  "exit": ["close", "<", "sma20"],
  "risk": {
    "max_account_pct": 25,
    "stop": {"type": "pct", "pct": 5}
  },
  "markets": [{"venue": "kraken", "pair": "SUIUSD"}]
}
```

Save that as `~/.krellbot/packs/trend-follow.json`, then run `krellbot lint
~/.krellbot/packs/trend-follow.json`.

### Trigger semantics

This is how `entry` and `exit` are read today in a backtest
(`backtest/engine.py`) and on paper (the scheduled tick, `run.tick`). Both
decide with the same evaluator, `pack/evaluate.py`. Rehearsal runs the same
tick over complete synthetic sample bars, so the rules behave the same there.

**Closed bars only.** The rules are checked after a bar closes, never on a
bar that is still forming. A backtest treats every bar it is given as
closed: a signal on the close of bar t fills at the open of bar t+1. On
paper, the tick drops a bar that is still forming before it evaluates the
pack, and it decides the latest closed bar once. If the tick missed a bar, it
does not decide that bar on its own: an event that was true only on the
missed bar is not acted on, while a state that still holds is. The
protective stop is the one exception, because price triggers it during a
bar. A backtest fills it on the bar whose low reaches it. The paper venue
fills it when the low of a later closed bar, or of the bar still forming,
reaches it. Both fill it at the lower of the stop and the bar's open, less
slippage. The stop's price can differ, though: on paper the tick raises it on
each later bar where the entry rule still holds and the new price is higher,
while a backtest keeps the stop set on the entry signal bar, so one bar can
stop paper out and leave the backtest long (see `docs/milestones/PARKING.md`).

**Event versus state.** Every leaf is one or the other.

- An event, `crosses_above` or `crosses_below`, is true only on the closed
  bar where the left side moves across the right side: `crosses_above` from
  at or below on the bar before to above on this bar, `crosses_below` from
  at or above to below. It is false on the first bar, and false while either
  side has no value on either bar.
- A state, `>`, `<`, `>=` or `<=`, compares the two sides on this bar only,
  so it is true on every closed bar while it holds.
- `all` is true when every child is, and `any` when at least one is. So an
  `all` with an event leg is true only on a bar where that event is true,
  and an `any` with a state leg is true on every bar that state holds.

The strategy explanation shows each rule's kind ("Event: true only on the
bar where it crosses", "State: true while it holds"), and so does the
selected bar of a Research trace.

**Re-entry after an exit or a stop.** The evaluator reads only the pack and
the bars, never the position or the last exit. So after an exit or a stop,
an entry whose state legs still hold can buy again on the first bar that
counts (below) on which the entry rule is true and the exit rule is not. An
entry that needs an event waits for a new crossing.

- Backtest, after an exit: the exit signal on bar t sells at the open of
  bar t+1, and an entry signal on bar t+1 counts: it buys at the open of
  bar t+2.
- Backtest, after a stop: the bar the stop fills on decides nothing more, so
  its own entry signal does not count. The first that counts is on the next
  bar, and it buys at the open of the bar after that.
- Paper, after an exit: the tick that decides bar t sells, and the entry
  signal on bar t+1 counts.
- Paper, after a stop: the paper venue fills the stop before the tick
  decides, and the tick then decides the latest closed bar with nothing
  owned, so the same tick can buy again. On paper the stop bar's own entry
  signal counts, and a stop on the bar still forming can be followed by a
  buy during that bar.

For a pack without `risk.protections`, the backtest and paper differ here:
paper can buy on the stop bar's own entry signal, and the backtest only
from the next bar's (`docs/milestones/PARKING.md` records the difference).
A protected pack waits through the stop bar in both (below).

**Without protections, no cooldown.** When the pack omits
`risk.protections`, nothing makes a strategy wait after an exit or a stop:
neither the backtest nor the paper tick counts bars since the last exit. A
strategy whose entry still holds can buy again on the first bar the rules
above allow. On paper, controls outside the pack can still hold that buy,
the same-tick buy after a stop included: Pause new buys, a daily loss
limit, Close position (which pauses new buys until you resume them), the
kill switch, and a lapsed license for a pack that needs one. They hold a
protected pack's buys too.

**Entry protections.** Add one or more rules in Technical JSON, save and
validate the pack. A block inside `risk` can look like this.

```json
"protections": {
  "version": 1,
  "cooldown": {"lock_bars": 2},
  "stoploss_guard": {"trades": 5, "stops": 2, "lock_bars": 6},
  "drawdown_lock": {"trades": 10, "max_drawdown_bps": 500, "lock_bars": 24},
  "low_profit_lock": {"trades": 4, "min_profit_bps": 0, "lock_bars": 8}
}
```

Krell and MCP describe these four objects in the draft tool. The draft
service checks the complete pack schema, including all integer bounds
and the relationship between `stops` and `trades`, before a pack can run.

A protected pack always waits through a stop bar, even below a threshold.
A triggered rule holds purchases on the closing fill's bar and for the next
`lock_bars` closed candle intervals (1 to 1,000). With a two-bar cooldown,
a close on bar 3 allows the next entry signal on bar 6. Pausing a run does
not reset this clock. A skipped crossing must happen again. Exits and
protective stops continue.

- Cooldown applies after each closed trade.
- The stop-loss guard counts stopped trades among the last `trades` closures.
  It engages as soon as the count reaches `stops`.
- Drawdown measures the drop from the peak of realized results in the window
  to its latest close. The lock engages at or above the limit.
- Low profit requires the full window. The lock engages if the combined net
  result is below the threshold.

Windows hold 1 to 100 trades. Both money thresholds are in basis points of
starting capital after accounting for fees. A drawdown of 500 means 5%.

Paper uses the attributed history of this pack ID, venue, pair and mode. A
trade closes at the journal record after which the tick recorded the run
owning none of the pair, an amount the tick bounds by what the paper wallet
holds. So a journal record that was lost, cut off or written twice cannot
hide a close or invent one. A close counts as a clean trade only when the
trade sold what it bought, and every journal record of it can be read, is
priced from its fills and is in date order. Any other close is unverified:
each configured rule holds new entries for its own `lock_bars` from that
close, with the reason `closed_trade_unverified`, and then lets go. An
unverified close never joins a rule's window of trades, so later clean
trades count as usual. A close that no journal record dates, because the
record of the tick that sold was lost or cut off, is dated by the first
later tick whose own record survives. Until that record exists, the tick
being decided dates it.

When the run cannot read this evidence at all, new entries wait, with an
unknown status and the reason `protection_state_unreadable`, until it can:
the daily-loss ledger `run/daily-loss-<venue>.json` in the Krellbot home,
or a file under `journal/`. Krellbot never rewrites or deletes either. To
recover from a damaged ledger, rename it, for example to
`daily-loss-<venue>.json.damaged`. The next tick prices the journal again
from the paper wallet's fills and writes a new ledger. The daily loss limit
then measures the day from the equity at that tick, so a loss earlier that
day no longer counts toward it. A journal file that cannot be read holds
new entries until it can be read again, for example once its permissions
are restored. A journal line nested beyond the JSON reader’s limit also
holds new entries for a protected run. Exits, protective stop repairs
and checks on other exchanges continue.

A recurring 1.1 plan skips each installment that falls due while
protections hold new entries, and never buys it later. Its stop and exits
keep working.
Only paper rebuilds this history, so a live run of a protected pack holds
every new entry.

Research starts with its own simulated history, and its fill model decides
when a trade closes. With the default next-open fills, an exit fills at the
open of the bar after its signal, so its lock starts one bar later than on
paper, where the tick sells on the signal's own bar. With bar-close fills,
Research and paper lock the same bars. A stop locks from its stop bar in
both. Different fill prices can also change whether a money threshold is
met. The paper journal and Research trace record each active lock and its
earliest eligible bar in milliseconds. Select a Research bar to see why a
signal stayed flat.

**Exit precedence.** On one closed bar the evaluator decides in this order:

1. Warmup: if any indicator the rules use has no value on the bar, the bar
   decides nothing, neither an entry nor an exit. A resting stop still
   protects the position.
2. Exit: if the exit rule is true, the bar is an exit, even when the entry
   rule is true too.
3. Entry: if the entry rule is true, the bar is an entry. If the stop price
   cannot be computed on that bar (an ATR stop still warming up), the bar
   decides nothing.
4. Otherwise the bar is flat. A flat bar sells nothing: the entry rule
   ceasing to hold never sells a position. Of the rules, only the exit rule
   and the stop sell. On paper two other things sell: Close position, and
   the tick itself when it re-places a missing stop and the paper venue
   refuses it (for example, for a quantity below the pair's minimum order),
   so the position is not left without a stop.

The stop comes first of all. It fills during the bar, before that bar's rules
are checked, and in a backtest it takes the place of an exit queued for that
bar's open. On an exit bar the paper tick cancels the resting stop and sells
everything the strategy owns; it does not place a new stop on that bar.

### Sweep parameters

`parameters` lists the numbers in a pack that a sweep may vary, and the values
it may try. It is metadata: backtests and paper ticks read only the numbers
written in `indicators` and `risk`, so a pack runs exactly as it would without
the list. A research sweep (`research.sweep`, in Research under Advanced)
runs every variant it declares, or a budget of them with Bayesian search; see
`docs/metrics.md`.

Each entry has three keys, all required:

- `path` names one number in the pack. It has one of three shapes:
  `indicators.<indicator name>.<key>`, `risk.<key>` or `risk.stop.<key>`. Dots
  only separate keys, so the path is never ambiguous. There are no wildcards
  and no list indexes, and no path reaches `entry`, `exit`, `markets`, `mode`
  or the pack's own details (`id`, `label` and the rest). For example:
  `indicators.fast.len`, `indicators.band.p`, `risk.max_account_pct`,
  `risk.stop.pct`, `risk.stop.mult`.
- `type` is `integer` or `number`. An integer is written without a decimal
  point (`12`, not `12.0`). A number is any finite number, integers included.
- `values` lists 1 to 8 values of that type, smallest first, each larger than
  the one before (`[10, 20, 40]`, not `[20, 10, 40]`). So the values next to
  one another in the list are one step apart.

Limits: at most 8 entries. Lint builds every variant, the full cross-product
of the values, so the counts multiply: 2 entries of 8 values make 64 variants.
At most 64 variants are allowed, so a declared grid stays small enough to run
in full. An entry with one value pins that number and does not grow the grid.

Lint (`krellbot.pack.lint.check`, which Validate, research, paper and the
agent's draft tool all use) refuses the pack when:

- a path is not in the pack, or holds something other than a number (a
  string, an object);
- the number at the path is not of the declared type;
- a value is not of the declared type, or is listed twice (`5` and `5.0` are
  the same value);
- the values do not go from smallest to largest ("values for
  `indicators.fast.len` must go from smallest to largest: 10 comes after
  40");
- a path is declared twice;
- the values make more than 64 variants;
- any variant fails lint. Lint replaces each declared number with one of its
  values, removes `parameters`, and runs `check` on the result, for every
  combination.

What lint reports about failing variants:

- When a variant has an error filed under one of the declared paths, lint
  names that parameter and value, once however many variants it breaks:
  "setting `indicators.fast.len` to 1 fails lint: 1 is less than the minimum
  of 2". It reports nothing else about that variant.
- When a variant has no error filed under a declared path (the lookback
  budget, for example, reports on `indicators`), lint names every value in
  the first such variant and says how many other variants fail that way.
  Variants already named above are not in that count.
- One error can hide another. A variant that fails the schema is not checked
  further, as for any pack, so fix what lint reports and lint again.

Lint checks the declaration before any variant: while a path, a value or the
order is wrong, no variant is built. The first entry varies slowest.

Identity: `parameters` is part of the pack's identity. The receipt's
`pack_sha256` is the canonical JSON of the pack minus its editor keys
(`editor`, `layout`, `x`, `y`), and `parameters` is not an editor key. The
draft revision id, the installed revision id and the catalogue's hash of the
installed pack bytes cover it too, as they cover `label` and every other
non-editor key. (The strategy IR's execution id does not: it hashes only
`id`, `entry` and `exit`.) The trade-off: an edit that changes only the
declared values gives the pack a new `pack_sha256` and new run ids, though no
backtest changes, so it counts as a new variant tried. In return, anything
bound to `pack_sha256` also binds the grid that was declared. A pack without
`parameters` keeps the `pack_sha256` it had before the field existed.

When the pack's own numbers are among the values, one variant is the pack
itself, `parameters` included, with the pack's own `pack_sha256`. Lint does
not require that.

The trend-follow pack above, with a sweep over its average length and stop:

```json
{
  "schema_version": 1,
  "id": "trend-follow",
  "version": "1.0.0",
  "label": "Trend follow",
  "author": "krellbot",
  "origin": "Written on this machine.",
  "timeframe": "1h",
  "indicators": {
    "sma20": {"fn": "sma", "src": "close", "len": 20}
  },
  "entry": ["close", ">", "sma20"],
  "exit": ["close", "<", "sma20"],
  "risk": {
    "max_account_pct": 25,
    "stop": {"type": "pct", "pct": 5}
  },
  "markets": [{"venue": "kraken", "pair": "SUIUSD"}],
  "parameters": [
    {"path": "indicators.sma20.len", "type": "integer", "values": [10, 20, 40]},
    {"path": "risk.stop.pct", "type": "number", "values": [2.5, 5]}
  ]
}
```

That declares 6 variants. It backtests and paper trades with `len` 20 and a 5%
stop, the numbers written in the pack.

The Strategies editor keeps `parameters` in Technical JSON; the guided form
does not offer a pack that has them, so it never rewrites one. A Studio save
keeps them too. If a Studio edit removes an indicator a path names, Validate
refuses the pack and names the path.

## In-app guided authoring

The Strategies editor guided form authors a supported subset of this DSL
without hand-writing JSON: `sma` / `ema` / `wma` / `vwma` / `stdev` / `roc` /
`efficiency_ratio` / `hma` indicators, close-versus-one or fast/slow crossover
recipes, optional single-level `{all|any}` nesting with a close-vs-threshold
confirm leaf, percentage or ATR protective stops, and one or two
`kraken` / `coinbase` / `binance` markets (paper config). Packs outside that
subset stay editable as JSON. Save still validates the revision before Arm is
enabled. Guided authoring may still default starters to Kraken.

## Legacy packs

A file with `id` + `public_label` and no `schema_version` is a legacy pack.
`krellbot list` prints it with the marker `legacy: not runnable`. The engine
does not evaluate it.

Required:

- `id` — short name, no spaces
- `public_label` — the name `krellbot list` prints

Optional:

- `rule` — one sentence, your words
- `timeframe` — such as `1h`
- `venue_of_history` — the venue the history came from

Do not invent a return. A number without dates is not a result.

```json
{
  "id": "mine",
  "public_label": "Mine",
  "rule": "Replace this sentence with your own rule.",
  "origin": "Written on this machine.",
  "timeframe": "1h"
}
```

The packs we maintain are not in this repository.

## Community pack submissions

To publish an unpaid community pack (not a signed catalogue SKU), follow the
authoring checklist in [community.md](community.md#authoring-checklist):
schema_version 1 DSL with required `author` / `origin`, size limits, index
entry shape, and the allow-listed `raw.githubusercontent.com` URL prefix for
`d4rk-pri0r/krellbot-community-packs`.

## Signed creator packs (rev share)

Third-party creators can sell a schema_version 1 DSL pack through the signed
catalogue lane with disclosed revenue-share metadata. The wire envelope is
ed25519-signed (`payload` + `sig`); the client verifies before install and
never executes pack JSON. Packs remain tools, **not personalized advice**.

Contract, rev-share fields, and verify-before-install seam:
[creator-packs.md](creator-packs.md).

## Prediction market paper packs

A prediction pack uses `schema_version: 2` and `asset_class: "event_contract"`.
Its `market` selects one provider (`kalshi` or `polymarket`) and its exact
provider-native `market_id`. For Polymarket this is the Gamma market ID.
The synthetic example below illustrates the format.

```json
{
  "schema_version": 2,
  "asset_class": "event_contract",
  "id": "forecast-demo",
  "market": {"provider": "kalshi", "market_id": "EXAMPLE-26DEC-YES"},
  "forecast": {
    "probability_yes": "0.61",
    "source": "Synthetic test forecast",
    "input_version": "manual-v1",
    "as_of_ms": 1796256000000,
    "expires_at_ms": 1796342400000
  },
  "minimum_edge": "0.04",
  "leg_policy": "best_edge",
  "risk": {
    "per_order_contracts": "2.5",
    "per_market_capital": "12",
    "per_run_capital": "12",
    "max_loss": "12",
    "max_open_markets": 1
  }
}
```

The forecast dates are UTC Unix milliseconds. The forecast must be current
when starting a run and may span at most 30 days. Static lint also accepts
expired forecasts for inspection. The source identifies who or what produced
the estimate. The input version identifies its revision. The workstation
form defaults to `manual-v1` and uses the entered capital for any blank market or loss cap.

Monetary amounts, quantities, probabilities and edge use unsigned decimal
strings. The supported leg policy chooses the better qualifying buy of YES
or NO after estimated fees. Each run can hold one market. The paper budget
is the smallest of per-market capital, per-run capital and maximum loss;
all include fees. Order size is additionally capped in hundredths of a
contract. Risk caps and order size must be positive and at most 1,000,000.

Use `krellbot lint <file>` to validate this format. `krellbot list` labels
these packs as prediction strategies. Start prediction paper runs in Markets.

### Optional event entry and risk fields

All fields below are optional additions to version 2. Existing packs retain their original hash and probability-edge behavior. Older builds with a closed schema reject packs that use new fields. The spot schema is unchanged.

Omit `entry` for the best qualifying after-fee edge. Otherwise set exactly one of the following objects at the top level. The declared forecast and minimum edge still apply.

| Example value of `entry` | Additional requirement |
| --- | --- |
| `{"kind":"threshold","leg":"yes","max_price":"0.45"}` | The selected leg's ask must be at most the limit. |
| `{"kind":"closing_window","minutes":60}` | The contract must be open and within 1–43,200 minutes of close, using the selected integer window. |
| `{"kind":"mean_reversion","leg":"no","lookback":3,"drop":"0.03"}` | The ask must be at least the specified drop below the mean of the previous 2–50 distinct asks in time order. |

Use `yes` or `no` for a selected leg. Prices and drops are decimal strings strictly between zero and one. Decimal input fields allow up to six fractional digits. The engine preserves a rolling window of prior ask observations across restarts.

Add these fields inside `risk` as needed.

| Field | Example | Meaning |
| --- | --- | --- |
| `sizing` | `{"kind":"percent","percent":"10"}` | Spend at most this percentage of available cash, greater than zero and at most 100. |
| `sizing` | `{"kind":"kelly","fraction":"0.25"}` | Use a fraction greater than zero and at most one of the binary Kelly stake. |
| `category_capital` | `"40"` | Shared cap on open cost and reservations per category. |
| `daily_loss` | `"15"` | Shared daily gross losses and fees plus remaining open cost and reservations. Resets at midnight UTC. |
| `take_profit` | `"0.70"` | Consider selling the owned leg at a bid at or above this price. |
| `stop_loss` | `"0.25"` | Consider selling the owned leg at a bid at or below this price. |

Omit `sizing` for fixed contracts. With leg probability `q` and estimated cost of one contract including fees `c`, the Kelly budget is available cash times `fraction × (q − c) / (1 − c)` when `q > c`, otherwise zero. All sizes round down to a supported lot and respect the fee-inclusive reserve, quantity and exposure caps. If both exit prices are present, take profit must exceed stop loss.

The strictest shared caps across armed and paused prediction runs apply even to a run with neither field. The workstation retains an active cap if that run’s details become unreadable. See [sizing and exits](prediction-markets.md#size-positions-and-limit-losses) for currency and lifecycle details.

Use the same authenticated loopback session and CSRF header as arming. Send `{"pack": <pack>}` to `POST /api/v1/prediction-paper/validate` for offline validation, or `{"recording": <recording>, "strategy": {"pack": <pack>}}` to `POST /api/v1/prediction-replay`. Neither command arms a strategy.

### Public paper market registry v2

The original 24-venue registry remains the default. Two additional exact
rows require a v1 spot pack with integer `"venue_registry_version": 2`
and **one** market. Use `{"venue":"hyperliquid","pair":"UBTC-USDC"}`
or `{"venue":"hollaex","pair":"BTC-USDT"}`. All other v1 fields and
semantic checks still apply. Use the original document without this
selector for existing venues. Execution plans in v1.1 are incompatible
with these two additions. No key setup or live mode applies.

Inspect the complete selected JSON Schema by calling
`krellbot.pack.venue_registry.extension_schema(original)` with
`original` read from `krellbot.pack/schema.json`. This preserves the
previous schema and its generated tool contract. This stage adds syntax
and accounting. See the capability registry for scheduled availability.

In **Strategies**, tick **Additional public paper markets** to see what
registry v2 adds before choosing anything: Hyperliquid UBTC-USDC and
HollaEx BTC-USDT, each only as a strategy's one market, with the paper
fee and slippage from the capability registry, and Coinbase's SOL-USD
and LINK-USD suggestions. Hyperliquid and HollaEx run in paper trading
with public prices and simulated fills, and need no keys or account:
neither venue has a live path. Paper fees are estimates, not an
account's terms. Until the box is ticked, the venue list and pair
suggestions stay the original ones.

Choosing Hyperliquid or HollaEx fills in its one pair, read-only, and
writes `"venue_registry_version": 2`, and the form says so. Choose an
original venue to return the draft to the default document. Coinbase SOL-USD and
LINK-USD drafts keep the default document. A saved registry v2 draft
opens with its market whether or not the box is ticked. Registry v2 uses
single-entry plans for these two venues. A direct paper command for an
installment or ladder sale refuses before applying a wallet change. The
next ordinary paper check can still fill a resting protective stop.

Save and validate before selecting the revision in Run. Guided and
Advanced Run offer Hyperliquid or HollaEx only beside a revision whose
market is on it, and arm that venue on paper. Check the quote currency,
budget and fee basis in the start contract. The run reads HollaEx's
tier-one rate from its public terms, so the contract names its basis and
says no figure is known in advance. Paper runs shows each fill's fee in
the coin it was paid in. The strategy explainer, like the engine, refuses
a registry number written with a fraction or exponent, such as `2.0`.

In Guided Run, the additional Coinbase pairs keep the optional manual price
history load alongside scheduled prices. Changing markets stops following
that request. Return to the original market to check the same pending job.
