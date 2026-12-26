# 1174 · Pay a paper position only from a final in its venue's unit

## Context

A paper run buys only a contract that settles in its venue's unit: USD on
Kalshi, pUSD on Polymarket, from `execution/family_risk.py` (ADR 1168). The
paper ledger still paid a held position from a final that named any unit.
A Kalshi position of 1.75 YES was paid 1.75 from a final that said pUSD.

## Options

Converting is impossible: there is no rate, and the units are never added
together. Skipping the read without a trace would hide the contradiction.
Main already handles a final that contradicts its own clock: the position
reads unresolved, nothing is paid, and a newer coherent read supersedes it.

## Decision

Treat a final in another unit the same way. The ledger is the only place a
paper position settles, and every run, scheduled check and replay reaches
it. A final that names a unit other than its venue's pays and corrects
nothing. The position reads unresolved with `settlement_unit_mismatch`. It
keeps its size, cost and any earlier payout, and its strategy buys nothing.
A newer final in the venue's unit settles it once and records only the
difference from any earlier payout. Only a final must name the venue's
unit: a read before the final pays nothing, so one in another unit is not a
contradiction. Same-time conflicts, repeats, clock contradictions and other
unresolved reasons keep main's rules. As after the other contradictions, a
newer contradictory read gives its own reason, and a newer read before the
final gives a never-paid position its ordinary state. The final still
cancels reservations on its market and closes it to new orders. The ledger
never copies the unit text.

## Consequences

The public data readers always report the venue's unit, so a final they
read settles as before, and the check is a second guard. A position bought
in another unit before ADR 1168 waits for a final in the venue's unit and
is then paid in its account's unit, the one its cash came from. Ledger
rows, receipts and replay results for finals in the venue's unit are
unchanged. Sales, refusals and stored data are unchanged.

## Reversal

To reverse, remove the unit check from the ledger's settlement. Main's
ledger then treats a position this rule left unresolved like one
unresolved for any other reason. The same final read again at the same
time makes it `conflicting_observations`. A newer non-final read makes it
`awaiting_final_correction`, even if it was never paid, and a newer
contradictory read keeps its reason. Only a strictly newer coherent final
settles it, once, whatever unit it names. Cash does not change before then.
