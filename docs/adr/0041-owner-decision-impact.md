# 0041 · Show the reach of each owner decision

**Context** Joe needs to review the proposed n+1 workflow, Guided Run scope,
smoke job and PR template. A branch may carry an older implementation through
a secondary parent even if its immediate base points elsewhere.

**Options** List direct children, search only the latest owner heads, or combine
Git history with declared PR bases. The first two methods miss some stacks.

**Decision** Keep current proposals as working defaults pending written
review. Show the exact base and head of each choice and the additional hunk
for its alternative. Trace each original implementation through Git parents
and each open PR base until no new downstream PR appears.

**Consequences** A changed decision can affect multiple stacks. Report the
union once, then rebase and rerun checks in dependency order. The map
identifies impact only. Neither a listed revision nor a document grants
approval or changes protected files.

**Reversal** Archive the lists when these roots land and use the normal
per-PR review evidence for remaining work. Keep the recorded decisions.
