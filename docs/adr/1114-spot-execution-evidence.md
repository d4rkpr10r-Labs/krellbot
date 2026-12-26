# 1114 · Bind the public spot comparison to its measurement

## Context and options

The public two-engine comparison is portable and repeatable byte for byte.
The 30-sample timing report records a commit and machine separately.
Adding host metadata to the portable comparison would break independent
reproduction. Publishing two unrelated files cannot establish that the
comparison passed before the timing began.

## Decision

Add an opt-in execution report around the unchanged comparison and
native timing formats. Recompute agreement with the public pins before
starting any timer. Check the revision and machine at both ends and
require every native sample to match the comparison, including its
ordered events, decisions, fills and cash history. Include the native
receipt in each timing. Keep the independent interpreter untimed.

## Consequences and reversal

The portable comparison stays identical across machines. The execution
report is specific to one run. Its hashes support consistency checks
without authenticating the recorder. Removing the wrapper leaves all
public fields, original commands, gates and checked artifacts intact.
