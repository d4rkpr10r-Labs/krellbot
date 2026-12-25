# 1302 — Frozen three-way BTC study

## Context

A backtest that changes the forecast and the execution assumption at the same time cannot say which change mattered. A market midpoint can be a fair probability even when no later book could have filled. Terminal cash hides skipped decisions. Scores over different sets of decisions turn sample selection into apparent skill.

## Options

Comparing cash alone hides skips and blocks. Scoring each alternative over every decision it covers compares different samples. Copying the binding, scoring and replay code into the study would let it drift from the code that research runs use.

## Decision

`krellbot.application.cross_market_study.study` takes one decision per contract and builds three alternatives on identical evidence: the YES midpoint of the reading `btc_events.bind` chose (by the scorer's `sample_baseline` rule, so only public provider data stands for the market), the declared prior blended equally with the v1 probe, and the prior with the spot input removed.

Each alternative that has a probability runs `experiment_verifier.record` in its own temporary ledger on the same frames: the bound reading retimed to the decision clock, with its native book and market times unchanged; the first reading after the decision; and the first final after it. The pack, fees and limits are the same. The probability is rounded half-even to the pack's six places, and the forecast expires at the earliest of the close, the cutoff and the prior's expiry. Missing, stale, repeated or gapped depth, a missed deadline, an expired fee schedule or mixed fee models block every alternative before any replay.

The outcome reads every finalized reading captured after the source time, but a replay settles only on a final after the decision. A final observed before the later of the close and the cutoff, or settled before that time or after it was observed, disputes the outcome, so a final captured by the decision always does. Finals that disagree on the result or the payout contradict it. Both leave the outcome unknown, and a later clean final cannot restore that label. A contract the frozen split withholds, or a spot window that overlaps a holdout lock, is blocked once its inputs are checked: its probe, midpoint and outcome are never computed.

Each decision reads `helped`, `failed` or `unchanged` (the blend against the prior on a settled outcome), or `too_late`, `skipped`, `unknown` or `blocked` with a named reason. Blocks come first. Lateness comes next, from the decision clock against the cutoff and the close of the newest reading by the source time, and from an outcome any reading by then showed, so a closed or paused market cannot turn a late decision into a skip. A reading after the source time and by the decision that shows an outcome makes the decision too late by its label only: its forecasts and replays stay as they were, and it is never scored. A defect that `bind` names in the readings it reads stays that decision's skip. Coverage is counted per alternative. Scores use only decisions judged `helped`, `failed` or `unchanged` where all three alternatives forecast, grouped by cutoff for the seeded interval.

Every Decimal step runs in the scorer's fixed context. The result holds no path, and its engine identity leaves out the Python version, so the same inputs give the same digest in any home and under any caller's Decimal context. A test pins that the digest does not change with the recorded Python version; the study itself is tested on one Python version. Malformed input raises `ValueError`. The forecast registry and the holdout store are each read once per study, and an unreadable one raises `ExperimentRefused`.

## Consequences

No run or command calls the study. The workstation reaches it through the joint paper experiment in Markets, one decision at a time (ADR 1305), and through the Frozen BTC studies panel, which shares and checks whole studies (ADR 1306). Its results are research evidence, never market performance. It checks every reading and spot row, including those after the decision, so a malformed later row refuses the whole study, but no value from after the source time reaches a probability, and only readings after the decision reach a replay. A better score can come with no fills or worse cash. A fixture recording has no market midpoint, so its market alternative is always skipped.

## Reversal

Version the study before changing the blend, the probe, the rounding, the grouping, the execution frames or the blocks. Keep v1 inputs and digests reproducible.
