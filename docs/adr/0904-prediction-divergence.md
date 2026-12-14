# 0904 · Compare observed event decisions in order

## Context and options

Two runs can finish with the same cash and different decisions. Sorting
by timestamp or pairing the nearest checks can hide reordering or lost
observations. Existing paper ticks store decisions and lack full input
evidence. Capturing another book would change the strategy's inputs.

## Decision

Keep compact versioned hashes and timestamps of the market, native IDs,
outcome and books already read during each check. Compare by ordinal in
a single read-only snapshot. The provider, contract, event, native token
pair and pack revision bind each comparable pair. Count unknown or
unpaired observations explicitly. As in ADR 0802, dimensions can overlap.
The service reads at most one paper row past the recorded sequence and
counts any remaining tail. A disputed decision reruns the validated
prefix in a private ledger so retained signals and earlier fees survive.

## Consequences and reversal

Earlier ticks without evidence remain unmatched. Elapsed time and
provider read patterns often differ from recorded data. Counts show
observed differences without assigning cause. No market request, order,
funding change or deployed gate depends on the comparison. The existing
replay hashes omit the extra local evidence. Removing comparison requests
and trace collection leaves the stored decision JSON readable.
