# 0818 · Offer the venue's example before setup, and explain a run's first fill from its receipt

## Context

Plan item C-08 asks for a pinned example before a first paper run. Spot
starters have one on main. An event contract's paper setup did not: the
made-up waiting example lived only in **Prediction paper runs**, behind a
venue choice. After a run filled, its card showed the decision status and
the raw receipt, but nothing tied the fill to its side, the run's minimum
edge, the later book or the most the purchase could lose.

## Options

1. Copy the example's text into the setup. Two copies would drift.
2. Explain the fill from the last decision only. The next check replaces
   that evidence, so the explanation would disappear.
3. Reuse the example as is, fixed to the setup's venue, and explain the fill
   from the paper receipt, which stays with the run.

## Decision

Option 3. The setup renders the same example component with the contract's
venue and no venue choice, above the setup fields. Its two replay steps use
only the isolated replay route, as before.

The run card explains the run's first order with a fill, from that order's
receipt: side, size, cost, fees, and how many seconds later than the
decision the venue stamped the book that filled it. The decision's time is
this computer's. The book's is the venue's: Polymarket's earlier outcome
book timestamp, or Kalshi's whole-second response date unless this computer
received the response earlier. So the card never calls the gap elapsed
time. It adds the fills exactly in integers and requires the receipt to
belong to this run, its sizes and fees to add up, its cash change to equal
cost plus fees, and its book to be stamped later than its decision. The
maximum loss is that cash: cost plus fees, if the side pays nothing. The
minimum edge comes from the run only when the receipt names the run's saved
strategy revision. The decision's estimated edge, which an earlier check
may have made, is shown only while the check that filled the order is the
run's last decision and the estimate agrees with the minimum edge. The
engine records it at 8 places, so with a zero minimum an estimate of 0
keeps the reason and is left out. Anything missing or contradictory reads
as unknown, never as a number.

## Consequences

No engine, order, receipt, ledger or release policy changes. The estimate
disappears after the next check because the run keeps only its last
decision. Older runs whose orders name another revision show the fill but
an unknown reason. Fixtures and the browser test do not establish that
people understand the explanation, and no paper result qualifies live
activity.

## Reversal

Remove the `venue` use in the setup and the card's explanation. The example
in **Prediction paper runs** and the receipts are unchanged.
