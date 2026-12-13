# 0411 · Bring contract discovery into the first viewport

**Context**  In a fresh home, the additional paper and research sections pushed search outside the initial screen at both 390 × 844 and 1440 × 900. A saved list or an open research form can grow further.

**Options**  Hide all other tools behind a new tab, automatically load the user's watchlist on arrival, or keep existing tools in the document and move focus to them on request.

**Decision**  Put the provider, compact shortcuts and current search or contract first. Keep tools mounted below. Move focus to the requested region without triggering any data read, changing the URL or activating the first command. Show the existing error and recovery action first on an invalid link. Label the provider explicitly.

**Consequences**  Search and local tool state survive keyboard jumps. Loading a tool remains a separate deliberate action. The page can still be long when multiple tools are open.

**Reversal**  Remove the jump controls and restore the previous section order. Neither browser history format nor stored watches change.
