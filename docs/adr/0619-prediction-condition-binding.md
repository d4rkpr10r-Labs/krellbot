# 0619 · Keep each Polymarket paper run on the condition and token pair it trades

## Context

A Polymarket market ID can be listed again with another condition or another pair of outcome tokens. A check
already compares its book reads with its own market read: a mismatch leaves a holding unvalued (ADR 0606).
Nothing compared one check with the next. A waiting decision or a new buy could fill on the replacement, a held
position could take its price from the replacement's bids, and a result could be paid on whichever condition the
listing named. The runs of a market share its observed bid, so a second run could publish the replacement's bid
for a position another run holds.

## Options

Refusing a buy whenever a book read in the same check names another token would reverse ADR 0606, and would still
miss changes between checks and across a restart. The ledger stores no token identity. Every paper run, scheduled
check and replay reaches it through the run's tick, so the tick is where to check. Keeping the first pair any check
reads, and letting every run's pair block the others, kept pairs that no book confirmed, and let a run that never
traded refuse every later run of its market. Runs saved earlier have no pair, and positions bought with
v1.0.0-beta.3 or earlier recorded none.

## Decision

The pair is the comparison digest a check already records: provider, market ID, condition ID, protocol version,
and the YES and NO token IDs. Reads that differ only in protocol version are the same pair, because under either
version the adapter reads the same condition's books and result for the same two token IDs. The recorded digest
is unchanged.

A run keeps a pair once a book read in the same check confirms it: both outcome books carry the market read's
condition and token IDs. It saves the pair before the decision or order that read supports. A run saved before
this change takes the pair confirmed by the checks behind its filled or unfinished orders, or by the check that
made its waiting decision. A position whose buying confirmed no pair keeps the first pair a later valuation read
confirms. That happens when v1.0.0-beta.3 or earlier bought it, when an earlier release stopped during the check
that bought it, or when its book was read under another token (ADR 0606).

Every check of a run that keeps a pair must read that pair. Otherwise it refuses with `market_identity_mismatch`:
it drops a waiting decision, buys and pays nothing, and withdraws the last bid of each side it holds, so the
position reads unknown until a read of its own pair. A read without a pair, a damaged saved pair, or records that
cannot prove one refuse with `market_identity_unverified`. Records cannot prove a pair when a position has no
filled order, a check behind an order or a waiting decision is missing or unreadable, or two such checks confirmed
different pairs.

Only a run that holds a position in the market, or has an order there that has not finished, can refuse another
run. While it does, a check of another run that reads another pair, or finds that the holder's records prove none,
refuses with `market_held_by_another_run` before any book read and names the holder in `held_by`. A run that holds
nothing never refuses another, whatever its state. The ledger already lets only one strategy hold a market or have
an unfinished order in it. Kalshi runs, and clients that read no token pair, keep nothing.

## Consequences

A relisting leaves a held position unvalued and unpaid until the market lists its pair again, because the listing
no longer describes what was bought. That is inherent: the position stays in the ledger and nothing discards it.
With a pUSD loss limit, entries freeze, and after each release the next check freezes them again. To trade before
the pair returns, save the loss policy without its pUSD limit and release the freeze. When the pair returns, the
position is valued again and a result is paid once, even during a freeze.

A run that confirmed a pair stays refused on another listing even when it holds nothing, because its forecast was
checked against the earlier books. If it holds nothing, a new run of the market can trade the new listing, whether
or not the earlier run is stopped. A position whose buying confirmed no pair is valued and paid on whatever the
market lists until a valuation read confirms a pair. A relisting before that read goes unnoticed, and a final read
checks no book, so it confirms nothing. Until then the position refuses other runs' checks of any pair.

Each Polymarket check reads the paper ledger once more: 146 ms on a synthetic home with 30,000 ledger rows, 142 ms of
it the ledger read.

Bids are kept per market and side outside the store, so the holder test and a bid cannot change together. A check
already past that test when another run first buys under another pair can still record one bid, or an unknown
price, for the held side before the ledger refuses its order. It stands until the holder's next refusal withdraws it
or a read of the side with a newer book replaces it. A bid also ages out.

## Reversal

The pair is an optional field on the run's saved state. Earlier releases keep it and ignore it. A position that an
earlier release buys under another pair is refused like a relisting when this release runs again. Removing the
check restores the earlier behaviour and changes no strategy, decision, fill or ledger row. Keep it while any
affected position is open.
