# 0607 · Read the last applied protection decision

**Context** A new run can have the same pair and pack as its predecessor. Showing the predecessor's last lock as a current check would mislead the operator. A dashboard read cannot mutate protection timers.

**Options** Recalculate on every read, match the last receipt by pair, or bind each protected tick to the exact arm and rule set. The first can diverge from engine evidence. The second can borrow another run's status.

**Decision** Bind each protected paper tick to its venue, pair, pack, version, run identity, arm time and protection rules by a local digest. Report the last matching decision and bar. Missing evidence stays unknown. Unconfigured arms are explicit. Keep family and currency policies separately revisioned so independent edits cannot overwrite an older snapshot.

**Consequences** The next check supplies evidence for a pre-existing arm. A timestamp indicates the earliest eligible bar, never permission to buy. The dashboard reads only when expanded. Saving loss settings immediately invokes the existing paper loss check.

**Reversal** A replacement status view can read the same additive journal field. Do not grant buy permission based on this read-only projection.
