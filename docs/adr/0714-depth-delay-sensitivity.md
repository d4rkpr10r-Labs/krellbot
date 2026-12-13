# 0714. Compare visible depth before and after a recorded delay

## Context

A top-of-book quote can exaggerate how much will fill at that price.
Local recordings are sparse and cannot establish the exact state of the
book between observations.

## Options and decision

Interpolating size or carrying the last observation forward can invent
liquidity. Use the first contiguous recorded book at or after an explicit
delay of 1 to 300,000 ms. Show its effective delay and sequence. Check every
intervening book for missing sequences, invalid depth, gaps and timestamps
outside the recording cadence. A gap or invalid book makes both delayed
rows unavailable. Missing future data never means zero filled.

Cross two level caps, one and 50, with zero delay and the requested delay.
Each run receives a fresh copy of displayed depth. The order side, size,
limit, fees and any selected FIFO competition are identical. The original
receipt digest remains unchanged. The separate study digest covers its
identity, assumptions, ordered variants and their book, fill and balance
delta hashes.

## Consequences and reversal

A later book may have different liquidity and prices. These results
illustrate sensitivity to observed snapshots, without predicting actual
arrival time or queue position. Uncheck the comparison or omit the
`sensitivity` argument to receive only the original simulated fill.
