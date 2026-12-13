# 1308 · Report shared BTC study coverage before aggregate accuracy

## Context

The frozen BTC study has three forecasts for each decision. Missing spot
or midpoint inputs may leave different samples for each alternative.
Reporting differences on the surviving cases alone hides that selection.
A local operator can also choose favorable cases after seeing the result.

## Options

Showing all computed scores exposes a comparison even for a single case.
Hiding every decision would prevent an operator from investigating a
late report, a changed input or an unexplained refusal to simulate a fill.

## Decision

Apply the coverage policy from [ADR 1206](1206-forecast-coverage.md)
to the common scored sample from [ADR 1302](1302-three-way-btc-study.md).
Require 100 common resolved cases across 30 or more distinct paired BTC
cutoffs. Check the 80% pairing floor against all resolved priors before
rounding. The prior is required, so it provides a stable denominator when
another input is missing.

The workstation comparison projects coverage alone for sparse aggregate
evidence. Keep individual probabilities, recorded outcomes, effects and
explicit skips available when the local inputs are permitted. Withheld
outcomes and protected windows still block the whole study. Only locally
selected cases can populate the view. No imported score is trusted.

## Consequences

A single decision can demonstrate the effect of adding a spot input.
The aggregate differences and intervals describe only the selected cases.
The display makes no held-out or investable edge claim. Existing study,
transfer and replay digests remain unchanged.

## Reversal

Change the reporting projection and matching UI guards together if the
coverage policy changes. Reproduce the original numerical study from its
frozen inputs independently of the workstation's display policy.
