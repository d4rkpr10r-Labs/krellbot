# 1115 · Retain host identity for the large replay

## Context and options

The authenticated 10,000-frame replay checks response size, exact fills,
balance, event count and private storage. Its console output has the
duration and seven hashes. Historical runs provide no complete machine
fingerprint. Inferring the host afterward could misidentify a measurement.
Changing the existing test would move the reference for every branch.

## Decision

Capture exactly that workload, including its timer and assertions, in
a temporary home. Record the revision and machine at both ends. Require
the non-clock fields shared by the original runs at 2b932a8a and 3f895f3f.
The replay engine hashes the ordered events as `ordered_decisions_sha256`
and the complete account as `cash_sha256`. Expose these two hashes under
the benchmark field names without rewriting either.

## Consequences and reversal

The artifact contains one observation. Comparisons require another run
on the same machine, workload and evidence. Serializing a short test,
queue scenario or a pre-existing measurement cannot establish agreement.
To revert, remove the wrapper, keeping the replay command, accepted values,
old observations and browser unchanged.
