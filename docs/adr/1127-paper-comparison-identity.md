# 1127. Keep comparison evidence with its paper run

## Context

A paper strategy can stop and restart in one second. Journal ticks have
second precision. Filtering by market, pack ID and time let the earlier
run's rejected decision appear on the new run. A link also survived if
the two runs used the same pack, data and bar.

## Options and decision

Changing journal records would alter historical evidence. Comparing
pack bytes alone cannot distinguish two starts of the same revision.
Write the existing local arm number into version 2 of the optional
tick supplement, protected by the same body digest as the journal key
and pack hash. Leave the directory and filenames stable. Keep reading
version 1. A v2 record requires a valid arm number.

Exclude ticks verified for a different pack or run before calculating
the interval. If a tick shares the start second of a later numbered run
and lacks verified ownership, keep the timestamp as unknown. Suppress
the paper signal, orders and explanation there. The first numbered run
has no earlier numbered run. Unnumbered records and other timestamps
retain the original journal time checks. A scheduled buy already carries
its own run number, checked with its budget receipt.

Bind new comparison windows and links to a hash of the market, pack
digest, start second and arm number. Keep the unpaged response shape.

## Consequences and reversal

A write failure cannot change an order. Earlier links without a run hash
can require reopening the comparison. A digest detects mismatched records,
not authorship. To reverse, stop emitting v2 and new link hashes, keep the
v2 reader and withhold attribution at ambiguous boundaries.
