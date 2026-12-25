# ADR 1121. Keep the measured application separate from the runner checkout

**Context.** A branch with the v2 collector can lack the integrated speed
changes. A fresh clone also lacks the local integration commit. Checking
that commit out directly loses the newer handoff command.

**Options.** Rely on manual copies and the operator's current branch, or
require an explicit application commit and build two isolated worktrees.

**Decision.** Use an explicit commit, local Git transport and an optional
digest-pinned bundle in a private repository. Run the existing v2 driver
on both applications. The comparison v1 report binds their original files,
source trees, locks and driver hashes. Keep archived verification separate
from collection. Only an operator can establish dedicated hardware.

**Consequences.** Fresh runs require prefilled dependency caches and disk
for two builds. Each attempt gets a new directory. The archived control
has no stage timings. Fresh controls and candidates must carry all nine.

**Reversal.** Keep the original reports and use the manual fixed-runner
procedure. Version the comparison format for any incompatible change.
