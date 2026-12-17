# 0619 · Keep the original Polymarket condition through settlement

## Context

The same public market ID can appear with a different condition or an exchanged pair of outcome token IDs. Checking the ID on each response independently allowed a retained buy to consume unrelated depth. A second run could also publish a new bid for the first owner's position before the shared ledger rejected the duplicate owner.

## Decision

Reuse the provider, market, condition, version and ordered token digest from the existing comparison evidence. Persist it on a run's first validated market observation under a local write transaction. Check sibling allocations at that time because their bid cache uses the same instrument. Read previous inline or separately stored comparisons when an older run lacks this binding. If no prior identity can be verified, consult the ledger in the same transaction. A pre-comparison position cannot adopt the current public listing as evidence of its origin. Discard an unverified waiting signal. Only an unbound run without such commitments may adopt its first identity. No network I/O occurs within that transaction.

Require the same identity for each market observation and both book reads. On a mismatch, discard any waiting order and refuse the new contract. An affected holder loses its observed mark. A loss policy with missing valuation continues to hold new entries. Settlement can still proceed once the original contract is restored, including during a freeze.

## Alternatives and reversal

A check on only the market and book in one tick misses changes between ticks or a restart. Repricing directly from simulated fills would erase uncertainty. The optional digest on local run state leaves the strategy, historical decisions, fills and ledger hashes unchanged. Earlier clients can ignore the field. Keep this check enabled while an affected position remains open.
