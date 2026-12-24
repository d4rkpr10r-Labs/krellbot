# 0604 · Global paper loss

**Context** Spot wallets and prediction runs hold separate allocations. A profitable fill price can hide a subsequent loss. An instrument may lack a current observation. New exposure must stop at a breach without stopping protective exits.

**Options** Sum all wallet balances, apply a percentage to an assumed conversion, or compute fee-inclusive performance separately by settlement unit. The first two choices conflate currencies or independent funding.

**Decision** Use lifetime realized results plus observed open value less remaining cost and cumulative fees. Combine signed results only within the same unit. One breached threshold freezes all three domains. Open holdings require the latest known spot closed candle or native executable-side event bid. A missing, stale, unreconciled or unpriceable covered exposure freezes entries with a distinct reason. The policy uses a revision check. Re-evaluate under the existing paper entry lock before each admission, on policy changes and after ticks. Keep network reads outside that lock.

**Consequences** Opt-in thresholds use exact quote amounts. Market marks represent valuation, never guaranteed liquidation at size. No background timer runs while the workstation is idle. A stale read reports stale immediately. The next check or entry attempt enforces it. Entries remain frozen until explicit release. A release with unresolved evidence or an ongoing breach cannot authorize a new purchase. A policy write and a concurrent admission are serialized.

**Reversal** Save empty limits and explicitly release the freeze. Keep generation history, local observations and versioned policies intact. Existing manual freeze commands continue to work without a policy.
