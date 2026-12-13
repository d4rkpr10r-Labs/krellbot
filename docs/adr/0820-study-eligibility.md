# 0820. Protect withheld event families throughout a BTC study

## Context

A second strike in the same event may reveal a held-out answer even when
its market ID differs. Deleting a family link after the forecast split
must not make this possible. Separately, a recording can include a final
label before the last apparently open quote or a change exactly at the
decision. Skipping those frames can leave a seemingly valid study.

## Decision

Check the receiving home's withheld IDs and event families before
running any counterfactual. Include the sealed test and purged identities,
later masked declarations and the transitive union of original and
current policy links. Resolve the original links by the ledger revision
bound into the split. Refuse a missing or unreadable revision. Preserve
provider namespaces. Use the identity filter alone in the study. No
target, error or outcome observation enters the forecast.

Reject recordings with a visible settlement or result through the
decision. Require an unchanged, open contract from the bound observation
through the decision. A fresh quote exactly at the decision cannot
substitute for the earlier quote or a future execution book. An open
contract carrying a result or a reopening after finalization is
inconsistent. Keep the existing unknown result for unverifiable
settlement timing and the later-book requirement for simulated fills.

## Consequences

The same checks cover comparison, export, verification, disputed-decision
reruns and joint paper replay. The user can inspect a detached draft
without calculating an answer in the receiving home. Revealing the
forecast holdout remains a separate operator decision. Existing spot
holdout restrictions still apply. Valid study bytes and the v1 format
do not change. Unlinked families cannot be inferred from free text.

## Reversal

A future format may include an independently sealed family membership
list. Preserve the revision lookup for older studies and the rule that
a later policy change alone cannot release withheld data.
