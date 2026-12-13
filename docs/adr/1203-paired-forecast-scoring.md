# 1203 · Pair each forecast with its predeclared market observation

**Context** A simulated trade is selected for favorable conditions. An observation after declaration can import settlement or a material price move.

**Options** Compare all forecasts to whatever midpoint is available now, or fix the latest qualifying observation when sealing the cohort. Choose the second and disclose unmatched rows.

**Decision** Require a native two-sided YES book, matching provider, instrument and event, valid grid, positive spread and current market and book timestamps. Bind the latest recorded frame at or before source time and strictly before declaration and close. Never walk backward past a missing or invalid observation. Save its digest and decimal midpoint in the frozen split. Compute the Brier difference only over pairs. Resample connected event groups with replacement, preserving all observations in each draw. Report a seeded 95 percent percentile interval when at least two groups exist.

**Consequences** A missing midpoint does not remove the forecast’s own Brier score. Empty buckets are unknown. Simulated P&L does not contribute. Earlier locks without paired evidence remain unpaired. A positive difference alone cannot establish an edge.

**Reversal** Keep frozen versions readable and change the scoring version before altering weights, bins or the resampling scheme.

Use a private 48-digit decimal context for observations and scores. Callers may use different precision for displays or portfolio amounts. A one-digit caller context previously changed the same frozen midpoint from 0.45 to 0.4.
