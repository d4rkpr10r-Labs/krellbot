# Forward paper accounts

A forward paper account runs one validated grid, basket or isolated margin revision on bars you
send, one closed bar at a time. It has its own quote cash and holdings, apart from every paper
wallet and from the paper engine's forward paper ledger. A basket's markets all share that one
cash balance. A margin account holds at most one short or long position, with its collateral kept
apart from its cash. There is no timer, venue, key, order or real money: the account moves only
when you send the next bar. See [ADR 1011](adr/1011-forward-paper.md) for the design.

## Review the plan first

Open the saved revision in **Strategies**. Below the editor, **What this revision trades** opens
with **Before this paper run**. For a grid it lists each level's buy, target and share of the
grid's cash (its `max_account_pct` of the starting cash), how a level fills and its stop.
For a basket it lists the targets, the drift band and the stops. Both say when an account bar
may buy and what can be lost. A margin plan, which it does not read, shows **Unknown**, as does
any plan it cannot state exactly. The review starts nothing: the account still checks the
revision and every bar. See [ADR 1116](adr/1116-forward-plan-review.md).

## In the workstation

The account panel is on the same page, in the editor. Once a grid, basket or margin revision
is validated and has no edits since it was saved, **Run this strategy** shows its replay and,
below it, **Forward paper account**, which reads nothing until you choose **Read
account**. With no account yet, it offers the start: paste or choose a file holding the
recording the replay takes, without `frozen_ms`, that ends with the bar that closed most
recently. Then it shows when the next bar opens and closes. Send that one bar once it has
closed; **What to send for each bar** lists its fields. The panel cannot say whether a margin
account's next bar needs a carry rate: work it out from the contract terms you started it with.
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
is still accepted: from the next bar it sells the holdings, or closes a margin position by buying
a short back or selling a long, as described under [Commands](#commands).

The banner's **What continues?** lists each account that holds something or holds cash back
for a resting buy, under **Forward paper accounts**: its kind, venue, markets, status
(`active` reads **running**, `closing` reads **close requested**), the exact quantity of each
asset it holds and the cash held back, in the account's currency. It shows no price, cost or
result. The list reads every account file whole, as read, advance and close do, but it replays
nothing, takes no lock and writes nothing. A file that fails the checks those commands make,
even one that holds nothing, or a folder that cannot be listed makes the whole summary
unavailable instead of shortening the list. On Windows, a step or close that saves while the
list is reading that file answers `forward_busy`; retry it.

A margin account's row shows the size and side of its position, such as `holds 0.5 BTC short`,
and no cash held back, since it never holds any. While one is listed, a line adds that a margin
account opens no new short or long during a freeze and that its stop, exit or close buys a short
back or sells a long.

## In paper risk

Paper risk shows each account as its own pool, valued at its own last closed bar under the
same age rule as the shared marks. Its bars never price anything else, and its gains never
offset another pool's loss.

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

Paper risk reads only an account's first line, its head, and checks it against the file's
size. If a head cannot be read, paper risk says forward paper accounts are unavailable and
every loss limit reads as unknown, which freezes new entries while a limit is set. Damage
further into the file, behind an intact head, shows when a command reads the whole file: read,
advance and close refuse it with `forward_account_unreadable`, and the freeze summary is
unavailable while entries are frozen. Until you retire that account,
paper risk keeps showing the pool its head records. The file is never repaired or reset for
you.

## With a paper loss limit

An account is valued only at the close of the last bar you sent. With a paper loss limit in
its currency, an account that holds anything goes stale once that close is older than the
limit's price age: 300 seconds unless you change it, against a shortest bar of 1 hour. The
limit is then stale, and the next loss check freezes every new entry in this home, live ones
included, until you send the next bar and release the freeze in **Operations → Release entry
freeze**. A bar you send later than the price age after its close buys nothing, and while the
account holds it freezes entries at once.

To avoid this, set the price age (`max_age_seconds`, see [Global paper loss](global-paper-loss.md))
longer than one bar plus your usual delay in sending it: for example 4,500 seconds for 1-hour
bars sent up to 15 minutes late. The price age applies to every paper price, so a longer one
also lets older spot closes and bids count as current.

## Retiring an account by hand

There is no command to delete an account yet. To retire a stuck or damaged one, stop the
workstation and delete `run/forward-v1/<revision_id>.json` in the Krellbot home, with any
`<revision_id>.<random>.tmp` file beside it. This loses the account's bars, fills, holding and
receipt. Its pool leaves paper risk, so the loss limits stop counting it, including any loss
it realized. Start the workstation and release the freeze if it is engaged. The revision can
then start a new, flat account.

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
