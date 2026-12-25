# Forward paper accounts

A forward paper account runs one validated grid revision on bars you send, one closed bar at a
time. It has its own quote cash and holdings, apart from every paper wallet and from the paper
engine's forward paper ledger. There is no timer, venue, key, order or real money: the account
moves only when you send the next bar. See [ADR 1011](adr/1011-forward-paper.md) for the design.

## Commands

Send each command as a JSON `POST` of at most 1 MiB to
`/api/v1/strategies/drafts/{revision_id}/forward-paper`, with the workstation session, its CSRF
token and its own origin, like every other change. Each command has exactly these fields:

1. `{"action": "start", "observation": ...}` opens the account on a validated grid revision.
   The observation has the grid replay's recording shape: `venue`, `pair`, `timeframe`, `cash`,
   `fee_bps` and 2 to 2,048 consecutive `frames` that end with the latest closed bar. Cash and
   fees are fixed from then on. None of these bars buys, and neither does the bar open at the
   start. One revision has one account. Starting is refused while entries are frozen.
2. `{"action": "read"}` returns the account. Keep its `receipt`. `next_close_ms` says when the
   next bar closes.
3. `{"action": "advance", "receipt": "...", "observation": ...}` adds that bar once it has
   closed. Send `venue`, `pair`, `timeframe` and `frames` holding just that bar, with its book
   for a depth-limited grid. Times are bar openings in milliseconds.
4. `{"action": "close", "receipt": "..."}` stops buying. Each holding sells from the first bar
   that opens after the request. Keep sending bars until the account reads `closed`: a
   depth-limited sale waits for bids that were not there before.

Every answer has `revision_id`, `status` (`active`, `closing` or `closed`), `receipt`,
`next_close_ms`, `blocked` (the last bar could not buy) and `result`, the grid replay's result
over every bar so far. A receipt is good for one change. After a refusal or a conflict, read
the account again before the next step.

## When a bar may buy

A new bar may buy only if it is the latest closed bar by this computer's clock, it opened at
or after the start, no close was requested, entries are not frozen, the freeze has not
changed since the last step, and, with a paper loss limit set, every limit stays clear with
that bar's sales counted and the bar is no older than the limit's price age. These are checked
again when the step is saved. Otherwise the bar still counts and its sales and stops still
fill, but it buys nothing. A bar sent after downtime can therefore only sell.

## In paper risk

Paper risk shows each account as its own pool, valued at its own last closed bar under the
same age rule as the shared marks. Its bars never price anything else, and its gains never
offset another pool's loss. If an account file cannot be read, paper risk says forward paper
accounts are unavailable and every loss limit reads as unknown, which freezes new entries
while a limit is set. The file is never repaired or reset for you.

## Refusals

The grid routes' shared checks answer first, in this order: 403 for a foreign host or origin or
a missing session or CSRF token; 404 `draft_not_found` for a malformed revision id; 400
`invalid_request` for query parameters or a body that is not `application/json`; and 413
`recording_too_large` past 1 MiB. A start also needs the saved revision to be a validated grid
(`draft_not_found`, `grid_not_validated` or `grid_revision_unreadable`). After the start the
account keeps its own copy of the plan, so editing or deleting the draft changes nothing.

Every refusal leaves the account as it was and carries a fixed code:

| Status | Code | Meaning |
| --- | --- | --- |
| 400 | `invalid_forward_command` | Not one of the four commands with exactly its fields |
| 400 | `invalid_forward_observation` | Not a valid recording, the wrong market, not exactly the next bar, not closed yet, or a start that does not end at the latest closed bar |
| 404 | `forward_account_not_found` | This revision has no account |
| 409 | `forward_account_exists` | This revision already has one |
| 409 | `forward_entries_frozen` | A start while entries are frozen |
| 409 | `forward_receipt_stale` | The account changed since that receipt |
| 409 | `forward_close_requested` | A close was already requested |
| 409 | `forward_account_closed` | The account is closed |
| 409 | `forward_history_full` | 100,000 bars, 1,000,000 book rows or 100,000 fills |
| 409 | `forward_replay_changed` | This version replays the account's bars differently |
| 409 | `forward_busy` | Another entry change holds the freeze lock; retry after a second |
| 500 | `forward_account_unreadable` | The account file fails its checks |
| 500 | `forward_account_unwritable` | The account could not be saved |

Within 1% of the history limits an account closes itself: the bar that reaches the margin buys
nothing and the next bar sells. Each step replays every bar since the start, so it takes
longer as the account grows (see the ADR).
