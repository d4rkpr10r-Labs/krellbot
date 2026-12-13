# 0826. Keep recorded order holds visible when the comparison differs

## Context

A difference in position or signal can explain a bar even when an order
also failed an independent check. Deriving paper markers only from the
headline hid those holds. A recurring arm may also inherit a budget from
an existing position, or be unable to verify it. Treating only the
current arm's configured limit as valid dropped those receipts.

## Decision

The windowed view uses the inspector's global bar indices and recognized
codes for paper refusal markers. The bar keeps its comparison result.
The selected marker names the rule and suggests a check. A recorded
paper rule hold explains a pause when the exact armed source was
unavailable. A freeze still takes priority. Unknown codes disclose no
arbitrary text. The original source and digest checks still govern
whether the comparison can be opened.

For an inherited budget, run the existing transfer check once on the
wallet and journal evidence preceding the current arm's first receipt.
A tighter cap applies to future spending. An allocation above a newly
lowered cap is valid only if it equals the prior spending and the new
budget and purchase are zero. The browser compares decimal strings at
an exact common scale. A disputed schedule reports unknown prior
spending even if a freeze took precedence. The reader cannot authorize spending or interfere with exits.

## Consequences

This changes the interpretation of evidence only. No replay,
ordered-event, ledger or cash digest inputs change. The scheduled page
identity still covers the displayed rows and invalidates old selections
when the explanation or verified amounts change. Missing or conflicting
evidence for an exceptional cap leaves the receipt unverified.
