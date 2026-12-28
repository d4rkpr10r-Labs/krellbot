# 0623 · Separate operator work from scheduled health

## Context

A workstation with only grid, basket, margin or maker accounts could show no armed runs in Operations. Manual closures need a new observation even under a freeze. Including them in the scheduler would create an incorrect timing promise.

## Decision

Show the manual list in the existing local status read and stream. Read verified account files without touching the scheduler, recording, strategy editor or ledger. Cache at most 128 small summaries by file identity, size and modification timestamps. Recalculate deadlines against the status clock. Keep closing accounts first, preserve known accounts when another is unreadable and list only closed counts for completed accounts.

## Alternatives, consequences and reversal

A second persistent status file could fall behind the account. Reading once at navigation would miss manual activity from another window. A cold read must verify each ledger, while unchanged accounts reuse summaries. Display short revision prefixes, market, status and timing only. Tool links navigate without an automatic action. The status extension can be removed independently of account storage, exposure and authorization.
