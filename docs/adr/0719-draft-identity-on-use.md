# 0719. Use a saved revision only as the bytes its id names

## Context

A saved revision's id is the SHA-256 of the canonical bytes the draft store
wrote, once, under `drafts/<strategy>/<id>.json`. The file can still be
replaced or damaged afterwards. Download, revision comparison, applying a
revision to a paper run, TradingView alerts, grid, basket and margin plans
and joint replays already refused a file that no longer hashes to its id.
Every other use read the file as it was: opening a revision in the
workstation, saving it again, editing, validating (which then approved the
new rules under the old id), the layout save, research runs, sweeps,
walk-forward, batches, portfolios, Krell's backtest and compare, export,
an import's "already here" check, the live guardrails, the live preflight,
and paper and live starts. A paper start also read the file twice, once to
check it and once to arm it.

## Decision

`StrategyDraftService.checked_revision(id)` reads the file once, as a
regular file of at most 1 MiB (`MAX_REVISION_BYTES`), hashes those bytes,
and parses the pack from the same bytes. A file that does not hash to its
id, or does not hold a JSON object, raises `RevisionChanged`; one that
cannot be read raises `RevisionUnreadable`, an `OSError` as before.
`RevisionChanged` is a `RevisionNotFound`, so every caller that refused a
missing revision refuses a changed one. Validation, the summaries that
saving, editing and validating return, `get(..., checked=True)`,
`pack_for_arm`, `mark_deployed`, the layout save, research jobs,
portfolios, export and the import check use it. Krell's research read
hashes its own bounded read the same way. Callers that check the digest
themselves (grid, basket, margin, joint) and the metadata-only reads keep
the unchecked `get`. The library list hashes nothing; a changed row is
refused when it is used.

The answer is `revision_changed` with words that name the next step: open
another saved revision, save it as a new revision and validate it (export
says to put the file back or move it out). Grid, basket and margin plans
and applying a revision keep their existing refusals.

A paper start by revision arms the content-addressed copy
`agent-packs/<id>.json`, written from the checked bytes, as Krell and
TradingView starts already do; licensing still follows the draft file. A
research job carries the checked pack into the run, so neither reads the
file again. Krell may still show its confirmation card for a changed
revision, bound to the digest it read and without strategy risk; Confirm is
refused and nothing is copied.

## Consequences

The store has always written each revision as these canonical bytes under
their SHA-256, so revisions saved by earlier releases read, validate and
arm as before. The metadata beside a revision is not sealed, as before:
a change there alone leaves the revision usable. A file over 1 MiB, which
no other revision read accepted, can no longer be opened or validated.
Runs already armed are not read by these checks. A live start still reads
the draft file again after the check. This detects accidental or outside
changes; local files prove nothing about who wrote them. Reverting restores
the old reads; copies already written stay ordinary pack files.
