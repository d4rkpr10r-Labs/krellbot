# 0913. Bind Polymarket forecast outcomes to earlier contract evidence

Accepted for S-06c.

## Context

A forecast and a midpoint can refer to the same public market number and event while describing different conditions or differently assigned outcome tokens. The public adapter already returns the contract and its ordered token mapping together. Earlier forecast refreshes discarded that mapping.

## Decision

Save the canonical digest used by the paper comparison when an eligible archived open frame exists at declaration. The latest frame must be no later than the input time and strictly earlier than admission. A gap cannot supply identity. Without such a frame, an explicit open check can bind the mapping. For a forecast linked to a paper run, a validated comparison from an earlier book check also provides evidence. Check the run and pack revision and read its normal inline or sidecar representation. Exposure, fills and returns play no role in scoring.

Use the identity and outcome from the same public adapter call. A resolution cannot establish its own historical identity. Reject a final observation at or before the recorded open check. Dispute incompatible mappings even when both report the same winner. Require the same mapping again when selecting the comparison midpoint. The existing book freshness, horizon and coverage rules still apply.

## Consequences

An unverifiable historical label remains unresolved for a new evaluation. Read existing frozen payloads unchanged, including their original test reveal state. Preserve the original registry database and keep identity evidence in the existing JSON outcome. There is no new polling, trading permission, schema migration or automatic reveal.
