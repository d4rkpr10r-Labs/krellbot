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
check it and once to arm it. An id that was not a digest, such as
`../../x`, was joined into a path as it was.

## Decision

A checked read and the web paper start take only an id of 64 lowercase hex
digits, as the store names every revision. Any other id is not found, with
the answer a missing revision gets, and no file is read for it.

`StrategyDraftService.checked_revision(id)` reads the file once, as a
regular file of the size its open file reports (the store never bounded a
revision's size, so this adds no bound), hashes those bytes, and parses the
pack from the same bytes. A file that does not hash to its id, or does not
hold a JSON object, raises `RevisionChanged`, a `RevisionNotFound`, so
every caller that refused a missing revision refuses a changed one. A file
that cannot be read whole, or grows while it is read, raises
`RevisionUnreadable`, an `OSError` as before.
Validation, the summaries that saving, editing and validating return,
`get(..., checked=True)`, `pack_for_arm`, `mark_deployed`, the layout save,
research jobs, portfolios, export and the import check use it. Krell's
research read hashes its own bounded read the same way. Callers that check
the digest themselves (grid, basket, margin, joint) and the metadata-only
reads keep the unchecked `get`. The library list hashes nothing; a changed
row is refused when it is used.

The store still never rewrites a revision file it finds (ADR 1305). A
changed revision is refused as `revision_changed`, with the words the joint
save in Markets already gives: move `<id>.json` out of the drafts folder,
then save it again as a new draft. Once the file is gone, saving exactly
that revision's rules stores it again, from a new save or from the editor
that has it open (`create`, or `edit` from it): nothing is found, so
nothing is rewritten, and its details start again as a new draft. Other
rules save as a new revision, also from a changed one, because `edit`
decides "unchanged" by id and does not read the parent's file. An import
names a changed local copy (`changed_here`) with the same steps and writes
nothing; export names it too. A file that cannot be read is
`revision_unreadable`: the words say it may be open in another program or
may not be a normal file, and name the file to check.

A paper start by revision arms the content-addressed copy
`agent-packs/<id>.json`, written from the checked bytes, as Krell and
TradingView starts already do; licensing still follows the draft file. An
existing copy is read only as a regular file of the expected size, so a
named pipe or a damaged copy there is replaced, and a copy that cannot be
written is refused in plain words that name it (`pack_copy_failed`). A
paper run reads its strategy again on each check, at most 1 MiB of it, so
a paper start refuses a larger file (ADR 0625). Such a revision still
opens, validates and researches; the web start, Apply revision and Krell's
paper arm refuse it as `revision_too_large_for_paper` in plain words,
before a copy is written. A research job carries the checked pack into the
run: identity, market, sweep grid and every walk-forward fold come from it,
so nothing reads the file again. Krell may still show its confirmation
card for a changed revision, bound to the digest it read and without
strategy risk; Confirm is refused and nothing is copied.

## Consequences

The store has always written each revision as these canonical bytes under
their SHA-256, so revisions saved by earlier releases read, validate and
research as before, whatever their size; only paper runs keep ADR 0625's
1 MiB bound. Unchecked reads still join any id into a path, as before;
the routes that start a paper run take only a digest. The metadata beside
a revision is not sealed, as before: a change there alone leaves the
revision usable. Runs already armed are not read by these checks. Apply
revision moves a paper run to the revision's draft file, which the run
then reads on each check. A live start still reads the draft file again
after the check (`docs/milestones/PARKING.md`). This detects accidental or
outside changes; local files prove nothing about who wrote them. Reverting
restores the old reads; copies already written stay ordinary pack files.
