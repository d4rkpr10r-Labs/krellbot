# 1201 · Freeze the first local forecast before observing execution

**Context** Scoring only filled runs selects for liquidity. Revisions, repeated checks and multiple strategy IDs can count the same prediction repeatedly.

**Options** Count orders, deduplicate completed runs or predeclare an independent observation. Only predeclaring also counts skips, pending events and predictions that never trade.

**Decision** The local SQLite registry enforces one immutable declaration per provider, binary instrument and predefined horizon. The first valid declaration wins, including an explicit skip. Record a new paper arm and its resolution forecast atomically inside the existing freeze guard. Direct research declarations never arm. Use server registration time, never the earlier source timestamp, to test lead time. Group related contracts before any split under S-02.

A settled forecast gets a binary target only when its lead time is proven. The proof is a reading from the local provider adapter, taken after registration, that shows the market open before its close with no result. A one-hour, one-day or seven-day forecast needs such a reading at least that long after registration. A resolution forecast needs one at any later millisecond. Close and settlement times never prove anything, because a result can be public before either: a settlement time records when the provider settled. The proof only moves forward. The first reading in any other state, including paused, closed but unsettled, or determined, freezes it. A reading in another state stamped at or before the proof, or a final close or settlement at or before it, withdraws the proof. Each paper tick records the market reading it already makes. Nothing polls for evidence.

**Consequences** Unknown, late, unresolved, disputed and void outcomes remain visible without a binary target. A forecast without proof is late, even if the provider's settlement time comes after registration. A research declaration with no armed run on that contract needs an outcome check while the market is still open. The outcome route accepts locators and reads public evidence itself. Historical runs do not become predeclared by restarting. The registry is separate from order, cash and qualification evidence.

**Reversal** Remove declaration endpoints, the arm hook and the tick's evidence call together. Keep a version 1 reader. It treats a row without recorded evidence as unproven. Existing arm records and the trading ledger require no migration.
