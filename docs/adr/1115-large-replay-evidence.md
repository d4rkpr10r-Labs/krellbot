# 1115 · Name the commit and machine of the large replay

## Context and options

`python -m tests.test_prediction_large_recording` replays the synthetic
10,000-frame, 50-level Kalshi recording through the authenticated import
route. It asserts the decisions, order, cash and observation count, and
prints the size, duration and seven replay hashes. The line names neither
the computer nor the source it ran. Recording `HEAD` alone would miss
local edits, and Git's ordinary status hides some of them. A shared
environment can also load the engine from another checkout than the one
whose commit is named. Changing the test's own output would edit a test
that other work depends on.

## Decision

`bench.large_replay` calls that workload once with its command's
arguments, in a new temporary home with `KRELLBOT_HOME` pointed at it. It
names the commit only when the folder is the top of its own Git
checkout and Git sees no difference from the commit: no modified,
staged or untracked file, whatever `status.showUntrackedFiles` says, and
no file marked assume-unchanged or skip-worktree. Ignored files do not
count there. Every loaded `krellbot`, `bench`, `tests` and `scripts`
module, this one included, must resolve to a file Git tracks in that
checkout, the engine under `src`, so an ignored file that holds loaded
code is refused. It reads the machine with
`bench.runner.fingerprint`, as the walk-forward pair does. It checks the
code, commit, checkout and machine before and after the replay. It
requires all ten reference values, which live in the module so that no
data file can redefine them (ADR 1122), and names the first that differs.
It exposes `ordered_decisions_sha256` and `cash_sha256` under the
benchmark names `ordered_event_sha256` and `final_ledger_sha256` without
rewriting either. It writes the receipt only to a new file in an existing
folder.

## Consequences and reversal

A receipt is one observation, not a speed result. Comparisons need the
same workload and machine digests, and speed claims need the fixed runner.
Passing `validate` cannot authenticate a file or establish which computer
ran the replay: the receipt is not signed, and an edited revision, time
or machine with a recomputed digest still validates. It records Python's
version but not other dependency versions. No Krellbot version enters the
reference. A change to the recording, pack, fee or fill model, or to any
decision stops the command until a reviewed change updates the values.
CI checks the route's 250-frame line against pinned values and the
10,000-frame upload size. To reverse, remove the wrapper. The test, its
command and its values stay unchanged.
