# 1173 · Value a held event position only from a bid read during trading hours

## Context

After a paper fill, Kalshi or Polymarket can still list a market as open at
or after its close, or before an opening it postponed. A run that holds a
position reads its book on every check and priced the holding from that read
(ADR 0606). The bid stayed fresh for as long as the listing lagged, so a loss
limit read clear with no price anyone could trade at. New buys, replays,
Discovery and pair evidence already refuse such reads (ADR 1168, 1163, 1167,
1164).

## Options

Storing the trading hours with each mark, and ending its life at the close on
every read, needs a second stored record that must agree with the mark. An
interrupted write, a copied file or an older release can split the two, so
reads would need the mark lock or a digest. Marks saved before would have no
hours: after an upgrade every held position would read unknown and freeze
entries until a release. It would also end a closed market's last bid at the
close, where ADR 0606 keeps it until it ages out.

Saving no price whenever a book is read out of hours is simple, but a listing
that lags its close would then freeze entries at the first check after it,
while a market that reports itself closed keeps its last bid until it ages
out.

## Decision

Check the hours where the run's tick saves a bid. A held or entry bid counts
only while the market record of that check holds its read. That record and
the book must be read at or after the opening and the book before the close,
which is exclusive, as ADR 1164, 1167 and 1168 count reads.

Each check first withdraws the cached bid of that market and side if its
read time falls outside those hours. That covers a bid an earlier release
saved after the close, and one that a later opening or an earlier close now
leaves outside. The withdrawn mark keeps its time and has no price, so only a
newer read replaces it. A book read outside the hours saves nothing. The last
bid read within them stays until it ages out, as a closed market's does.

A market record older than one the position already took may carry
superseded hours. The holding check observes nothing from it, as the ledger
already refuses such a record for a fill (`market_observation_superseded`).

## Consequences

Mark files keep their one v1 format, and no file is added. Spot marks, status,
exposure, loss checks, admission and the scheduler read marks as before,
without a lock or a venue request. A withdrawal takes the mark lock like any
mark write. With a loss limit, one that cannot be saved refuses the check, as
before; without one, that check saves no bid either. Exits and settlement read
no mark: a final still pays once, even under an entry freeze.

Runs on one market share its mark. If one run saves a bid under an older
record while another applies a newer record with an earlier close, that bid
stays until the next check withdraws it or it ages out.

An older release reads a withdrawn mark as unknown. It writes the same files,
and it renews held bids out of hours until this release checks the run again.
A home it wrote keeps such a bid until that check.

## Reversal

Remove the hours check, the withdrawal and the record-age check from the
run's tick. Stored marks need no migration.
