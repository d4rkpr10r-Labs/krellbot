# 0712. Bayesian search on a finite declared grid

## Context

A researcher may need to compare many cost and parameter combinations with
a fixed number of trials while keeping the locked holdout untouched.

## Options and decision

Exhaustive sweeps already exist. Random search ignores observed outcomes.
Use a deterministic Gaussian process on the pack's declared value ranks.
The covariance is 0.5 to the power of Manhattan distance. Observation
noise variance is 0.01. At each step normalize past usable objective values
to [−1, 1], mapping the preferred direction to positive and ties to zero.
Use Decimal Cholesky solves at precision 36. Select the largest posterior
mean plus 1.5 posterior standard deviations, breaking ties by declaration
order. Record that proposal before admitting another. The first cost
scenario guides selection. Keep every attempted cost scenario in evidence.

The opt-in `gp_ucb_v1` search never calls the sweep's holdout scorer.
Preserve normal per-trial lock checks, cancellations and refusals.

## Consequences and reversal

Rank distance assumes nearby declared settings behave similarly. A small
budget can miss useful settings and selection can overfit. This exposes no
arbitrary plugin or imported code. Omit the optimizer field to restore the
original exhaustive sweep, which can score a locked holdout once.
