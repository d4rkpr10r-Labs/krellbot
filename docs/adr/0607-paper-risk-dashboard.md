# 0607 · Read the last applied protection decision

**Context** A new run can have the same pair and pack as its predecessor. Showing the predecessor's last lock as a current check would mislead the operator. A dashboard read cannot mutate protection timers.

**Options** Recalculate on every read, match the last receipt by pair, or bind each protected tick to the exact arm and rule set. The first can diverge from engine evidence. The second can borrow another run's status.

**Decision** Bind each protected paper tick to its venue, pair, mode, pack, version, arm id, arm time and protection rules by a local digest. Report the run's latest evaluation by venue, pack and pair only when it carries a check that matches, and no earlier record has a later bar, nor the same bar in an earlier month's file. Read only a version 1 receipt of the shape the engine writes, with its reason. A check that could not run shows unknown with its bar. Missing evidence, any other receipt and an unreadable journal stay unknown. Unconfigured arms are explicit. Keep family and currency policies separately revisioned so independent edits cannot overwrite an older snapshot.

**Consequences** The next check supplies evidence for a pre-existing arm. A timestamp indicates the earliest eligible bar, never permission to buy. The dashboard reads only when expanded. Saving loss settings immediately invokes the existing paper loss check.

**Reversal** A replacement status view can read the same additive journal field. Do not grant buy permission based on this read-only projection.
