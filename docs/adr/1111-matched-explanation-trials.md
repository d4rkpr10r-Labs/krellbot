# 1111 · Trial against competing tools

**Context** C-11 asks for a counterbalanced trial against Jesse or
Freqtrade, Homerun and Bot for Kalshi: at least 25% lower median time
with no accuracy loss. Running it is the owner's. The C-09 kit
([ADR 1110](1110-first-decision-study.md)) already times and grades
pinned Krellbot tasks.

**Options** Pin answer keys for the other tools in this repository, or
let the owner write them. Compare unmatched groups, or have each person
use both tools. Count only correct answers' times, or count every other
outcome as the time limit.

**Decision** Three slots, each scored alone, one per Krellbot path: the
C-09 spot, Kalshi and Polymarket tasks, unchanged. The repository cannot
check the other tools' screens, so the owner records each tool, version,
task and key in a local setup file, and the script times and scores
nothing until all are filled in. Twelve people each do all six tasks:
each slot order twice, and Krellbot first for six people in every slot.
A task counts at its time only when fully correct, unaided and under ten
minutes; anything else counts as ten minutes. A slot is met when
Krellbot's median is at most 75% of the other tool's, compared in whole
numbers, and Krellbot has no fewer fully correct answers and no fewer
correct per part. Consent, codes, fingerprints, private folders and the
complete-cohort rule follow C-09. It is a standard-library study script
outside the package.

**Consequences** Krellbot's tasks stay pinned to the shipped app through
the C-09 tests. The fairness of each other tool's task rests on the
owner's setup and a second person's check. A result describes these
people and tasks only.

**Reversal** Raise the protocol version with any change to tasks, setup
fields or scoring, and run all twelve sessions again.
