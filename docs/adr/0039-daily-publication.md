# 0039 · Derive the repository and pinned issue from one inventory

**Context**  Earlier status, delivery and release comparisons ran separately.
A new head could land between reads. A merged slice can also leave its parent
open. At 190 PRs, the issue body is approaching GitHub's size limit.

**Options**  Hand-edit both reports, infer completion from GitHub's PR state,
or reuse the existing comparisons with one set of revisions and reviewed notes.

**Decision**  Render both copies from the same inventory, main revision, notes
and probe list. Check all 107 primaries, map every supplement to its parent and
keep off-main merges distinct. Link a funded-operations observation only after
checking the same revisions against the paper-only boundary. Keep the approval
ledger read-only. In a long issue use GitHub's PR shorthand, retain decision
names and link to any remaining history in the full report.

**Consequences**  The command reads local Git objects and writes reports only
after validation. A missing primary or inconsistent evidence needs investigation
before publication. A reviewer still checks the actual behavior of each landed
change. Only the repository merge process can ship a PR.

**Reversal**  Reuse the separate reporting commands with the same inventory
and manually reconcile their outputs. Archive the dated observations with them.
