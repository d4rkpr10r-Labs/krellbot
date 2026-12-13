# 0823. Validate the entire frozen recording even when execution skips

## Context

A study may legitimately score a forecast with no executable order book.
When all three alternatives skipped, the private replay validator never
saw the recording. A missing source, an unexpected top-level field or a
changed series could therefore enter a joint receipt. Repeated final
observations could also share a YES label while disagreeing on its payout.

## Decision

Use the canonical recording checks on the complete study attachment
before selecting the evidence for each execution. Keep the forecast bound
to its original pre-decision inputs. Later observations can invalidate
the attachment or establish settlement but cannot improve the forecast.

A frozen score requires a unique final result and per-contract payout.
Reject conflicting observations even if a later observation looks
consistent in isolation. Treat an omitted settlement value and an
equivalent explicit amount as the same binary payout. Preserve unknown
outcomes when the venue does not supply enough evidence to score.

## Consequences

A valid recording with missing depth still reports an explicit skip.
One consistent final outcome produces at most one settlement per
alternative. The frozen comparison cannot choose between competing
historical payouts. Ongoing paper ledger corrections keep their own
chronology and cash rules. Existing valid receipt bytes stay unchanged.

## Reversal

Any future correction-aware study must bind the chosen settlement
revision and its effective time into the verified inputs. Keep older
frozen evidence subject to these consistency checks.
