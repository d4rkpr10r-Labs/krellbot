# 0619 · Keep each Polymarket paper run on the condition and token pair it is committed to

## Context

A Polymarket market ID can be listed again with another condition or another pair of outcome tokens. A check
already compares its book reads with its own market read: a mismatch leaves a holding unvalued (ADR 0606).
Nothing compared one check with the next. A waiting decision or a new buy could then fill on the replacement, a
held position could take its price from the replacement's bids, and a result could be paid on whichever condition
the listing named. Every run of a market shares its observed bid, so a second run could publish the replacement's
bid before the ledger refused its order.

## Options

Refusing a buy whenever a book read in the same check names another token would reverse ADR 0606, and would still
miss changes between checks and across a restart. The ledger stores no token identity. Every paper run, scheduled
check and replay reaches it through the run's tick, so the tick is where to check. Runs saved earlier have no
pair. Taking the current listing could adopt a replacement without saying so. Refusing all of them would withhold
results from positions bought with v1.0.0-beta.3 or earlier, which recorded no pair.

## Decision

The pair is the comparison digest a check already records: provider, market ID, condition ID, protocol version,
and the YES and NO token IDs. A run saves its pair once, in one write transaction with no network read, before any
forecast evidence, settlement, book read or order of that check. Every later check must read the same pair.
Otherwise it refuses with `market_identity_mismatch`: it drops a waiting decision, buys and pays nothing, and
records an unknown price for a position it holds. With a loss policy, that price freezes entries (ADR 0604). The
run continues when the listing shows its pair again, and a result is then paid once, even during a freeze. A read
without a pair, or a damaged saved pair, refuses with `market_identity_unverified`.

Until it saves one, a run takes its pair from its own records. One that holds or ordered anything takes the pair
recorded by the checks behind its orders. If they recorded none, every pair its checks recorded counts. With none
at all, it takes the pair this check reads. Other runs never block it. Any other run keeps the pair its checks
recorded, apart from checks refused for identity, and takes the pair it reads when it recorded none. It saves that
pair only if no other run of the market keeps a different pair or holds a position whose pair cannot be proved. A
holding without a filled order, a missing or unreadable check, a damaged pair, or two different pairs refuse with
`market_identity_unverified`. Nothing is saved, the position reads unknown, and nothing is paid until the records
are restored. Kalshi runs, and clients that read no token pair, bind nothing.

## Consequences

Binding reads the paper ledger once and scans the saved runs inside the write transaction, once per run or at
each check while a run cannot be bound. On a home with 10,000 runs and 30,000 ledger rows it took 355 ms. Of that,
289 ms is one ledger read like the one each check already makes under the same lock when it funds the run. A run
stays refused after its pair changes, and so does a new run of that market while another run keeps the old pair.
A protocol migration that issues new token IDs for the same condition is refused the same way. A position bought
before checks recorded pairs, and not checked since, takes the pair its first check reads. A replacement before
then cannot be detected.

## Reversal

The pair is an optional field on the run's saved state. Earlier releases keep it and ignore it. Removing the check
restores the earlier behaviour and changes no strategy, decision, fill or ledger row. Keep it while any affected
position is open.
