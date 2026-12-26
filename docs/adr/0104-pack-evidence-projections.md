# Pack evidence projections

**Context.** The v1 contract fixes exact shapes for job receipts and tick
counts. Sweep and fold records retain run identities but lack full receipts.
Portfolio results share a capital pool. The existing ownership ledger tracks
exits beyond tick-linked stop fills.

**Options.** Overwriting v1 would invalidate previous evidence digests.
Treating search metrics or portfolio returns as individual receipts would
misrepresent validation. A second endpoint would require two reads for
every pack inspection.

**Decision.** Negotiate a v2 record on the authenticated evidence route.
Link multi-run work by checked run identities and show variants explicitly.
Keep those links separate from validation and trial counts. Reuse the
ownership ledger for Decimal quantities, weighted prices and net paper P&L.
Include the added fields in the v2 evidence digest.

**Consequences.** Inspection reads more local sidecar files and one ownership
ledger per relevant venue. Damaged links count as unverifiable. Receipt,
fill, cash, journal and v1 evidence bytes remain unchanged.

**Reversal.** Remove the v2 request header to restore v1 reads. There is no
stored-data migration.
