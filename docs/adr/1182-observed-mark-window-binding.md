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
lock, retire any old companion, replace the mark, then publish the
matching proof. Readers verify the binding before using the hours.
An incomplete publication or unmatched pair has no usable price.

The quote time can predate a corrected cutoff. After retiring the old
proof, stage the later of the depth and market observation times in a
temporary per-mark clock file. Remove it only after publication finishes.
If interrupted, treat this clock as a failed check, including on the first
write. A delayed book with older or equal market evidence cannot restore
the superseded hours. If staging itself fails the previous proof is gone,
but the new clock could not be persisted. Spot marks remain single-file.

## Consequences

The rotation digests and spot format remain stable. Copying or
restoring an event quote may require a new observation. A missing
proof never makes an old quote usable. The companion is a local
consistency check and does not authenticate external data.

## Reversal

A future transactional cache can replace the companion if it preserves
the verified mark format and refuses incomplete or mismatched hours.
