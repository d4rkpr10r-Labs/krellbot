# 0717. Keep the selected opening fill when testing depth and delay

## Decision

Reference a Research comparison by job, opening timestamp and study
digest. Include the job in that digest. Before each simulation, reload
the recorded fills and receipt, repeat the as-of lookup and require the
same comparison digest, venue, pair, side, quantity and sequence. Compare
the selected book digest and observed time again inside the simulation.
Preserve the original price, quantity, fee, timestamp, receipt and run
identity in the simulation receipt. A different as-of book, changed
fill or gap at the selected observation invalidates the selection.

Read one observation for an immediate simulation. For sensitivity, read
at most 64 consecutive local observations starting with the requested
sequence on the specified provider and market. Never replace a missing
anchor with a later observation. Historical snapshots can outlive a
watch or leave the recent list.

## Alternatives and consequences

Passing editable amounts through a link would lose the run identity
and silently substitute the venue's current paper fee. Research keeps
the recorded fee and starts its delay at the order's bar open. A book
observed 500 ms before that open may have a successor 14,500 ms after
it. A requested 15,000 ms delay must skip that successor and show the
actual longer wait. Check every intervening sequence for gaps. The
zero-delay baseline uses only the original as-of observation.

Manual simulations keep the paper venue fee and measure delay from
the explicitly selected observation. Both modes use isolated orders
and optional FIFO stress. Neither changes the backtest or paper wallet.
The hashes check consistency of local records, without authenticating
the workstation or establishing real fills.

## Reversal

Remove the Research handoff and its optional request field. Keep
historical comparison receipts as evidence. The underlying archive,
backtest receipts and manual depth simulation format do not change.
