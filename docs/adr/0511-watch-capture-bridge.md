# 0511 · Watched books and notifications

**Context**  Watchlist rules use consecutive comparable observations. Discovery can display a longer window and a manual scan can include unwatched contracts. Neither is a sufficient trigger on its own.

**Options**  Subscribe directly to public feeds, use the largest discovery move, or evaluate the newest adjacent pair in the local archive.

**Decision**  Use the newest two committed public observations for a saved watch. Reuse discovery checks for terms, source, fee schedule, time, tokens and depth. Require the watch to predate the older observation. Preserve the ten percentage point threshold. Do not deliver in the capture transaction. Foreground passes use the shared delivery settings, acknowledgements, occurrence lock and retry rules outside the observation locks. One delivery can be active at a time.

**Consequences**  Removing and saving a watch again requires fresh evidence for a new alert. Synthetic fixtures cannot generate a provider alert. A slow destination cannot build a queue of pending requests or consume provider budget. Existing notification passes can deliver the same saved alert once.

**Reversal**  Remove the capture hook and the worker delivery hook. Existing archived books, paper records and acknowledgements require no conversion.

## Delivery after removal

A capture records the saved timestamp with the observation. Its encoded
marker determines the alert ID, so even a different observation in the
same second cannot authorize an earlier queued send. Removal invalidates
the marker under the same lock. Every destination checks both the marker
and membership again just before dispatch. Lock contention leaves delivery
pending. The network never holds the watch lock.
