# 1182. Preserve observed mark evidence when recording trading hours

## Context

ADR 1173 added trading hours to held-bid valuation. Including those
hours in observed mark v1 changed the verified bytes for both
ten-market rotations. The key, price and quote time remained the same.

## Options

Changing the rotation reference would discard an existing verification
guarantee. Looking up hours by market alone could apply old terms to a
new quote, even when two observations have identical prices and times.

## Decision

Keep the v1 mark bytes unchanged. For event bids only, store one
versioned companion per mark. Bind the trading hours to the exact
mark bytes and local file identity with a digest. Under the mark writer
lock, atomically stage the later of the depth and market clocks before
retiring the previous proof. Readers consult this pending clock first,
so publishing it both invalidates the quote and records the time a
replacement must beat. Replace the quote and proof, then remove the clock.

If staging fails, atomically replace the quote with a failed check at
the same floor and propagate the error. If an older pending file survives
that fallback, the later failed clock wins. A delayed book alone cannot
restore the old hours. Loss of all writable storage can prevent both
writes and requires operator recovery. Spot marks remain single-file.

## Consequences

The rotation digests and spot format remain stable. Copying or
restoring an event quote may require a new observation. A missing
proof never makes an old quote usable. The companion is a local
consistency check and does not authenticate external data.

## Reversal

A future transactional cache can replace the companion if it preserves
the verified mark format and refuses incomplete or mismatched hours.
