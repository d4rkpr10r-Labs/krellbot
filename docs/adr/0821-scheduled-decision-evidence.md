# 0821. Explain recurring decisions even when replay is unavailable

## Context

The single-entry replay intentionally refuses v1.1 execution plans. A
valid installment can add to an existing holding, wait for a limit,
expire, or give way to a protective exit. Calling the plan invalid
conceals useful evidence. A skipped buy can also share a tick with a sale.

## Alternatives

Stripping the execution section would simulate a different strategy.
Comparing its trades with the original would manufacture differences.
The Operations journal has receipts but does not identify the first
blocked installment across the armed interval.

## Decision

For a validated recurring paper plan, the windowed comparison route
returns a separate paper-only projection. Replay stays unavailable.
Retain the active arm's market, pack digest, arm identity and post-arm
time boundary. Require a single matching receipt per bar. Omit unknown
or ambiguous rows with a visible count. Bind subsequent page navigation
to a digest of the arm and accepted evidence.

Provide a compact rule index across the interval and page the journal
quantities and timing fields. Show the recorded signal, new units, sales,
protective stop quantity, missed slots and allocated quote budget.
Separate waits, ordinary no-entry decisions and successful sales from
blocked buys. Render fixed rule descriptions and validated protection
thresholds. Omit operator text, credentials, paths and raw arm IDs.

## Consequences

No replay trade, divergence or agreement is inferred. No backtest or
holdout read, mutation, account access or provider call is necessary.
The index grows with the number of evaluated bars. The detailed
projection respects the existing page limit.

## Reversal

Remove the optional projection and its UI together. The v1 comparison,
paper journal, wallet and original pack remain unchanged.

## Index cost on a long arm

Only the detailed receipts are paged. Each request sorts and validates
the interval, hashes all accepted rows and returns the complete compact
index. A small detail limit gives no bound on response size or latency.

On 16 December the isolated Linux Python 3.13 fixture used 25 details,
one ambiguous bar and one blocked installment. Timings include projection
and compact JSON encoding. They exclude journal reads, transport and UI.
Each number is one observation, without a speed threshold.

| Valid bars | Page | Bytes | Projection and encoding |
| ---: | --- | ---: | ---: |
| 1,000 | First blocker | 61,545 | 9.57 ms |
| 1,000 | Start at zero | 61,493 | 9.26 ms |
| 10,000 | First blocker | 581,794 | 136.40 ms |
| 10,000 | Start at zero | 581,716 | 110.37 ms |

Run `pytest -q -s tests/test_long_scheduled_arm.py` to repeat. Both
pages retain the same identity and one unknown. The index remains a
scaling limit for long-running arms. No end-to-end qualification follows
from these local measurements.
