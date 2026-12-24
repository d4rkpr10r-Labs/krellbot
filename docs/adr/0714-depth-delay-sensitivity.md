# 0714. Compare visible depth before and after a recorded delay

## Context

A top-of-book quote can exaggerate how much will fill at that price.
Local recordings are sparse and cannot establish the exact state of the
book between observations.

## Options and decision

Interpolating size or carrying the last observation forward can invent
liquidity. Use the first contiguous recorded book at or after an explicit
delay of 1 to 300,000 ms. Show its effective delay and sequence. Read the
rows after the chosen one in sequence, at most 63 of them, and stop at
that book, so nothing recorded after it can change a result. Each row up
to it must follow the one before by one sequence and within two recording
intervals, with no gap and a book that passes the chosen book's checks.
A gap, a pause, a clock that stepped back, an unreadable or invalid book,
or no book recorded that late makes both delayed rows unavailable, with
the reason. Missing future data never means zero filled. An unreadable
row on the way changes only the delayed rows: the chosen snapshot is
still read alone, as ADR 0706 requires.

Cross two level caps, one and 50, with zero delay and the requested delay.
Each run receives a fresh copy of displayed depth. The order side, size,
limit, fees and any selected FIFO competition are identical. Up to 50
levels on the chosen snapshot is the receipt's own fill. The original
receipt and its digest are unchanged, and the study sits beside them. The
separate study digest covers its identity, assumptions, ordered variants
and their book, fill and balance delta hashes. The workstation checks
every row against the receipt before it shows any of them.

## Consequences and reversal

A later book may have different liquidity and prices. These results
illustrate sensitivity to observed snapshots, without predicting actual
arrival time or queue position. Uncheck the comparison or omit the
`sensitivity` argument to receive only the original simulated fill.
