# 1117 Keep duplicate fields out of strategy explanations

## Context
A pasted draft can contain two values for one field. A standard browser
parse keeps the last one. The strategy importer already rejects these
documents, but a reader could otherwise review and export the wrong cap.

## Options and decision
Hiding the editor action alone would leave the stored revision reader and
CSV disagreeing. Use the importer’s parser before building an explanation.
Treat duplicate keys and nonfinite numbers as unreadable terms. Offer an
actionable message for these cases and retain the existing incomplete-JSON
message while typing.

## Consequences and reversal
An ambiguous document contributes no market, budget or CSV rows. Editing
it into a single unambiguous set of terms restores the preview. No revision
is modified. A replacement reader must pass the escaped-key, numeric-range
and stale-preview cases before the shared parser can be removed.
