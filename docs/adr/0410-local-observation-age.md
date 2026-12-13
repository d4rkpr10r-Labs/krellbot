# 0410. Local book age and paired transport choice

## Context and decision

Public data timing differs from a mocked recording gate. Comparing unrelated
markets or dropping failed streams rewards a transport for incomplete work.
Reserve an unknown outcome before each public worker book request. Retain
the latest 2,048 outcomes locally. Injected providers, readers and clocks
use a different file that the report and production selector never read.

Use only same-attempt pairs for one provider, market and native identity.
Compare two full snapshots in fixed REST-first order, each at delivery.
Measure local receipt age except on Polymarket, where both transports supply
native timestamps. Use the oldest outcome stamp there. Unknown, over-15 s,
nonmonotone, expired or fallback results break qualification. Automatic
streaming requires 30 complete pairs within 24 hours and strictly lower p95.
A missing or damaged report retains REST.

## Consequences and reversal

A probe consumes real read budget. Sequential timing cannot establish
which transport would win simultaneously. Receipt age excludes upstream
delay. No order placement or simulated cadence threshold uses this report.
Return to REST mode to disable probing and automatic selection.
