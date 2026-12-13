# ADR 0901 · Preserve the canonical event pack on replay

A run's budget is a projection. Rebuilding a strategy from it loses the
original four risk amounts, forecast version and decimal spellings. A file's
indentation is also a poor identity because saved runs retain canonical JSON.

Pass the complete saved v2 object and its existing revision to the isolated
engine. Check the canonical bytes against that revision and the pack market
against the recording before simulation. Retain the pack ID inside the private
temporary home. This keeps the order's original strategy identity and makes
a mismatch visible. Matching a digest cannot establish authenticity.

Manual replay remains available as a separate input. This addition requires
no migration. Removing the exact input and its button would leave existing
paper runs, recordings and manual requests readable.
