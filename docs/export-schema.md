# Export schemas

The files Krellbot exports for you to keep or open in another tool. Each
section is the contract for one file: if the file changes, this page changes
with it, and tests pin the two equal.

## Paper fills CSV

Every fill in every paper wallet in this home, one row each, plus the cash
each wallet started with.

- **Paper only.** These are simulated fills from Krellbot's paper venue
  (`$KRELLBOT_HOME/run/paper-<venue>.json`), not live fills and not market
  performance.
- **No tax figures.** The file holds what the paper wallet recorded and the
  run each fill belongs to. It has no cost basis, gains, lots, holding
  periods or tax categories.
- **Where:** Run → Paper runs → **Export paper fills (CSV)**. The browser
  saves `krellbot-paper-fills-<UTC yyyymmddHHMMSS>.csv`.
- **Route:** `POST /api/v1/paper/fills/export`, behind the same gate as
  `POST /api/v1/home/export`: a session cookie, the CSRF header, a loopback
  `Origin` and a loopback `Host`. The request body is not read. The route
  returns `columns` and `rows` as JSON (exact strings, `""` for an empty
  cell) and the browser writes the file. A body that holds a private key or
  a `kb_live_` token is refused with `secret_detected`, as the home export
  refuses one.
- **Schema version:** `1` (`export_schema` in the route's body).

### File format

- UTF-8 text with no byte order mark.
- [RFC 4180](https://www.rfc-editor.org/rfc/rfc4180): a header row, then one
  record per row; commas between fields; CRLF after every record, the last
  one included. A field that holds a comma, a double quote, a CR or an LF is
  enclosed in double quotes, and a double quote inside it is doubled.
- **Formula guard.** A text cell that starts with `=`, `+`, `-`, `@`, a tab
  or a CR gets a leading `'`, so a spreadsheet that reads the file as
  comma-separated reads that cell as text, not as a formula. It is the
  rehearsal fills export's guard. Number cells never start with any of those
  characters, so the guard never changes them. The guard checks only a
  cell's first character, and a field is quoted only for a comma, a double
  quote, a CR or an LF. So a spreadsheet that splits on another separator
  (`;` in some locales) can start a new cell inside a text field, for
  example after the `;` in `a;=1+1`, and that new cell is not guarded.
  Open the file as comma-separated.
- **Numbers** are plain decimal text, exactly the digits the wallet stores
  (trailing zeros kept): never a float, never an exponent (`1E-8` is
  written `0.00000001`), never a sign (a zero is `0`, not `-0`).
- **Times:** `ts_ms` is Unix time in milliseconds; `time_utc` is the same
  instant in ISO 8601 UTC, to the millisecond, ending in `Z`
  (`2026-03-02T09:00:00.000Z`).
- An **empty cell** means not known, or not part of that kind of row.

### Row order

1. One `starting_cash` row per paper wallet, by venue. A home with no paper
   wallet has one `starting_cash` row with no venue and the note
   `no_paper_wallet`, and no other rows.
2. `notice` rows, by venue: a wallet that could not be read, or fill records
   in it that could not be read. Those fills are not in the file.
3. `fill` rows, by `ts_ms`, then by `fill_id` compared as text, then by
   venue and the fill's position in its wallet for an exact tie.

### Columns

| # | Column | Type | What it holds |
|---|---|---|---|
| 1 | `row_type` | text | `starting_cash`, `notice` or `fill`. |
| 2 | `venue` | text | The paper venue, such as `coinbase`. |
| 3 | `pair` | text | The fill's pair, such as `ETH-USD`. On a `starting_cash` row, the pair of the run that funded the wallet, when known. |
| 4 | `base_asset` | text | The pair's base asset, as Paper runs shows it (Kraken `XXBTZUSD` is `BTC`). |
| 5 | `quote_asset` | text | The pair's quote asset. On a `starting_cash` row, the asset the wallet was funded in. |
| 6 | `side` | text | `buy` or `sell`. |
| 7 | `kind` | text | `market`, or `stop` for a resting stop that fired. |
| 8 | `qty` | number | The filled quantity, in the base asset. |
| 9 | `price` | number | The fill price, in the quote asset. |
| 10 | `fee` | number | The fee the fill paid, in `fee_asset`. Empty when it can't be known. |
| 11 | `fee_source` | text | Where `fee` comes from: `recorded` or `derived_taker_bps`. Empty when `fee` is empty, and `note` is then `fee_unknown`. |
| 12 | `fee_asset` | text | The asset the fee was taken from: the value the fill recorded, exactly as recorded, when it has one; else the pair's quote asset. |
| 13 | `fee_asset_source` | text | `recorded` when the fill recorded its fee asset, else `derived_quote`. |
| 14 | `ts_ms` | number | When the fill happened, Unix milliseconds. |
| 15 | `time_utc` | text | `ts_ms` as ISO 8601 UTC with a `Z`. Empty for a time past year 9999. |
| 16 | `fill_id` | text | The wallet's id for the fill. |
| 17 | `order_coid` | text | For a stop fill, the client order id of the resting stop that fired. Empty for other fills. |
| 18 | `pack_id` | text | The run the fill belongs to (see `attribution`). On a `starting_cash` row, the run that funded the wallet, when known. Empty when not known: never guessed. |
| 19 | `attribution` | text | Why `pack_id` is set or empty. |
| 20 | `mode` | text | Always `paper`. |
| 21 | `amount` | number | On a `starting_cash` row, the cash the wallet started with, in `quote_asset`. Empty when it isn't known; `note` says why. |
| 22 | `note` | text | A code that qualifies the row, or empty. |

`fee`, `fee_source` and `pack_id` are the paper P&L ledger's own figures
(`GET /api/v1/paper/pnl-ledger`): for every wallet Krellbot writes, the
export and the ledger agree on a fill's fee and the run it belongs to. One
exception until M30.2 lands (the ledger reading each fill's fee asset): a
`fee_asset` someone edited into a wallet by hand in an asset other than the
quote (`USDC`, `usd`, or only spaces) reads as `fee_unknown` in the export,
while the ledger still counts that fee. Krellbot itself writes no
`fee_asset` before M30.2.

**Fees.** `PaperVenue` charges every fee in the pair's quote asset: its taker
rate on the fill's notional, rounded down to the pair's price step. Every
fill written since fees were recorded carries that fee (`recorded`). An
older fill doesn't, so its fee is worked out the same way
(`derived_taker_bps`). The fee asset is the one the fill recorded, when it
recorded one as a non-empty value, used exactly as recorded (`recorded`); an
older fill that recorded none gets the quote asset (`derived_quote`). The
ledger's figures are all in the quote asset, so a fee recorded in any other
asset (a value that is only spaces included) is not counted: that row's `fee`
and `fee_source` are empty and its `note` is `fee_unknown`.

**Which run a fill belongs to.** A fill belongs to a run only when exactly
one paper run's journal links it: a buy by its entry order id, a stop fill
by the resting stop it fired from, a sale by the run's exit intent or close
order id. Any other fill has an empty `pack_id`.

**Starting cash.** A venue's paper wallet is funded once, by the first run
armed on the venue when the wallet is first opened; runs on that venue share
it. The amount is that run's starting cash, and is trusted only when the
journal and the armed runs prove that run funded the wallet. Otherwise
`amount` is empty and `note` says why.

### Codes

| Column | Code | Meaning |
|---|---|---|
| `row_type` | `starting_cash` | The cash one paper wallet started with. |
| `row_type` | `notice` | Something about a wallet that a reader of the fills must know. |
| `row_type` | `fill` | One paper fill. |
| `kind` | `market` | A market entry or exit. |
| `kind` | `stop` | A resting stop that fired. |
| `fee_source` | `recorded` | The fee the paper wallet recorded with the fill: exactly what left its cash. |
| `fee_source` | `derived_taker_bps` | An older fill with no recorded fee: the venue's taker rate on the fill's notional, rounded down to the pair's price step as the venue charged it. |
| `fee_asset_source` | `recorded` | The fee asset the wallet recorded with the fill, used exactly as recorded. |
| `fee_asset_source` | `derived_quote` | No fee asset recorded (none, or an empty value): the pair's quote asset, which is where the paper venue takes every fee. |
| `attribution` | `run` | Exactly one run's journal links the fill: `pack_id` is that run. |
| `attribution` | `not_linked` | No run's journal links the fill: inventory from outside any run, or a sale the journal never linked (an older wallet's stop fill can lack its stop's order id). |
| `attribution` | `linked_to_two_runs` | Two runs' journals both link the fill. It is not given to either. |
| `attribution` | `order_records_unreadable` | No run's journal links the fill and the order records (the Outbox) could not be read, so a run's exit can't be told apart from an outside sale. |
| `note` | `fee_step_unknown` | `fee` is derived, but the pair's price step isn't known, so it is not rounded down: it may be above what the venue charged, never below. |
| `note` | `fee_unknown` | `fee` and `fee_source` are empty: the fee was recorded in an asset other than the pair's quote (the P&L ledger counts fees in the quote only), or no taker rate is known for the venue. |
| `note` | `funded_before_arm` | Starting cash unknown: the wallet existed before the venue's first armed run was armed, so an earlier run funded it. |
| `note` | `funder_stopped` | Starting cash unknown: a run that may have funded the wallet has stopped. |
| `note` | `no_paper_arm` | Starting cash unknown: no run is armed on the venue, or the first one armed there is not a paper run. A stopped run's starting cash is not kept. |
| `note` | `arm_details_missing` | Starting cash unknown: the venue's first armed run has no starting cash or arm time on record. |
| `note` | `no_paper_wallet` | This home has no paper wallet yet, so there are no fills. |
| `note` | `wallet_unreadable` | On a `notice` row: the wallet file could not be read, so none of its fills are in the file. |
| `note` | `fill_records_skipped` | On a `notice` row: some of the wallet's fill records could not be read and are not in the file. The workstation says how many. |
