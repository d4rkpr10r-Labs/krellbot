# 0825. Recheck Discovery trial eligibility in the receiving home

## Context

The Discovery feed pins a neutral scenario to two or more comparable
open books. A selection can remain fresh while a forecast group becomes
sealed or a family policy changes. The recording hash binds the submitted
books. It conveys no permission to run a simulation.

## Decision

Consult the receiving forecast holdout for the validated provider,
market ID and event family. Keep public price context visible. Omit
the trial object and show the same generic unavailable state whenever
the family is protected or eligibility cannot be established.

For a submission, pass the receiving home to the existing private replay
path. This checks current eligibility before simulation and again before
returning a result. A previously offered trial can therefore fail
without the recording hash changing.

## Consequences

The existing 409 refusal discloses no outcomes, hidden event counts or
policy links. Unrelated contracts can still be tried. No new capture,
automatic retry, reveal or strategy arm takes place. A user who already
holds an earlier paper result retains that historical artifact.

## Reversal

An alternative trial engine must apply the same local checks without
depending on the visibility or age of a button.
