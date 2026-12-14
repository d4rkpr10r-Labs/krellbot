# ADR 1122. Check serial and parallel trials against the original study

## Context

The two workers use the same engine. They can agree on a changed ledger,
different input or fewer fills. Pair agreement alone therefore cannot
establish reproduction of the 16-fold experiment.

## Options and decision

Pinning an entire output file would bind the check to one CPU, commit and
timer reading. Keep the existing pair validator for internal consistency.
Before publishing v1 results, also compare both workers with the deterministic
counts and hashes observed at 6203beac. Keep these values in the checker
so replacing a report cannot redefine the workload. Continue to check each
run's machine fingerprint against the machine in that report.

## Consequences and reversal

A shared drift now stops publication and identifies the field. Investigate
before comparing times. Passing this check cannot establish host identity or
authenticate an imported file. An intentional model change needs its own
decision, workload version and reference. Retain this v1 check and the
original data so prior measurements can still be reproduced.
