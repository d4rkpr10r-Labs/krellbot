# 1303 · Review both contracts before any equivalence label

**Context** Two similar questions can resolve differently. A complementary orientation may be worth researching without being the same contract.

**Options** Use title similarity, accept a reviewer override, or require both exact terms and a digest-bound human decision.

**Decision** Version 1 requires the Kalshi ticker, Polymarket market ID, unmodified rule text and exact source, time zone, UTC cutoff, orientation, void and settlement terms. Compute the SHA-256 of each UTF-8 rule and bind all fields to one pair digest. Only a local explicit review of that digest can establish equivalence. Any unknown, mismatch, changed input or unreadable review blocks it.

**Consequences** Conservative false negatives are expected, including punctuation changes. A comparison is a review of supplied terms, not a guarantee about the venues. Never ingest an approval with a portable experiment. The private record contains only digest, decision, time and integrity check. The check detects damage, not deliberate changes by the local operator.

**Reversal** Version future schemas separately. An old approval cannot carry into a new representation without review.
