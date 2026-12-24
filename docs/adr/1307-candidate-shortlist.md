# 1307 · Candidate titles never certify the contract

**Context** A trader comparing related events needs to see inversions and transaction costs before deciding whether a pair merits review. Similar titles can hide a changed threshold or opposite payout.

**Options** Use fuzzy titles alone, require exact venue descriptions to discover a pair, or separate a bounded title shortlist from exact local rule review.

**Decision** Version 1 compares up to 16 supplied contracts per venue. Require a shared word, shared words that make up at least half the combined non-boilerplate vocabulary, and equal ordered numbers. Negations do not count as words, so a question and its opposite still pair up. A number keeps its sign, percent and k, m or b scale, so 100k equals 100,000 but not 100. A no-break or other space character in a title reads as a space. Omit explicit ID exclusions and locally rejected exact pairs. Every surviving pair passes through Q-03. A current capture from each venue is also necessary for an existing approval to appear as equivalent. Each capture passes the same checks as a Q-04 leg, from the same code. Those checks compare only the rule text and close time with the reviewed terms, and the source on Polymarket. The timezone, void, settlement and orientation terms, and the Kalshi source, stay declarations.

Orientation is same only for an equivalent pair, and unknown otherwise. A contract has one orientation declaration for every partner, so two declarations prove neither the same bet nor two sides of one bet. "Chiefs win" and "Eagles win" exclude each other, but both can lose. Rule review cannot approve declarations that differ, so no pair reads inverted. Expose inversions without equating them: show both declarations under declared_orientation, and keep a pair whose declarations differ on the list, with orientation blocked.

Show the best ask and modelled taker cost for one venue-minimum order on each outcome, with the fee terms behind it. A zero fee during a Kalshi waiver then shows when the waiver ends. The fee rounds as one paper order does, so it is not a rate per contract. Price-only evidence cannot supply executable size. Missing, unversioned or expired fee terms leave the cost unknown. No exchange-rate assumption, total profit or order instruction exists.

**Consequences** The shortlist favors precision. Cross-language questions, written-out numbers and numbers in a different order may be missed. "5m" reads as five million even when it means five minutes. A common word can nominate a bad match but cannot approve one. Every unapproved pair reads unknown, so a person still decides which sides match. There is no screen yet, only a library function and a local route.

**Reversal** Change the nomination version independently of the Q-03 decisions. Remove the read-only route without changing local rule approvals, saved runs or recorded frames.
