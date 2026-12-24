# ADR 1122. Check both walk-forward workers against the recorded study

## Context

The expanded walk-forward runner compares one worker with two (ADR 0711).
Both use the same engine, workload and harness, so a change in any of them
can move both alike. They then agree on a changed ledger, other input or
fewer fills, and the pair check passes. Agreement alone cannot show that the
16-fold study was reproduced.

## Options and decision

Pinning the whole report would bind the check to one computer, commit and
timer reading. Reading the expected values from `bench/walk-forward.json`
would let a replaced file redefine them.

The runner keeps the pair check. Before it writes a report, it also requires
both runs to match the recorded pair's fill count and its six workload and
result hashes, which `bench/walk_forward.py` holds. Machine, revision and
elapsed time stay each measurement's own, and the pair check still ties
each run to its report's machine. `validate_for_publication` repeats both
checks on a saved report.

## Consequences and reversal

A shared change stops publication and names the first field that differs,
with the value it got and the one expected.
Investigate before comparing times. Passing cannot establish which computer
ran the study or authenticate a file: anyone can write matching values by
hand.

Each receipt names the engine version, so the receipt and study hashes are
those of Krellbot 0.9.7. A release that changes the version changes both
without any model change. The study hash covers everything the study
returns, including its labels, notes and rule text, so rewording those
changes that hash alone. In both cases the runner refuses to publish until a
reviewed change updates the values here and replaces the recorded pair. An
intentional model change also needs its own decision and workload version.
One reference is held at a time: check an earlier measurement at the commit
that held its reference.

To reverse, publish after the pair check alone, as before.
