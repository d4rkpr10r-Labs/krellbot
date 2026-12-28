# 0618 · Check paper loss right after a manual paper close

## Context

A typed Close of a paper position can take the workstation's paper loss
past its limit, on the exit fee alone. Only the next tick or the next entry
admission ran the loss check, and a run that was just closed may not tick
again soon. Base dust left after the sale also kept an earlier tick's mark.

## Decision

After a paper close that changed something, `run.close_position` runs the
tick's two steps before it answers, still under the venue's tick lock: it
saves the latest closed candle the close read as the pair's mark
(`global_loss.record_close`), then calls `live_gate.check_paper_loss`. The
limits, price age, freeze record and generation are the tick's, so stale or
unreadable loss evidence freezes entries too. With no limit set the mark is
still saved and nothing else happens. A freeze already engaged is left as it
is.

The check runs only after the sale is journaled, so it never delays or
refuses the sale. The close's answer can come up to about 10 seconds later
when local locks are busy, and a tick of the same venue that starts
meanwhile is turned away, as during any close. The close's code, quantities and effect never change. Its
message adds one sentence: the check froze new entries, or the check did
not finish (the entry lock stayed busy within its bound, the freeze could
not be saved, or something failed). Each entry admission checks the limits
again under the entry lock, so a check that did not finish only delays the
freeze. A live close runs no paper check.

Lock order: the venue's tick lock, held throughout as a tick holds it and
never waited for, then the observed-marks lock, released, then the entry
lock, each waited for within 5 seconds. Neither is held across a network
read.

## Receipt

The Close receipt stays with the market, pack and paper arm it was
confirmed for. The session-gated paper status response adds the arm's
number in the `X-Krellbot-Paper-Arm` header, for paper arms only, and is no
longer cached. The JSON body is unchanged. A re-arm of the same market and
pack between two reads clears the receipt. Older clients ignore the header,
and arms saved without a number keep the market and pack match. A page
reload does not rebuild the receipt.

## Consequences and reversal

The freeze it engages is the one the next tick would engage, so it holds
new entries everywhere (ADR 0604, 0605). A stop the paper wallet fills while
the close reads its snapshot makes the close refuse with `nothing_to_close`,
and the next tick or entry checks that sale. Removing the call in
`close_position` and the header restores the old timing. A freeze already
engaged still needs a deliberate release.
