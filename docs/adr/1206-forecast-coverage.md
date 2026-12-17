# 1206 · Withhold comparisons below a declared coverage floor

**Context** A favorable difference on a handful of contracts or repeated observations from one family can look convincing.

**Options** Show every estimated difference, gate by count alone, or require adequate paired coverage and independent event groups in each partition.

**Decision** Version 1 assessment requires 100 scored probabilities, a paired midpoint for at least 80% and 30 distinct paired families. These conservative reporting floors are policy choices, not guarantees of statistical power. Test each threshold before rounding. Below any floor, the assessment response includes counts only. Show lower error only on a revealed test sample with positive paired improvement and an entire 95% group interval above zero. Never infer investable returns. Training and imported samples cannot assert held-out performance.

**Consequences** The earlier numerical endpoint remains available for authenticated calculation audits. User-facing assessment uses a separate projection so sparse return values cannot leak into labels or chart tooltips. A later observation cannot change frozen evidence.

**Reversal** Version the reporting policy before changing the cutoffs. Keep original inputs, calculations and holdout digest intact.
