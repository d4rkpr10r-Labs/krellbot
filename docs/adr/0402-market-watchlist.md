# 0402 · Saved prediction markets

**Context** A search result can move between pages or disappear from the current response. Provider identifiers can overlap.

**Options** Browser state isolates one tab. Saving a full copy of a page would make stale quotes look reusable. A home-local list can keep just the locator and a display label.

**Decision** Use an atomic, versioned watchlist with a per-home writer lock. The key is provider and contract ID. Repeat saves preserve the first save time. Read the list on demand, independently of public requests. Saved titles are untrusted display labels. Recheck the selected ID against current public details before any analysis.

**Consequences** Coverage counts distinct saved contracts per provider. Neither the saved label nor the save time asserts valid execution coverage. Saving does not create a paper position or start provider polling. An unknown file version refuses writes.

**Reversal** Keep the version 1 reader and remove the writer and controls. No migration of a paper account is necessary.
