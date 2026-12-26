# 1112 · A forecast estimated from the owner's counts of past outcomes

**Context** Plan item C-12 lets a model's output enter the forecast registry
as a sourced, expiring forecast. Every forecast record already carries a
source, an input version, a data time and an expiry. The registry, the outcome
check and the frozen split already decide what is scored.

**Options** Ask a hosted model; accept a probability typed by hand, as the
declaration route already does; or work a probability out on this computer
from counts the owner types.

**Decision** Work it out locally as (YES + 1) ÷ (cases + 2), Laplace's rule of
succession with a uniform prior, in integers rounded half to even at 12
places, for 1 to 1,000,000 cases. The source is the owner's own words, and the
input version names the method and the counts. A preview registers nothing
and answers the forecast with its SHA-256 digest. Registration works the
forecast out again from the inputs sent and declares it through the registry
only while the digest still matches, so it meets every refusal a typed
declaration meets. Forecast evaluation offers it only while the split is
unlocked. After the lock the route still accepts one, as the typed
declaration route does, and the list withholds it like any later declaration.
Refusing it only here would make the two routes disagree. A later estimate
cannot touch the frozen sample. The lock wrote that sample once with its
digest, and scores and the reveal read only it.

**Consequences** No account, download, credential or outside call is needed.
The counts are unchecked claims. A registered estimate is scored only when
the same rules would score any forecast, so the review promises no score. The
method assumes comparable cases that share one rate, and it cannot tell
whether they were chosen fairly or had resolved by the counts' time. The
digest shows only that nothing changed since the review. Nothing claims skill
or calibration, places an order or prepares a paper run.

**Reversal** Remove the estimate route and form. Registered estimates stay
ordinary forecasts. A changed prior or rule gets a new method version.
