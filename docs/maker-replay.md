# Replay two-sided quotes

For continuing quotes, use [Forward quotes](forward-paper.md#maker-accounts) for the selected pair.
Check the newest recorded book manually. Reservations carry across checks until a fill, replacement,
expiry or cancellation.

## Replay a recording

This isolated simulation works on recorded Coinbase or Kraken books. It
starts from your scenario's cash and units. It cannot arm orders, borrow
assets or alter a wallet. An account freeze leaves isolated analysis
available. You can model a freeze inside a replay.

In **Paper runs → Spot order books → Record watched pairs**, watch a
market and record at least two distinct books. Open **Replay two-sided
quotes** under the pair. The initial range covers the recent list. Adjust
the sequence bounds, balances, quote lifetime and optional frozen
sequence numbers. Select **Replay quotes** to follow each order number
from opening through its fills or cancellation. Review reserved funds
alongside each balance. **Download replay** saves the complete receipt.
Changing a parameter clears the prior result.

Use two through 64 consecutive observations from the latest 64 for the
market. An authenticated local session sends the following shape as JSON
to `POST /api/v1/paper/maker-replay` with the usual CSRF and Origin checks.

```json
{"venue":"coinbase","pair":"ETH-USD","first":1,"last":5,
 "cash":"1000","inventory":"1","max_inventory":"3","quantity":"2",
 "lifetime":4,"reprice_bps":1000,"frozen":[]}
```

Use decimal strings for cash in quote currency, inventory, maximum units
and requested units per order. Each bid reserves its full cost including
the paper fee. Each offer reserves units already held. At most one quote
per side can rest. A quote shrinks to fit inventory limits. If the whole
bid cannot be funded it stays absent.

- Quotes join the best bid and best ask. A later, strictly crossed opposite
  price supplies size at the resting price. A touch alone leaves the order
  open. Partial executions release only the filled share of the reservation.
- `lifetime` counts later observations through the final eligible match
  (1–63). `reprice_bps` sets the price move required for cancellation and
  replacement (0–10,000 basis points, where zero follows every move).
  A replacement has a new order number. No quote trades against itself.
- Add sequence numbers to `frozen` to cancel and suppress bids before
  comparing those books. Offers can still sell held units. The final
  observation closes all remaining orders and releases reservations.
- Missing, stale, repeated or gapped books invalidate the interval.
  Replayed depth cannot establish queue priority or actual exchange fills.
  Fees use the paper taker rate on both sides. The change in account value
  marks inventory at the best bid before hypothetical exit costs, without
  assuming sufficient depth to exit.

The receipt includes events, fills and ledger balances at every sequence.
Separate SHA-256 digests bind the input books, event order, fills, balances
and complete receipt. No public data is fetched during replay.

Before offering Download replay, the workstation hashes the ordered events,
fills and ledger, then the receipt without its own digest. It uses the same
compact, sorted JSON encoding as the replay engine. If a digest differs or
the browser cannot compute SHA-256, the preview is marked unverified and
download stays unavailable. Matching hashes check internal consistency.
They cannot authenticate the source or verify the original books without
the separate recording.
