# 0024 · Forecast scoring

Accepted default from [Appendix B](../n1/PLAN.md).

**Context** Fill selection biases probability assessment.

**Options** Score traded events only or register the full eligible cohort.

**Decision** One predeclared forecast per event and horizon; group then split; purge; freeze test set; Brier vs midpoint; clustered bootstrap

**Consequences** Keep unresolved cases visible and measure uncertainty by event.

**Reversal** Rebuild from frozen registrations using a prior scorer.
