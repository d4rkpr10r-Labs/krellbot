# 0904 · Compare observed event decisions in order

## Context and options

Two runs can finish with the same cash and different decisions. Sorting
by timestamp or pairing the nearest checks can hide reordering or lost
observations. Existing paper ticks store decisions and lack full input
evidence. Capturing another book would change the strategy's inputs.

## Decision

Keep compact versioned hashes and timestamps of the market, native IDs,
outcome and books the strategy read during each check. A book read only
to value a held position, for its current value or a paper loss limit,
stays out, because the strategy does not use it. Input that cannot be
hashed leaves the check unmatched and never refuses it. Compare by
ordinal in a single read-only snapshot. Checks pair by order, not by
time, so a recording captured separately from the paper checks differs
in timing at every index. Data compares only the books both checks read.
The provider, contract, event, native token pair and pack revision bind
each comparable pair. A paper decision stored under a different request
ID is unmatched. Count unknown or unpaired observations explicitly. As
in ADR 0802, dimensions can overlap, and each one reports its first
index. The service reads at most one paper row past the recorded
sequence and counts any remaining tail. A disputed decision reruns the
validated prefix in a private ledger so retained signals and earlier
fees survive.

## Consequences and reversal

Earlier ticks without evidence remain unmatched. Elapsed time and
provider read patterns often differ from recorded data. Recordings keep
20 levels per book side, so a deeper paper book differs in data. Counts show
observed differences without assigning cause. No market request, order,
funding change or deployed gate depends on the comparison. The existing
replay hashes omit the extra local evidence. Removing comparison requests
and trace collection leaves the stored decision JSON readable.
