# 0955 — Separate future reads from indicator sensitivity

## Context

A strategy that reads a later bar can look reproducible: the verifier (ADR 0952) reruns it on the same input and gets the same steps. Recursive indicators also move when history is shortened, and a corrected candle legitimately changes the decisions at and after it. Neither of those shows a future read.

## Options

A P&L-only comparison conflates these effects. Comparing only the evaluator's targets and indicators misses future reads in the loop itself: a stop, a queued entry or a trailing stop that looks at the next bar. A single boundary misses a read at any other step, including the last bars. Calling every earlier indicator change a violation overstates a read that changed no decision.

## Decision

Verify the spot experiment through the current verifier first, so the receiving home's holdout lock and every refusal apply unchanged. Refuse event experiments. Rerun main's research loop on changed copies of the attachment that the verifier accepts. For each boundary, replace every later bar with a flat bar above every input price, then with one below every input price, then remove the later bars. Replace one candle, keeping its time. Remove the earliest bars.

Compare each step's verifier fields, plus the side of the order its close queues and the stop it leaves resting. Only an earlier decision that changed is a causal violation. An earlier indicator change with no decision change is sensitivity. So are changes at or after the corrected candle and changes after warm-up removal, which compare only bars both runs have ready on that bar and the bar before. Too little comparable history is unknown.

Check every boundary of an experiment of up to 65 bars. Otherwise check at most 64: the last bar, bars right after signals, fills and held entries, then evenly spaced ones. Keep all reruns within 12 times the verifier's work limit, counted twice per rerun for the loop and the indicator comparison. Run in the manifest's fixed Decimal settings.

## Consequences

A planted read of a later bar at any step of a short experiment is reported at that step, whether it sits in an indicator, a condition, a stop price, a stop check, a trailing stop or the entry-candle rule. The bundled starter, mode and rehearsal packs report no violation on synthetic data. A long experiment is sampled, so a read between boundaries can go unseen. The largest accepted experiment gets one boundary and takes minutes to check. A read of the same bar's later prices is intrabar order, which these checks cannot see. A clean result proves nothing beyond the changes made. Nothing is written to any home, and nothing reaches the paper ledger.

## Reversal

Keep the original input digest and report the changes made if another diagnostic is adopted. Never classify changes at or after a corrected candle as earlier reads. Raising the boundary count or the work budget changes only coverage and cost.
