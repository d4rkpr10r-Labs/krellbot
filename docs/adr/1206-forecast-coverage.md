# 1206 · Withhold comparisons below a declared coverage floor

**Context** A favorable difference on a handful of contracts, or on many forecasts from one event family, can look convincing.

**Options** Show every estimated difference, gate by count alone, or require enough scored forecasts, midpoint coverage and independent event groups in each partition.

**Decision** Version 1 requires 100 scored forecasts, a saved midpoint for at least 80% of them and 30 event groups among the forecasts with a midpoint. These are conservative reporting floors, not a guarantee of statistical power. Each is checked in whole numbers, before any rounding. The server checks them on the scores of the sealed records. Below any floor, the assessment gives the counts and each missed floor with its shortfall. It gives no comparison and no interval. Only a revealed test partition gets a verdict. Lower error needs a positive difference and a whole 95% group interval above zero. Higher error needs both below zero. Anything else is inconclusive. Training never gets a verdict, and only the local frozen split is assessed, never an imported sample. Before the reveal the assessment shows only how many forecasts are held back, as the scores route does. It says nothing about their midpoints or event groups. Never infer returns.

**Consequences** The scores route keeps every figure for checking the arithmetic. It makes no skill claim. The assessment is a separate read of the same sealed split, so it changes no stored record or digest. A split saved before midpoints loads with counts only. The Markets panel does not read the assessment yet, so it still shows figures for sparse samples.

**Reversal** Version the reporting policy before changing a floor. Keep the original inputs, calculations and holdout digest intact.
