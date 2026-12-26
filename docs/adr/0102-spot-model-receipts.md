# ADR 0102 · Bind spot simulation assumptions to local receipts

## Context and options

[ADR 0022](0022-spot-fill-models.md) requires explicit assumptions. Adding
fields inside the existing research receipt would change its canonical digest
and break reproductions. Inferring a model on first read would invent evidence
for historical and imported runs.

## Decision

Record a versioned declaration at result creation. Each new forward paper
tick has a pricing policy, including a tick without candles. The original
journal line determines the daily-loss cash-flow key. After flushing that
line, append its model to a separate monthly file under
`paper-fill-models/`. Bind the model to the exact redacted line and its
ending byte offset with SHA-256. This distinguishes repeated identical
lines. Readers attach only matching registered assumptions. The sidecar
is local and the declaration alone never establishes a fill.

Each completed research job
stores a separate ordered list of declarations for scored runs, bound by run
ID and the recorded canonical receipt digest where available. The shared
portfolio has a single input-derived ID and no individual receipt digest.
The authenticated result endpoints expose this list by header negotiation.
Original receipts, traces, execution logic and download bytes stay unchanged.

## Consequences and reversal

A missing, mismatched or unreadable declaration leaves the model unknown.
The ledger reports simulated quantities separately from available liquidity.
Depth requires recorded book evidence. Registering its requirements alone
cannot produce a fill. Changing a model needs a new version and a reader
that keeps the older declaration recognizable. To reverse, stop requesting
and writing declarations. No migration or rewrite of old results is needed.
