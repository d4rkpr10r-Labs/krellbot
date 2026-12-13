# 0037 · Separate wave delivery from acceptance

**Context**  A reviewed PR may still target an unmerged parent. A matching title or a local passing check does not establish delivery on main.

**Options**  Count PRs marked merged, inspect each merge commit against the fetched main branch, or wait until all branches merge to publish any evidence.

**Decision**  Keep an observation for each original Appendix D row, including its probe and remaining gap. Link the probe to a concrete revision that contains it. Match each PR and extra slice to its own plan item before considering a parent. Count a merge as landed only when GitHub reports the merge and its commit is reachable from the fetched main tip. Keep rollout and acceptance separate. Publish checkpoints in the same four reports used at the wave boundaries.

**Consequences**  A squashed child merge on a stack may be off main even when its contents later arrive under another commit. Inspect that replacement against the entire scope and document it before taking credit. For a closed unmerged primary, credit a recorded replacement only after verifying its merge is on main and the exact replacement changed the item’s probe relative to its first parent. An open supplement still leaves delivery in flight. Human and fixed-runner evidence remain independent.

**Reversal**  The reports are projections of GitHub data and the observation register. A later renderer can regenerate the same files without changing the plan, tests, delivery gates, deferrals or tracker.
