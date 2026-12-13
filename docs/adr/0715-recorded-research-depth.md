# 0715. Check a simulated opening fill against a historical book

## Decision

A research bar describes a next-open order and gives no evidence of
available size. Compare only its first opening leg, with the exact quantity
and fee setting the backtest used. A stop inside that candle has no proven
event time. Exclude it even if the same bar contains both legs.

Use the last workstation observation at or before the bar open for that
exact venue and symbol. Read the archive by timestamp to include older
runs beyond the recent observations list. The maximum age is the 15 s
watch interval. A known gap, missing row or excess age yields unknown.
Never look ahead, fill across a gap or substitute a nearby symbol.
The recorded opposing price ladder replaces fixed slippage. Include
unfilled order quantity and unused opposing volume separately.

Bind the original fills file and the canonical receipt digest together
using SHA-256 in a separate local file created with a new job. The API
also checks the run's model declaration. The comparison's digest covers
the run, source fill, book, ordered matches and cash and quantity changes.
These hashes detect inconsistent records. They cannot establish real
execution, authenticate the author or protect a rewritten workstation.

## Consequences and reversal

This is one isolated order. Partial fills do not rewrite the remainder of
the strategy's historical ledger. No prices, volumes or trades come from
an external provider during comparison. Missing files leave old jobs
readable with no new estimate. Remove the comparison route and opt-in
control to reverse the addition. The existing stored results and fill
formats are unchanged.
