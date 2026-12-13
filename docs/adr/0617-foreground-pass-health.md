# 0617 · Last observation pass in Operations

## Context

The installed scheduler estimates hourly work. An operator can separately run a foreground observation service or a single pass. A schedule alone cannot establish that a public read completed or that a process is still running.

## Decision

At the point where the foreground command reports a completed, failed or offline pass, atomically replace one versioned file in the local run directory. It contains the pass time, command mode, per-provider limits, spot budget and bounded counts. Exclude contract identifiers, run names, account details, provider messages and raw books. A worker failing to publish this optional summary still emits its ordinary output.

The existing authenticated status stream reads at most 4,097 bytes on each push, independently of the ten-second cache of the hourly schedule. A missing, unreadable, malformed, future or unsupported record returns unknown. After 30 seconds the server returns only the stale timestamp. A one-time browser read also expires locally. The 30 seconds refer to recency of the report. The separately displayed order book ages refer to evidence at that pass.

## Alternatives and consequences

Polling public books from Operations would spend the worker's read budget. Treating a recent pass as a process liveness check could mislead after a manual pass or shutdown. Showing the most recent pass preserves those distinctions. The report has no effect on trading, notification policy, feed selection or scheduling. Earlier clients can ignore it. A missing status file requires no migration.
