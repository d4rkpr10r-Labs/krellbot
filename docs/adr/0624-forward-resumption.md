# 0624 · Admit entries only after the first post-release account check

## Context

A manual account can be several bars behind. Discarding just one instruction after
release lets the second catch-up bar increase exposure at a price from the freeze.
Authorization and hashing can also outlast a bar, a maker book or a covered mark.

## Options and decision

Skipping missing bars loses reductions and funding. A generation identifies a change
but cannot establish a release timestamp. Use the first account check in the new
generation as the earliest eligible opening. Record that time in the existing
receipt under the entry lock. Keep the highest verified generation even if the home
is restored from an earlier copy. Makers already require a book observed after the
previous check and cancel old bids on a generation change.

Use the earliest applicable market or loss deadline, including other covered
holdings. Price reductions independently. Recheck time immediately before the
atomic write. If a clock regresses or the selected entry expires during serialization,
leave the prior receipt intact. Existing manual exits remain available under a freeze.

## Consequences and reversal

The first check may be later than the actual release. Old accounts without a
resumption timestamp in a nonzero generation start with a reductions-only check.
Committed fills and standalone replay models remain unchanged. To reverse, freeze
the home and drain outstanding positions before retiring the additional receipt
field. Retain all historical receipts and the generation file.

## Maker admission and receipt continuity

On an existing account, price a reduction before evaluating new bids. Retain
that step while the writer checks the generation, shared loss limits and
book age. If the book reaches 30 seconds during admission, valuation or
matching, discard the entry proposal. The reduction can still cancel bids,
release their reservations and settle a previously authorized sale. A stale
start creates no account.

A backward or invalid clock cannot establish a new commit time. Refuse the
request and leave the prior receipt intact. Once a step has been selected,
check its deadline again under the writer lock after serialization. If a
fresh step expires there, refuse the write rather than publishing its fills
or silently switching the already hashed step. Manual close remains available
after the clock recovers.
