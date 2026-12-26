# 1308 · Compare your own BTC cases on one common sample

## Context

The three-way BTC study (ADR 1302) gives each decision a market midpoint, a spot blend and a prior without spot, and scores the decisions on which all three forecast. Someone studying their own cases wants to see each case's forecasts and skips, and an aggregate only when it can mean something. They chose the cases after the fact, so a favorable difference on a few of them can look convincing (ADR 1206). A withheld forecast or a holdout lock must stay as blocked as it is in the study, and a study file made elsewhere must not stand in for a result this home did not compute (ADR 1306).

## Options

Showing the study's scores as they are gives a difference and an interval for a single case. Floors written for this view alone would drift from main's coverage policy. Checking the 80% midpoint floor against every resolved prior, as an earlier draft did, changes main's denominator. Accepting a study file and showing its scores would show figures that nothing in this home computed.

## Decision

`krellbot.application.study_comparison` runs the study on the cases in this home. For each decision it keeps the case digest, the decision and source times, the cutoff the study bound it to, the outcome, target, effect and reason, and each alternative's probability or the reason it has none. A blocked decision keeps only its block, in the closed shape the study writes, so a withheld contract and a sibling in its event family look the same. Nothing else of a case is kept. `coverage` is the study's count for each alternative without its replays.

Each alternative's common scores go through main's coverage policy unchanged (`forecast_assessment`, ADR 1206), as the forecast split's training scores do. Below any floor the answer gives the counts and each floor missed. Above every floor it gives the scorer's Brier, the paired difference from the midpoint and its seeded 95% interval over cutoff groups, without the calibration and spread tables. It never gives a verdict.

The floors are main's: 100 scored forecasts, a saved midpoint for 80% of them, and 30 event groups. On the common sample this means 100 cases and 30 cutoffs. Every case in the common sample has a market midpoint, because the market alternative is that midpoint, so the midpoint floor is always met there. Each case's event group is its cutoff. Scores therefore appear once at least 100 cases are judged on a settled outcome, in time, with all three forecasts, across at least 30 cutoffs. A case without a midpoint, such as one from a fixture recording, never enters the common sample.

The loopback route `compare` takes cases only, never a study file, so no detached draft can supply a score. It is one of the study routes (ADR 1306): access checks before the body is read, the strict bounded reader, one request at a time, the stall limit, the stop behaviour, the worker thread, fixed words and `no-store`.

A comparison that meets every floor fits within those limits. 128 cases in 30 cutoff groups made a cases file of about 0.6 MB, well under the 24 MiB limit, and all 128 entered the common sample. On a 4-CPU Linux machine with CPython 3.13, the comparison took about 9 seconds through the route when every alternative replayed, and under a second when no later book let a replay run. It added about 10 MiB to the process.

## Consequences

The Frozen BTC studies panel shows each case and, below a floor, counts only. The page checks each answer against itself and against the same floors, which it imports from the forecast history page instead of restating them. Chosen cases can still favor one forecast, so a comparison is research on recorded data, not market performance or a reason to trade. The study, its digests and study files are unchanged.

## Reversal

Version the comparison format with the study or the coverage policy. Removing the module and the route changes no study result, study file or ledger.
