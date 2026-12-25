# Replay two-sided quotes

This replay rests a hypothetical bid and offer on recorded Coinbase or
Kraken books and follows them through the books after. It starts from the
cash and units you enter. It never reads or changes a paper wallet, run or
order, and it fetches nothing. It estimates from recorded books what could
have filled. It is not a record of real fills and not a measure of market
performance.

Choose 2 to 64 consecutive observations from the pair's latest 64. An
authenticated local session sends this JSON to
`POST /api/v1/paper/maker-replay` with the usual session, CSRF and Origin
checks:

```json
{"venue":"coinbase","pair":"ETH-USD","first":1,"last":7,
 "cash":"1000","inventory":"1","max_inventory":"3","quantity":"2",
 "lifetime":4,"reprice_bps":1000,"frozen":[]}
```

- `cash` is in the quote currency, with up to 18 decimals. `inventory`,
  `max_inventory` and `quantity` are units with up to 8 decimals, because
  fills come in whole lots of 0.00000001. All four have 1 to 12 digits
  before the decimal point, leading zeros included, and no sign or exponent.
  A decimal point needs at least one digit after it.
- At most one bid and one offer rest at a time. A new quote joins the best
  bid or best ask of the book it is placed on, behind all the size shown at
  that price.
- A bid reserves its whole cost and fee, and shrinks to stay within
  `max_inventory`. If cash cannot cover the whole bid, none is placed. An
  offer reserves units already held. No bid is placed at or above the
  resting offer, and no offer at or below the resting bid.

## How a quote fills

- A quote fills only from books after the one it was placed on. It fills at
  its own price, from opposing size shown at or beyond that price. Recorded
  books are never crossed, so that size also shows that nothing was left
  ahead of the quote.
- `queue_ahead` is the most recorded size that can still be ahead of the
  quote. It drops to the size shown at the quote's price, or to zero when a
  book shows no size at that price inside its shown levels. It never grows,
  so size that arrives later stays behind. A price beyond the deepest shown
  level tells nothing, and the bound stays as it was.
- Size taken stays spent while its price is shown, so the same displayed
  size never fills twice. Only an increase is new size. A spent price
  missing inside the shown levels is cleared. One beyond the deepest shown
  level stays spent.
- Each fill lists the levels it took and the digest of the book that showed
  them. The fee is the paper taker rate (120 bps on Coinbase, 40 on
  Kraken), exact, with no rounding. Trades between books are not recorded,
  so they never fill a quote.

## Cancels, expiry and freezes

- After each book, a quote is cancelled at the last book (`end_of_window`),
  expires after `lifetime` later books (1 to 63), or is cancelled
  (`reprice`) when the best price on its side has moved by at least
  `reprice_bps` of its price (0 to 10,000; 0 follows every move). A cancel
  takes effect at once. A replacement gets a new order number and can fill
  from the next book.
- Add sequence numbers to `frozen` to withdraw the bid before those books
  are read and place no bid on them. Offers still sell held units.
- Events are `placed`, `queued`, `partially_filled`, `filled`, `cancelled`
  with its reason, and `expired`. Within one book the order is: the freeze,
  what each resting quote found in the book, the cancels and expiries, then
  new quotes, the bid before the offer each time.

A gap, a late read, books two intervals or more apart, a repeated book, a
book out of order in time or exchange sequence, or an unreadable, crossed
or one-sided book refuses the whole window. Only the chosen rows are read,
so an unreadable row outside the window does not block it.

The receipt lists each book with its digest, every event and fill, and the
cash, units and reservations after every book. SHA-256 digests bind the
books, events, fills, balances and the whole receipt. It reports no profit
or loss. A body over 4,096 bytes gets 413 `maker_request_too_large`, an
invalid scenario 400 `invalid_maker_scenario`, and a window that cannot be
replayed 409 `maker_books_unavailable`.
