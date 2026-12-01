# Pack format

A pack is a JSON file. One file, one pack. Put it in `~/.krellbot/packs/`.

The client reads the file. It does not execute code from it. A pack is not an order.

There are two formats. Legacy packs (`id` + `public_label` only) still list but
do not run. New packs include `schema_version: 1` and follow the DSL below.

## DSL packs

Required keys: `schema_version`, `id`, `version`, `label`, `author`, `timeframe`,
`indicators`, `entry`, `exit`, `risk`, `markets`. Optional: `origin`, `mode`,
`parameters`. No other key is allowed, at the top level or inside any object.

- `schema_version` is `1`.
- `id` is lowercase letters, digits, and dashes; 1 to 32 characters.
- `version` is `MAJOR.MINOR.PATCH`.
- `timeframe` is `1h`, `4h`, or `1d`.
- `label`, `author`, `origin` are at most 120 characters each.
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
- `markets` is 1 to 4 items of `{venue: kraken|coinbase|binance|gate|pionex|okx|bybit|kucoin|ourbit|toobit|xt|mexc|deepcoin|lbank|bitget|htx|btcc|cryptocom, pair: ...}`.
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

### Sweep parameters

`parameters` lists the numbers in a pack that a sweep may vary, and the values
it may try. It is metadata: backtests and paper ticks read only the numbers
written in `indicators` and `risk`, so a pack runs exactly as it would without
the list. A research sweep (`research.sweep`, in Research under Advanced)
runs every variant it declares; see `docs/metrics.md`.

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
