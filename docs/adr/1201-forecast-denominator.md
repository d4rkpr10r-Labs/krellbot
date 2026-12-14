# 1201 · Freeze the first local forecast before observing execution

**Context** Scoring only filled runs selects for liquidity. Revisions, repeated checks and multiple strategy IDs can count the same prediction repeatedly.

**Options** Count orders, deduplicate completed runs or predeclare an independent observation. Only predeclaring also counts skips, pending events and predictions that never trade.

**Decision** The local SQLite registry enforces one immutable declaration per provider, binary instrument and predefined horizon. The first valid declaration wins, including an explicit skip. Record a new paper arm and its resolution forecast atomically inside the existing freeze guard. Direct research declarations never arm. Their one-hour, one-day and seven-day cohorts require at least that much lead time before close or settlement. Use server registration time, never the earlier source timestamp, to test lead time. Group related contracts before any split under S-02.

**Consequences** Unknown, late, unresolved, disputed and void outcomes remain visible without a binary target. The outcome route accepts locators and reads public evidence itself. Historical runs do not become predeclared by restarting. The registry is separate from order, cash and qualification evidence.

**Reversal** Remove declaration endpoints and the arm hook together. Keep a version 1 reader. Existing arm records and the trading ledger require no migration.
