# 1165. Isolate decimal arithmetic for experiment v1

## Context

The bundled experiment recorded at Python's default precision diverges on
cash at step 44 when verification inherits a caller's 20-digit precision.
A different rounding rule or signal trap can change a calculation or abort
an otherwise reproducible run.

## Options and decision

Recording a caller's settings would introduce another variable in every
manifest. Raising precision would change established hashes. Instead run
recording and verification, including validation, in a private decimal
context with the original Python defaults. Use 28 significant digits,
round half to even, the standard exponent range and the default traps for
invalid operations, division by zero and overflow. Restore caller flags,
traps and settings on every exit.

## Consequences and reversal

Default recordings retain their exact decisions, quantities, fees, cash
and ledger hashes. Existing manifests are read as written. A differing
historical result still reports its first mismatch. Missing inputs and
invalid evidence retain their existing refusal paths. A future arithmetic
change requires a versioned model with its own verifier and fixtures.
