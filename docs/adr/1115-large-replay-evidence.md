# 1115 · Name the commit and machine of the large replay

## Context and options

`python -m tests.test_prediction_large_recording` replays the synthetic
10,000-frame, 50-level Kalshi recording through the authenticated import
route. It asserts the decisions, order, cash and observation count, and
prints the size, duration and seven replay hashes. The line names neither
the computer nor the source it ran. Recording `HEAD` alone would miss
local edits. Changing the test's own output would edit a test that other
work depends on.

## Decision

`bench.large_replay` calls that workload as its own command does, once,
in a new temporary home with `KRELLBOT_HOME` pointed at it. It names the
commit only for a clean checkout, using the release build's check
(`scripts.freeze._clean_source_commit`), and reads the machine with
`bench.runner.fingerprint`, as the walk-forward pair does. It checks the
commit, the checkout and the machine before and after the replay. It
requires all ten reference values, which live in the module so that no
data file can redefine them (ADR 1122), and names the first that differs.
It exposes `ordered_decisions_sha256` and `cash_sha256` under the
benchmark names `ordered_event_sha256` and `final_ledger_sha256` without
rewriting either. It writes the receipt only to a new file.

## Consequences and reversal

A receipt is one observation, not a speed result. Comparisons need the
same workload and machine digests, and speed claims need the fixed runner.
No Krellbot version enters the reference. A change to the recording,
pack, fee or fill model, or to any decision stops the command until a
reviewed change updates the values. CI checks the route at 250 frames and
the 10,000-frame upload size only. To reverse, remove the wrapper. The
test, its command and its values stay unchanged.
