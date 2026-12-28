# 1173 · Value a held event position only from a bid read during trading hours

## Context

After a paper fill, Kalshi can still list a market as open at or after its
close, and either venue can list one before an opening it postponed. A run
that holds a position reads its book on every check and priced the holding
from that read (ADR 0606). The bid stayed fresh for as long as the listing
lagged, so a loss limit read clear with no price anyone could trade at. New
buys, replays, Discovery and pair evidence already refuse such reads (ADR
1168, 1163, 1167, 1164).

Polymarket's `endDate` is different: a market keeps accepting orders after
it. Krellbot reads a Polymarket market as open only while it accepts orders
(`predictions/polymarket.py`).

## Options

Storing the trading hours with each mark, and ending its life at the close on
every read, needs a second stored record that must agree with the mark. An
interrupted write, a copied file or an older release can split the two, so
reads would need the mark lock or a digest. Marks saved before would have no
hours: after an upgrade every held position would read unknown and freeze
entries until a release. It would also end a closed market's last bid at the
close, where ADR 0606 keeps it until it ages out.

Saving an unknown price whenever a book is read out of hours is simple, but a
listing that lags its close would then freeze entries at the first check
after it, while a market that reports itself closed keeps its last bid until
it ages out.

Withdrawing a cached bid in its own lock hold, before the new read is saved,
leaves a moment in which a loss check finds no price. That check engages a
freeze that stays until a release (ADR 0604), though the new read prices the
holding a moment later.

Ending a held Polymarket bid at `endDate`, as buys end, would price a holding
from a bid read before it while sellers still trade at a live one. That bid
would read clear for the age limit, then freeze every entry until settlement.

## Decision

Check the hours where the run's tick saves a bid, and choose them in one
place. A held or entry bid counts only while the market record of that check
holds its read. That record and the book must be read at or after the
opening, as ADR 1167 and 1168 count reads. On Kalshi the book must also be
read before the close, which is exclusive, as in ADR 1164: Kalshi's
`close_time` is when trading ends, and its open status can lag it.

On Polymarket the hours have no end. A book read while the check's current
record says the market accepts orders renews the bid, also after `endDate`,
and `endDate` never withdraws a bid. Polymarket trades until `acceptingOrders`
turns off, so the bid is one a seller could hit. Once the record stops
accepting orders, no book is read and the last bid ages out (ADR 0606). Buys,
replays and studies still refuse after `endDate` (`past_close_time`).

A book read outside the hours never renews a price. The last bid read within
them stays until it ages out, as a closed market's does. A read that finds no
usable bid still records an unknown price, as ADR 0606 does for any book
read: the venue then shows no bid to sell into.

Every check of an open or pending holding with a current market record also
withdraws the cached bid of that market and side if its read time falls
outside the record's hours. It does so whatever the listing says and whether
or not the book could be read. That covers a bid read before a later opening
and, on Kalshi, one an earlier release saved after the close or that an
earlier close now leaves outside. The withdrawal comes after the book read,
in the same lock hold that saves the read, so a loss check sees either the
old mark or the new one. The withdrawn mark keeps its time and has no price.
A read at that time or later replaces it.

A market record older than one the position already took may carry
superseded hours. The holding check observes nothing from it, as the ledger
already refuses such a record for a fill (`market_observation_superseded`).

## Consequences

Mark files keep their one v1 format, and no file is added. Spot marks, status,
exposure, loss checks, admission and the scheduler read marks as before,
without a lock or a venue request. A check takes the mark lock once to save
its read, as before. A check with nothing to save takes it only to withdraw.
With a loss limit, a withdrawal that cannot be saved refuses the check, as a
failed mark write does. Exits and settlement read no mark: a final still pays
once, even under an entry freeze.

After its close, a Kalshi listing that still says open is valued at the last
bid read before the close until it ages out, or reads unknown once a read
finds no usable bid. A listing whose book empties at the close freezes
entries at that check, up to the age limit before one that reports itself
closed would. A Polymarket market that accepts orders after `endDate` stays
priced by its live bid: a loss limit stays clear while that bid holds, and a
collapsed bid breaches it.

With a loss limit, the check that finds a holding stale or unknown freezes new
entries. A release cannot authorize a purchase while that lasts (ADR 0604),
and a price that comes back does not release the freeze: once the holding
settles, is closed or is priced again, a release is still needed.

Runs on one market share its mark. If one run saves a bid under an older
record while another applies a newer record whose hours leave that bid
outside, it stays until the next check with a current record withdraws it or
it ages out.

An older release reads a withdrawn mark as unknown. It writes the same files,
and it renews held bids out of hours until this release checks the run again.
A home it wrote keeps such a bid until that check.

## Reversal

Remove the hours check, the withdrawal and the record-age check from the
run's tick, and the hours argument from `record_mark`. Stored marks need no
migration.
