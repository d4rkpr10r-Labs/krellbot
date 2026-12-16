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

### Production and synthetic alert identity

Discovery is the only application writer. It holds the watch lock, compares
the saved timestamp with a validated watchlist row and passes that integer
to the marker writer. The CLI and observation scheduler use collected
alerts. Operations serializes the same rows with venue and pair intact.
The supervisor collects scheduler kinds only.

The bare event dictionary and direct writer call without a timestamp in
`test_chat_alert_delivery.py` exercise the lower-level transport and
midpoint helpers. Neither shape is emitted by these application producers.
The capture regression checks the actual marker, both alert shapes and
refusal after losing either file, including a three-field legacy marker.

This is a producer guarantee. A caller supplying a bare dictionary directly
can still bypass membership checks. A hand-written four-field marker with
a null generation and no watchlist can also reach the lower-level fallback.
Do not treat those helpers as accepting untrusted inputs. Removing that
fallback requires migrating the transport fixtures to real saved watches.
