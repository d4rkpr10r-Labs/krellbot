# 0955 — Separate future reads from indicator sensitivity

## Context

A strategy that reads a later bar can look reproducible: the verifier (ADR 0952) reruns it on the same input and gets the same steps. Recursive indicators also move when history is shortened, and a corrected candle legitimately changes the decisions at and after it. Neither of those shows a future read.

## Options

A P&L-only comparison conflates these effects. Comparing only the evaluator's targets and indicators misses future reads in the loop itself: a stop, a queued entry or a trailing stop that looks at the next bar. A single boundary misses a read at any other step, including the last bars. Calling every earlier indicator change a violation overstates a read that changed no decision.

## Decision

Verify the spot experiment through the current verifier first, so the receiving home's holdout lock and every refusal apply unchanged. Refuse event experiments. Rerun main's research loop on changed copies of the attachment that the verifier accepts. For each boundary, move every later bar above every input price, then below every input price, then remove the later bars. Above and below, the later bars alternate between two prices beyond the input, rising first above and falling first below, so whether a later bar rises or falls, or closes above the bar before it, flips in one of the two copies. The bars above are wide and the bars below narrow, so a read of a later bar's size flips too. Replace one candle, keeping its time. Remove the earliest bars.

Compare each step's verifier fields, plus the side of the order its close queues and the stop it leaves resting. Only an earlier decision that changed is a causal violation. An earlier indicator change with no decision change is reported as an indicator that read a later bar, not as a violation. Changes at or after the corrected candle, and changes after warm-up removal, are sensitivity; the warm-up compares only bars both runs have ready on that bar and the bar before. Too little comparable history is unknown.

The verdict is `violation` when any rerun changed an earlier decision, whatever else could not run. It is `incomplete` when none did but a planned rerun could not run, or the correction had nothing earlier to compare: missing evidence never reads as agreement. It is `unknown` when no rerun gave evidence, and `no_violation_found` otherwise. A rerun that stops before the changed bar, on main's engine check or on fills that do not reconcile with its ledger, is a violation, since an honest copy runs exactly as the original until then. A rerun cannot run when the attachment holds no price beyond the input, the numeric range refuses the copy, or it stops at or after the changed bar; any other error, or a stop whose step cannot be found, is raised. The coverage, every boundary or a sample, sits beside the verdict.

Check at most 64 boundaries, and keep all reruns within 12 times the verifier's work limit, counted twice per rerun for the loop and the indicator comparison. An experiment of up to 65 bars is checked at every boundary only when its reruns fit that budget; a heavy pack is sampled even on a short experiment. A sample takes the last bar, bars right after signals, fills and held entries, then evenly spaced ones. Run in the manifest's fixed Decimal settings.

## Consequences

When every boundary is checked and every rerun runs, a planted read of a later bar that decides a step is reported at that step if it compares a later price with a level inside the input's range, asks whether a later bar rises or falls or closes above the bar before it, compares its range or body with a size between the narrow and the wide bars, or counts the bars, whether it sits in an indicator, a condition, a stop price, a stop check, a trailing stop or the entry-candle rule. The bundled starter, mode and rehearsal packs report no violation on synthetic data. A long experiment, or a short one with a heavy pack, is sampled, so a read between boundaries can go unseen. The largest accepted experiment gets one boundary and takes minutes to check. These checks cannot see a read that only changes for later prices or volumes inside the input's range, such as a band between two input prices; a read of a later bar's wicks, of a later bar at one price, of its size beyond what the wide and narrow bars reach (range, body, high to low ratio), or of two later bars in a row that both rise or both fall; or a read of the same bar's later prices, which is intrabar order. A clean result proves nothing beyond the changes made. Nothing is written to any home, and nothing reaches the paper ledger.

## Reversal

Keep the original input digest and report the changes made if another diagnostic is adopted. Never classify changes at or after a corrected candle as earlier reads. Raising the boundary count or the work budget changes only coverage and cost.
