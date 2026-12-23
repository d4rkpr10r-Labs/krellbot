# 0802 · Independent evidence for decisions and fills

**Context** Both runs can act on one signal but fill at different prices
or sizes. An absent journal tick and an absent replay bar can coincide.

**Options** Collapse all differences to one label, or retain decision
classes and expose independent categories.

**Decision** Add attribution version 1 to windowed comparisons. Keep
the first differing decision separate from price and quantity differences.
Compare positive Decimal values on all paired legs, including stops.
Missing counterparts remain unknown. Count holes absent on both sides
separately so the original absolute indexes stay stable, from the
window's first due bar, which can precede the first row. Unobserved
state has no different status, so its first difference is its first
unknown row.

**Consequences** Counts overlap across categories. An observed difference
does not prove why prices diverged. Timestamp pairing only confirms
temporal alignment.

**Reversal** Readers can ignore the attribution object. Changes to the
category meanings require a version bump.
