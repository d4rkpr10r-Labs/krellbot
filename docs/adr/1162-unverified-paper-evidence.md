# 1162 · Unknown paper decisions in the comparison panel

**Context** Duplicate ticks or unreadable quantities leave the paper action
null. The comparison can still contain the first record's signal. The chart
marks the paper decision unavailable, while the details previously repeated
that signal and described a missing fill as evidence of no market fill.

**Options** Hide both sides of every unknown comparison, present the first
record, or check the paper action independently of the comparison result.

**Decision** Use a null paper action to mark the paper decision and fills
unknown in the detail sections. Keep a recorded journal time and the reason
for uncertainty visible. Keep independent replay evidence available. A
readable tick with action `none` can still establish that the journal has
no recorded market order fill, even when the reason for a hold is unknown.

**Consequences** Journal and Fill agree with the synchronized chart.
Changing the selected bar shows its own evidence. Journal bytes, marker
generation, comparison classifications and hashes stay unchanged.

**Reversal** Replace the local display check if a versioned comparison
provides separate verification states for each field. Keep unknown values
explicit for older responses.
