# ADR 0805 · Place markers on the observed bar

## Context and alternatives

A signal, an order and its execution can occur at different times. Treating
a signal as a fill would hide refusals and move next-open trades to the
previous bar. Inferring ratchets from candle lows would invent protection.

## Decision

The opt-in comparison page identifies each marker by source, event type,
bar time and absolute input index. Keep paper fills on the accounting tick
with any distinct triggering candle shown separately. Place the replay
execution on its own bar and link back to the original decision, even
across page boundaries. A paper order marker needs recorded dispatch
evidence. The replay marks a queue even when the order went unfunded.

For new local paper ticks only, add an optional before and after price to
the digest-bound supplement when the wallet actually raises its resting
stop. Do not change the journal, ledger, pack, or order behavior.

## Consequences and reversal

Earlier stop moves and missing evidence stay unknown. An empty column
does not prove inactivity. Remove the optional fields and marker renderer
to reverse this display without rewriting any recorded history.
