# 0403 · Independent capture sequences

**Context** Several market observations can arrive during one minute. Restarting a read must not create another trading decision or a duplicate observation.

**Options** Reusing the order ledger would conflate capture and execution. Replacing the latest snapshot loses missing intervals, rules and native depth. Keep a separate append-only SQLite archive.

**Decision** Key each series by provider and market ID. A transaction checks the last captured time, rejects repeats and older arrivals, then assigns the next sequence. Save a complete single-frame recording, rule digest, expiry and next due time together. Gaps get explicit reasons and never manufacture a book. A capture that lands a full interval or more after its due time records a missed interval. Among contracts due when a pass starts, capture first those never attempted or at least four intervals past due, oldest due time first; then those whose known close is still ahead, earliest close first; then the rest, oldest due time first. Budget complete attempts separately per provider. Refuse capture in offline fixture mode. Build a new archive under a temporary name. One creator at a time puts it in place, only if no file is at the archive path and no journal is beside it. Refuse an empty or damaged archive rather than start a new one. Keep the existing minute decision keys unchanged under ADR 0019.

**Consequences** Fresh observations do not multiply the decision sample. Capture continues under an entry freeze. A rule revision is visible even when no order is possible. A recording is local research data. The archive does not confer redistribution rights, and a local capture time alone cannot establish freshness of either side of a book.

**Reversal** Disable new capture requests and retain the version 1 reader. No trading data migration is required.
