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
regular file of any size (the store never bounded a revision's size, so
this check adds no bound), hashes those bytes, and parses the pack from the
same bytes. A file that does not hash to its id, or does not hold a JSON
object, raises `RevisionChanged`; one that cannot be read raises
`RevisionUnreadable`, an `OSError` as before. `RevisionChanged` is a
`RevisionNotFound`, so every caller that refused a missing revision refuses
a changed one. Validation, the summaries that saving, editing and
validating return, `get(..., checked=True)`, `pack_for_arm`,
`mark_deployed`, the layout save, research jobs, portfolios, export and the
import check use it. Krell's research read hashes its own bounded read the
same way. Callers that check the digest themselves (grid, basket, margin,
joint) and the metadata-only reads keep the unchecked `get`. The library
list hashes nothing; a changed row is refused when it is used. The reads
that had a size bound keep it: download, comparison, applying a revision
and Krell's reads (1 MiB).

The answer is `revision_changed` with words that name two steps, each of
which works with one saved revision or several. Saving the rules a
revision was saved with again puts it back: those canonical bytes hash to
its id, so they are the bytes the store saved, and the workstation's and
Krell's saves (`put_back`) write them back atomically, keeping the
metadata as it was. Other saves keep ADR 1305's rule that the store never
rewrites a revision file it finds: the joint save in Markets still cannot
replace a damaged copy and still says to move the file out. Other rules
save as a new revision, also from the changed one: `edit` decides
"unchanged" by id and does not read the parent's file. Export also says
to move the file out; an import names a changed local copy
(`changed_here`) and says that moving that copy's file out lets it save
the copy it holds, since an import adds new drafts only. A file that
cannot be read is `revision_unreadable` on the draft routes and the paper
start, in plain words; sweeps and walk-forwards refuse it before a job
exists, as an unreadable pack always was. Grid, basket and margin plans
and applying a revision keep their existing refusals.

A paper start by revision arms the content-addressed copy
`agent-packs/<id>.json`, written from the checked bytes, as Krell and
TradingView starts already do; licensing still follows the draft file. A
copy that cannot be written is refused in plain words (`pack_copy_failed`).
A research job carries the checked pack into the run: identity, market,
sweep grid and every walk-forward fold come from it, so nothing reads the
file again. Krell may still show its confirmation card for a changed
revision, bound to the digest it read and without strategy risk; Confirm is
refused and nothing is copied.

## Consequences

The store has always written each revision as these canonical bytes under
their SHA-256, so revisions saved by earlier releases read, validate and
arm as before, whatever their size. The metadata beside a revision is not
sealed, as before: a change there alone leaves the revision usable, and a
revision put back keeps it. Runs already armed are not read by these
checks, and Apply revision can still change a running paper run to another
checked revision. A live start still reads the draft file again after the
check (`docs/milestones/PARKING.md`). This detects accidental or outside
changes; local files prove nothing about who wrote them. Reverting restores
the old reads; copies already written stay ordinary pack files.
