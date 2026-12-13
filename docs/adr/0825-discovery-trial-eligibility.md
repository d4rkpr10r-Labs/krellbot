# 0825. Recheck Discovery trial eligibility in the receiving home

## Context

The Discovery feed pins a neutral scenario to two or more comparable
open books. A selection can remain fresh while a forecast group becomes
sealed or a family policy changes. The recording hash binds the submitted
books. It conveys no permission to run a simulation.

## Decision

Consult the receiving forecast holdout for the validated provider,
market ID and event family. Keep public price context visible. Omit
the trial object. The feed distinguishes a withheld forecast from
unreadable forecast records. A submitted trial uses the same 409 evidence
refusal for both.

For a submission, pass the receiving home to the existing private replay
path. Replay checks eligibility before simulation. Discovery rechecks it
before returning the result. A previously offered trial can therefore fail
without the recording hash changing.

## Consequences

The existing 409 refusal discloses no outcomes, hidden event counts or
policy links. Unrelated contracts can still be tried. No new capture,
automatic retry, reveal or strategy arm takes place. A user who already
holds an earlier paper result retains that historical artifact.

## Reversal

An alternative trial engine must apply the same local checks without
depending on the visibility or age of a button.

## Current integration

Main already applies the shared holdout rule described in ADR 0829. The
trial rechecks eligibility before starting the replay ledger and before
returning its result. A failed check returns the existing evidence-changed
refusal, while the feed keeps its permitted public quote.
