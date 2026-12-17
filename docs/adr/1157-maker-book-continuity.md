# 1157. Keep maker depth ordered across source changes

## Context and options

Coinbase REST snapshots have native sequence numbers. Full stream snapshots
do not. Comparing a REST number to the immediately preceding stream book
can strand a paper close. Forgetting the last number would allow a repeated
REST observation to fill a quote twice. Refusing every source change would
also prevent reductions when the stream stops.

## Decision

Keep recorder sequence and freshness checks independent of the source.
An unnumbered book leaves the last native sequence intact. A numbered
book must advance beyond every earlier numbered book in the replay
window or the account's receipt-bound history. Reject previously used
payload fingerprints. A manual close can still cancel quotes without a
new observation. Existing freeze, gap and exit rules continue to apply.

Derive the checks from existing steps on restart. Older digit-only checks
could admit a native number outside the provider's range. That history
blocks new entries and REST matches. An account already closing can
still sell on a fresh, distinct, unnumbered Coinbase stream book.

Keep the receipt schema and execution prices unchanged. Give isolated
replay the same independent 80-digit decimal context as forward execution
so unrelated rounding modes, exponent limits and traps cannot change a replay.

## Consequences and reversal

A rejected observation cannot change the account. A later eligible book
can continue a reduction, including under freeze. If a provider resets
native numbers, its lower numbers cannot establish fresh depth. Revert
the admission and context changes without rewriting saved steps. Keep
mixed-source matching disabled if the continuity check is removed.
