# Forward paper accounts

A forward paper account runs one validated grid, basket or isolated margin revision on bars you
send, one closed bar at a time. It has its own quote cash and holdings, apart from every paper
wallet and from the paper engine's forward paper ledger. A basket's markets all share that one
cash balance. A margin account holds at most one short or long position, with its collateral kept
apart from its cash. There is no timer, venue, key, order or real money: the account moves only
when you send the next bar. See [ADR 1011](adr/1011-forward-paper.md) for the design. A
[maker account](#maker-accounts) is the one kind that reads recorded order books instead.

## Review the plan first

Open the saved revision in **Strategies**. Below the editor, **What this revision trades** opens
with **Before this paper run**. For a grid it lists each level's buy, target and share of the
grid's cash (its `max_account_pct` of the starting cash), how a level fills and its stop.
For a basket it lists the targets, the drift band and the stops. Both say when an account bar
may buy and what can be lost. A margin plan, which it does not read, shows **Unknown**, as does
any plan it cannot state exactly. The review starts nothing: the account still checks the
revision and every bar. See [ADR 1116](adr/1116-forward-plan-review.md). A
[maker account](#maker-accounts) starts from a market and its settings, not a revision, so it
has no plan to review here.

## In the workstation

The account panel is on the same page, in the editor. Once a grid, basket or margin revision
is validated and has no edits since it was saved, **Run this strategy** shows its replay and,
below it, **Forward paper account**, which reads nothing until you choose **Read
account**. With no account yet, it offers the start: paste or choose a file holding the
recording the replay takes, without `frozen_ms`, that ends with the bar that closed most
recently. **Enter starting data** also accepts cash, fees and warm-up candle rows. Then it shows when the next bar opens and closes. Send that one bar once it has
closed; **What to send for each bar** lists its fields. Choose **Enter observed fields**
to see whether a margin account needs a carrying rate for the next bar.
Nothing advances by itself. To close, type `CLOSE`: the account makes no new entry and, from the first
bar that opens after the request, sells every holding or closes any open margin position. A
depth-limited grid sells only into recorded bids, so its sale waits while there are none. Keep
sending bars until it reads closed.

With a paper loss limit in the account's currency and the default price age of 300 seconds, an
account that holds anything goes stale 5 minutes after each bar closes, so for most of every hour
on 1-hour bars. The next loss check then freezes every new entry in this home until you send the
next bar and release the freeze. A longer price age avoids this (see
[With a paper loss limit](#with-a-paper-loss-limit)).

Each step carries the receipt of the account as you last read it. If no answer arrives, or the
panel cannot check the one that does, it says it cannot tell whether the step counted and offers
only a read: it never sends the step again for you. A refusal that means the account changed,
for example after a step from another window, hides the old account until you read it again. So
do `forward_replay_changed` and `forward_account_unreadable`, which every later step would get
too. Paper risk names each account by its kind, its plan's id while it holds something, and the
start of its revision.

A [maker account](#maker-accounts) has its own panel in **Run**, in the advanced view: open
**Spot order books**, choose the venue and pair, open **Record watched pairs**, then **Maker
account for** that venue and pair. It too reads nothing until you choose **Read account**. With
no account, it asks for the start's settings: starting cash, units per quote, maximum units,
lifetime and reprice threshold. A start needs a book recorded in the last 30 seconds, so watch the
pair and choose **Record due books** just before.
**Step on the newest book** reads the newest book recorded under the spelling the account started
with, so record due books before each step. The panel shows the resting bid and offer, cash and
units with what the quotes hold back, the last step's events and fills, and why a book could not
bid or did not follow the last one. It says so when that spelling is not on the watch list. To
close, type `CLOSE`: both quotes are cancelled, and each later step lists the bids it sold into.
Its steps carry the receipt and an answer it cannot check offers only a read, as above. It shows
the start of the account id, which paper risk names the account by, with its kind.

## Commands

Send each command as a JSON `POST` of at most 1 MiB to
`/api/v1/strategies/drafts/{revision_id}/forward-paper`, with the workstation session, its CSRF
token and its own origin, like every other change. Each command has exactly these fields:

1. `{"action": "start", "observation": ...}` opens the account on a validated grid, basket or
   margin revision. For a grid the observation has the grid replay's recording shape: `venue`,
   `pair`, `timeframe`, `cash`, `fee_bps` and 2 to 2,048 consecutive `frames` that end with the
   latest closed bar. For a basket it has the [basket replay](basket-replay.md)'s shape without
   `frozen_ms`: `venue`, `timeframe`, `cash`, `fee_bps` and `series`, with 2 to 2,048 bars of
   every market at the same times, within the 1 MiB limit. For a margin plan it has the
   [margin replay](margin-replay.md)'s shape without `frozen_ms`: `venue`, `pair`, `timeframe`,
   `cash`, `fee_bps`, 2 to 2,048 consecutive trade `frames` that end with the latest closed bar,
   a mark bar at each of their times in `marks`, the contract terms in `instrument` and one
   funding or borrow rate for each carry time in `rates`. The account decides which bars are
   frozen. Cash, fees and contract terms are fixed from then on. None of these bars buys, and
   neither does the bar open at the start unless you start in its first millisecond. One
   revision has one account. Starting is refused while entries are frozen.
2. `{"action": "read"}` returns the account. Keep its `receipt`. `next_close_ms` says when the
   next bar closes.
3. `{"action": "advance", "receipt": "...", "observation": ...}` adds that bar once it has
   closed. For a grid send `venue`, `pair`, `timeframe` and `frames` holding just that bar, with
   its book for a depth-limited grid. For a basket send `venue`, `timeframe` and `series`, with
   just that bar of every market, each in a list of one. A basket observation that misses a
   market, adds one, sends two bars or bars from different times is refused. For a margin plan
   send `venue`, `pair`, `timeframe`, `frames` and `marks`, each holding just that bar, and
   `rates`, holding the rate due at that bar's open or nothing when none is due. A missing,
   early, late, repeated or extra mark or rate is refused, so each carry time is charged once.
   Times are bar openings in milliseconds.
4. `{"action": "close", "receipt": "..."}` stops buying. Each holding sells from the first bar
   that opens after the request. A basket sells every asset at that bar's open, as `manual_exit`,
   except one that opens at or below its stop, which sells there as `stop`. A margin position
   pays or receives any carry due at that open, then closes at the trade open as `manual_exit`,
   buying a short back or selling a long, unless its opening mark liquidates it or the open
   passes its stop first. Keep sending bars until the account reads `closed`: a depth-limited
   sale waits for bids that were not there before.

Every answer has `revision_id`, `status` (`active`, `closing` or `closed`), `receipt`,
`next_close_ms`, `blocked` (the last bar could not buy) and `result`, the grid, basket or margin
replay's result over every bar so far. Until a close sells, a basket's result is exactly the
basket replay of the account's bars with the bars that could not buy as `frozen_ms`, with `mode`
reading `forward_paper`. A margin account's result is the margin replay of its bars, marks and
rates in the same way. A close has no one-shot equivalent: the bar it sells on reads `close`.
A receipt is good for one change. After a refusal or a conflict, read the account again before
the next step.

## When a bar may buy

A bar's buys wait from the moment it opens, so a freeze during the bar must stop them even if
you send the bar later. The account therefore checks the entry freeze when it starts and at
every step, and records when it looked and the freeze generation it saw. The generation
changes on every freeze and every release. A new bar may buy only if:

- the newest check taken at or before the bar opened found entries not frozen, and the
  generation has not changed since;
- it is the latest closed bar by this computer's clock and no close was requested;
- with paper loss limits set, every limit stays clear with the bar's sales counted, and, if
  the account's currency has a limit, the bar closed no longer ago than the price age.

These are checked again when the step is saved. Otherwise the bar still counts and its sales
and stops still fill, but it buys nothing. In practice:

- The bar open at the start buys only if you started in its first millisecond. The next one
  can.
- A freeze engaged and released while a bar is open stops that bar's buys, even if the step
  for the bar before it was sent after the release.
- After a release, buying resumes from the first bar that opens after your next step.
- If you send every bar a minute after it closes, the account still buys. Each bar relies on
  the check from the step you sent a minute after the bar before it opened, so a freeze engaged
  and released within one bar's time stops the buys of at most three bars.
- A bar sent after downtime can only sell.

For a margin plan, these rules decide whether a bar may open a new short or long. Buying a short
back or selling a long only reduces the position, so carry, liquidation at the mark, the stop,
the exit signal and a close happen on every bar, frozen, late or closing. Where this guide says a
bar can only sell, a margin bar can only reduce. A liquidated account stays open, and a later
entry signal may open a new position under these same rules.

These rules trust this computer's clock. A clock that runs behind lets a bar rely on a check
taken after it opened, by as much as the clock is behind. A clock set back between steps never
records a check before an earlier one. A clock set ahead records its checks at the time it
shows, so once it is corrected the account can only sell until real time passes the last check
it recorded.

## During an entry freeze

A freeze stops an account's new buys: starting an account is refused, and a bar sent while
entries are frozen opens nothing new, so a grid's resting buy cannot fill. It closes nothing. On
each bar you send, a grid's target sales, stops and signal exits still fill, and so do a
basket's rebalancing sales, stops and signal exits. A margin account's frozen bar opens no new
short or long, but carry, liquidation, its stop and its exit signal still act. A close request
is still accepted: from the next bar it sells the holdings, or closes a margin position by
buying a short back or selling a long, as described under [Commands](#commands). A maker
account's step during a freeze cancels its bid as `frozen` before reading the book, and its
offer still sells; a close cancels both quotes, and each later book sells what is held into the
bids it shows.

The banner's **What continues?** lists each account that holds something or holds cash back for
a resting buy, under **Forward paper accounts**: its kind, venue, markets, status (`active`
reads **running**, `closing` reads **close requested**), the exact quantity of each asset it
holds and the cash held back, in the account's currency. It shows no price, cost or result. The
list reads every account file whole, as read, advance and close do, but it replays nothing,
takes no lock and writes nothing. A file that fails the checks those commands make, even one
that holds nothing, or a folder that cannot be listed makes the whole summary unavailable
instead of shortening the list. On Windows, a step or close that saves while the list is reading
that file answers `forward_busy`, or `maker_busy` for a maker account; retry it.

A margin account's row shows the size and side of its position, such as `holds 0.5 BTC short`,
and no cash held back, since it never holds any. While one is listed, a line adds that a margin
account opens no new short or long during a freeze and that its stop, exit or close buys a short
back or sells a long.

A maker account's row shows the units it holds and the cash its resting bid holds back. While
one is listed, a line adds that a maker account moves only when you step it, on recorded books
rather than bars, that each step during a freeze cancels its bid while its offer still sells,
and that a close cancels both quotes, then sells into the bids later books show.

## In paper risk

Paper risk shows each account as its own pool, valued at its own last closed bar, or a maker
account at the best bid of its last book, under the same age rule as the shared marks. Its bars
and books never price anything else, and its gains never offset another pool's loss.

A basket is one pool with one position for each asset it holds, showing that asset's open
amount, each valued at its own market's last close. Open cost is what the units still held
cost, the oldest sold first, without fees. Every market's bar closes at the same time, so the
prices go stale together. If any of them is stale or unknown, the whole pool has no value and
reads stale or unknown: gains in one asset are never counted without the others.

A margin account is one pool with at most one position. Its quantity is the position's size,
never negative, and its side says which way it faces, such as `BTC short`. Cash is what the
account holds apart from its collateral, so a short's borrowed proceeds are never cash. Open cost
is the margin the position posted, without fees. The position is worth its isolated collateral
at the last mark you sent: what a close there would return before fees. The paper result is
therefore the account's equity less its starting cash.

A liquidation, or a stop or close filled at a price past the collateral, can leave a loss
beyond it. That loss shows only in the account's result, as `uncovered`, and never in paper
risk: the account never pays it, so it is not in cash, the open value or the paper result, as
in the one-shot replay. The account has then lost the margin the position posted and its
opening fee. A loss limit in that currency counts this loss less any earlier gain of the same
account. A gain elsewhere in that currency, such as a paper wallet's, also offsets it, though
another forward account's gain never does, so the limit trips only if what remains reaches it.

Paper risk reads only an account's first line, its head, and checks it against the file's size.
If a head cannot be read, paper risk says forward paper accounts are unavailable and every loss
limit reads as unknown, which freezes new entries while a limit is set. Damage further into the
file, behind an intact head, shows when a command reads the whole file: read, advance and close
refuse it with `forward_account_unreadable` (`maker_account_unreadable` for a maker account),
and the freeze summary is unavailable while entries are frozen. Until you retire that account,
paper risk keeps showing the pool its head records. The file is never repaired or reset for you.

## With a paper loss limit

A grid, basket or margin account is valued only at the close of the last bar you sent (for a
maker account, see [Maker accounts](#maker-accounts)). With a paper loss limit in its currency,
an account that holds anything goes stale once that close is older than the limit's price age:
300 seconds unless you change it, against a shortest bar of 1 hour. The limit is then stale, and
the next loss check freezes every new entry in this home, live ones included, until you send the
next bar and release the freeze in **Operations → Release entry freeze**. A bar you send later
than the price age after its close buys nothing, and while the account holds it freezes entries
at once.

To avoid this, set the price age (`max_age_seconds`, see [Global paper loss](global-paper-loss.md))
longer than one bar plus your usual delay in sending it: for example 4,500 seconds for 1-hour
bars sent up to 15 minutes late. The price age applies to every paper price, so a longer one
also lets older spot closes and bids count as current.

## Retiring an account by hand

There is no command to delete an account yet. To retire a stuck or damaged one, stop the
workstation and delete `run/forward-v1/<revision_id>.json` in the Krellbot home, with any
`<revision_id>.<random>.tmp` file beside it. This loses the account's bars, fills, holding and
receipt. Its pool leaves paper risk, so the loss limits stop counting it, including any loss it
realized. Start the workstation and release the freeze if it is engaged. The revision can then
start a new, flat account. A maker account's file is `<account_id>.json` instead, named by the
`account_id` its answers carry, with any `<account_id>.<random>.tmp` file beside it. This loses
its books, fills, holding and receipt, and its pair can then start a new, flat account.

## Read a forward account in the paper risk dashboard

Grid cash includes the money planned for outstanding bids. **Planned for bids**
includes fees and excludes sells. **Available** leaves those funds out. For
example, with 360 in cash and 40 planned for a bid, 320 is available.
Requesting a close cancels the bid and restores available cash to 360.
Open cost is the remaining holdings' purchase cost before fees. The result
after fees includes charges exactly once.

A margin account separates the original **Margin posted**, **Collateral after
carrying charges** and **Collateral at last mark**. The middle value can be
negative even when the marked position still covers maintenance. Older account
receipts do not have that field. **Unknown** stays until the next accepted step
writes the new balance. The marked value continues to follow price freshness.

## Enter the next close with fields

Use **Read account** after returning to the saved revision, then choose **Enter observed fields**.
Check the venue, market,
interval, UTC opening time and next close. Fill in the observed open, high, low, close
and volume for each named pair. The form keeps decimal text and starts each step empty.
**Process next close** submits exactly one observation under the displayed account
receipt. Check the confirmed account result before continuing.

- For baskets, provide every leg. The account supplies the same opening time for all.
- For margin, include the mark candle separately. The rate field appears when the
  account's carrying calendar requires it. Enter the signed fraction for funding and a
  nonnegative fraction for borrow. A fraction of 0.001 represents 0.1%.
- For depth grids, give bids and asks separately. Use price, a space and size on each
  line. Sort from the best level outward. Enter **none** only for a known empty side.
  A missing observation cannot establish zero depth.

Use **Enter observation as JSON** for the original manual input path. Switching
input modes clears partial values. Both paths use the same server validation.
The account response includes a read-only `next_input` description. An update cannot
replace it. A closed account has no next input.

## Refusals

The grid routes' shared checks answer first, in this order: 403 for a foreign host or origin or
a missing session or CSRF token; 404 `draft_not_found` for a malformed revision id; 400
`invalid_request` for query parameters or a body that is not `application/json`; and 413
`recording_too_large` past 1 MiB. A start also needs the saved revision to be a validated grid,
basket or margin plan (`draft_not_found`, `grid_not_validated`, `basket_not_validated`,
`margin_not_validated`, or `grid_revision_unreadable` when the saved revision cannot be read at
all). A basket must also be one the engine can run, whatever its bars: `forward_plan_refused`
when its markets, targets and account cap do not fit together. After the start the account keeps
its own copy of the plan, so editing or deleting the draft changes nothing.

Every refusal leaves the account as it was and carries a fixed code:

| Status | Code | Meaning |
| --- | --- | --- |
| 400 | `invalid_forward_command` | Not one of the four commands with exactly its fields |
| 400 | `invalid_forward_observation` | Not a valid recording, the wrong market, not exactly the next bar of every market, a margin bar without exactly its mark and the rate due at its open, not closed yet, a start that does not end at the latest closed bar, or a basket or margin bar whose amounts need more digits than its exact ledger holds |
| 404 | `forward_account_not_found` | This revision has no account |
| 409 | `forward_account_exists` | This revision already has one |
| 409 | `forward_plan_refused` | A basket whose markets, targets and account cap do not fit together: markets in two quote currencies or naming one asset twice, a target with no market, a market with no target, a pair the engine cannot read, or asset weights over the cap |
| 409 | `forward_entries_frozen` | A start while entries are frozen |
| 409 | `forward_receipt_stale` | The account changed since that receipt |
| 409 | `forward_close_requested` | A close was already requested |
| 409 | `forward_account_closed` | The account is closed |
| 409 | `forward_history_full` | 100,000 bars of any market, 1,000,000 book rows or 100,000 fills |
| 409 | `forward_replay_changed` | This version replays the account's bars differently |
| 409 | `forward_busy` | Another entry change holds the freeze lock, or on Windows a reader holds the file open or the file is read-only; retry after a second |
| 500 | `forward_account_unreadable` | The account file fails its checks |
| 500 | `forward_account_unwritable` | The account could not be saved |

An account that comes within 1% of a history limit closes itself: that bar makes no new entry,
and from the next bar it sells its holdings or closes its margin position, as after a close
request. A bar that would take the account past these limits, or its file past 128 MiB or its
head past 64 KiB, is refused and changes nothing. Bars go in order, so if the next bar cannot fit,
nothing the account still holds, such as a depth-limited sale still waiting for bids, can sell or
close, and the holding goes stale. With a paper loss limit in its currency that
freezes new entries: retire the account as described in
[Retiring an account by hand](#retiring-an-account-by-hand). Each step replays every bar since
the start, so it takes longer as the account grows (see the ADR).

On Windows a step can save the bar without its buys even when they were allowed: if a reader
holds the file open when the step's buying version replaces the one that only sells, the
selling version stays and the answer reads `blocked`. A read-only account file answers
`forward_busy` to every step until you clear its read-only attribute.

A basket or margin bar whose amounts need more digits than the exact ledger holds is refused.
Sent again once it is no longer the latest closed bar, it can only sell, or reduce a margin
position, which may need fewer digits. If it is still refused, the account cannot move past that
bar: retire it as described in [Retiring an account by hand](#retiring-an-account-by-hand).

## Maker accounts

A maker account rests the [quote replay](maker-replay.md)'s one bid and one offer on a Coinbase
or Kraken pair, and keeps them from one recorded book to the next, across restarts. The pair must
be one the local recorder supports and Krellbot reads as one base and quote: a Kraken symbol that
reads two ways, such as SHIBUSD or XRPRLUSD, has no maker account. Each pair has at most one, and
on Kraken a legacy key and its short name, such as XXBTZUSD and XBTUSD, are one pair. The account
keeps the spelling it was started with and reads only the books recorded under it, so keep
recording that spelling until the account reads `closed`. Its base and quote are read once, at
the start, so a later version that reads pairs differently still finds and values it as it
started. It starts flat with the cash you enter and never touches a paper wallet. Its fills are
estimated from recorded books: they are not real fills, live evidence or a measure of market
performance. The place in line and the size really available are unknown, and only size a
recorded book shows can fill a quote. See [ADR 1012](adr/1012-forward-maker.md) for the design.

Send each command as a JSON `POST` of at most 4,096 bytes to `/api/v1/paper/forward-maker`, with
the workstation session, its CSRF token and its own origin. Each command names the `venue` and
`pair` and has exactly these fields:

1. `{"action": "start", "venue": ..., "pair": ..., "settings": ...}` opens the account. The
   settings are the replay's `cash`, `quantity`, `max_inventory`, `lifetime` and `reprice_bps`,
   with its limits. It needs a book recorded in the last 30 seconds, and that book places
   nothing. Starting is refused while entries are frozen, and when the pair already has an
   account under either Kraken spelling, whatever its settings.
2. `{"action": "read", ...}` returns the account. Keep its `receipt`.
3. `{"action": "advance", ..., "receipt": "..."}` reads the newest book recorded under the pair
   the account started with, if it is newer than the last one read. It never takes a book from
   you.
4. `{"action": "close", ..., "receipt": "..."}` cancels both quotes at once. Each later book
   sells what is held into the bids it shows, best first, at their own prices, only size not
   already taken, and buys nothing. Keep stepping until the account reads `closed`.

Every answer has `account_id`, `status`, `receipt`, the `quotes` resting, `cash`, `inventory`,
the cash and units the quotes hold back, `open_cost`, `realized_after_fees`, `books_read`, the
`last_book` and the last `step`, with its book, events and fills. `step.gap` says the book did
not follow the last one, and `step.blocked` that it could not bid.

Every book needs its own step. A book follows the last one only if it is the next row the
recorder kept for the pair, is not marked late, came under 30 seconds after it, shows a higher
exchange sequence on Coinbase, repeats no reply of the last 63 books, across a gap too, and the
last book is still recorded as it was read. Otherwise, as after a missed book, a gap row, a new
recorder archive or a pruned or edited recording, both quotes are cancelled as `gap` before the
book is read, and the book then quotes again under the rules below. A day boundary changes nothing.
From the start until the first gap or close, the account's books, events, fills and balances
are exactly the quote replay's over the same books with the books that could not bid as
`frozen`, apart from the replay's `end_of_window` cancels.

A book may bid under the rules for a bar, with the book's recording time for the bar's open: it
must be under 30 seconds old, the freeze generation unchanged since a check taken at or before
it was recorded, no close requested, every paper loss limit clear with its sales counted, and
the book within the price age of any limit in the account's currency. These are checked again
when the step is saved. Otherwise the bid is cancelled as `frozen` before the book is read and
no bid is placed, but the offer still sells.

In paper risk the account is one pool, named by its kind and the start of its `account_id`, and
valued at the best bid of the last book read (`Bid`) under the same age rule. A stale bid
refreshes only when a step reads a newer book. Open cost is what the units still held cost,
oldest first, without fees. A closed account has no position, and its realized result still
counts in the loss limits. One account's gain never offsets another pool's loss. As with every
forward account, the paper risk and loss limit rules above apply.

With a paper loss limit in its currency, an account that holds units goes stale once the last
book it read is older than the limit's price age: 300 seconds unless you change it. The recorder
keeps a book every 15 seconds, but nothing steps the account for you. The limit is then stale,
and the next loss check freezes every new entry in this home, live ones included, until a step
reads a current book and you release the freeze in **Operations → Release entry freeze**. While
an account holds units, step it at least once per price age, or close it and step it until it
reads `closed` before you leave it or stop the recorder.

An account reads at most 10,000 books. Within 1% of that it closes itself, cancelling its quotes
as `history_limit`, and later books sell what it holds. Each step rewrites the whole file, about
1.1 KB a book, and a step that may bid writes it twice (see the ADR). To change the settings or
retire an account, stop the workstation and delete `run/forward-v1/<account_id>.json`, with any
`<account_id>.<random>.tmp` file beside it, as for other accounts. A version of Krellbot without
maker accounts cannot read their files: paper risk then reports forward accounts unavailable and
every loss limit unknown, so retire them before going back to one.

On Windows a step can save the book without its bid even when entries were allowed: if a reader
holds the file open when the version with the bid replaces the one without it, the version
without the bid stays and the answer reads `blocked`. A read-only account file answers
`maker_busy` to every step and close until you clear its read-only attribute.

Every refusal leaves the account as it was. The shared checks answer first: 403 for a foreign
host or origin or a missing session or CSRF token, 400 `invalid_request` for query parameters or
a body that is not `application/json`, and 413 `maker_request_too_large` past 4,096 bytes.

| Status | Code | Meaning |
| --- | --- | --- |
| 400 | `invalid_maker_command` | Not one of the four commands with exactly its fields, a pair the recorder does not support, a start on a pair that reads as more than one base and quote (SHIBUSD, XRPRLUSD), or settings outside the replay's limits |
| 404 | `maker_account_not_found` | This pair has no account |
| 409 | `maker_account_exists` | This pair already has one, under either Kraken spelling |
| 409 | `maker_book_unavailable` | The newest row recorded under the pair the account started with (for a start, the pair sent) has no readable book or is stamped ahead of this computer's clock, or a start's book is 30 seconds old or more |
| 409 | `maker_no_new_book` | Nothing newer than the last book read has been recorded under the pair the account started with |
| 409 | `maker_entries_frozen` | A start while entries are frozen or a paper loss limit holds them |
| 409 | `maker_receipt_stale` | The account changed since that receipt |
| 409 | `maker_close_requested` | A close was already requested |
| 409 | `maker_account_closed` | The account is closed |
| 409 | `maker_history_full` | The account has read 10,000 books |
| 409 | `maker_fill_model_changed` | This version fills the account's quotes differently. While it holds units, a paper loss limit in its currency freezes new entries once its last book goes stale: step or close it with the version that opened it, or retire it as described in [Retiring an account by hand](#retiring-an-account-by-hand). Even once it is closed, its file makes the freeze summary unavailable while entries are frozen, until you retire it |
| 409 | `maker_busy` | Another entry change holds the freeze lock, or on Windows a reader holds the file open or the file is read-only; retry after a second |
| 500 | `maker_account_unreadable` | The account file fails its checks |
| 500 | `maker_account_unwritable` | The account could not be saved |

## Start with market data fields

Once a grid, basket or margin plan is validated, open **Forward paper account** and
choose **Enter starting data**. Check the saved interval and instrument. Choose the
market for a grid with more than one option. Enter starting quote cash and trading
fees in basis points. Enter zero explicitly for a fee-free scenario.

Paste consecutive candle rows without a heading, one per line, in this order.

```text
opening_utc_ms,open,high,low,close,volume
```

Use 2–2048 rows ending at the latest closed bar. Include enough observations for
the indicators. Keep the full request within 1 MiB. Each basket series must contain
the same opening times. Enter mark candles independently for a margin account.

For a depth grid use one row per level, sorted best first, with both sides for every
candle. The book timestamp is the candle's closing time. Here is a synthetic example
showing a single bid and a known empty ask side.

```text
3600000,bid,10,2
3600000,ask,none
```

For a margin account enter the contract lot, settlement currency, maximum leverage,
maintenance and liquidation charges, and the number of bars between rates. Enter one
line per rate with the opening timestamp, a comma and the fraction. The first row
sets the carrying calendar. Include every due rate and at least one in the warm-up
window. Confirm that you checked the public terms. Krellbot checks consistency
but cannot independently verify your data source.

Review the inputs before starting. The account is local and retains its opening
settings. Switching to JSON clears partially entered values.
