# 1164 · Verify trading hours on both sides of a pair

## Context and options

An open market at comparison time can still have a recent book from
before opening. Using the comparison clock alone can turn that book
into a candidate quote, approval or simulated purchase. Rejecting the
entire simulation would hide the exposure on the other venue.

## Decision

For each Kalshi and Polymarket snapshot, require the market observation,
book when present, capture and comparison to fall at or after the
contract's opening and strictly before its close. Preserve the recording
parser's ordering checks and the evaluation clock's eligibility check.
Use this rule for candidate quotes, native review and paired purchases.

## Consequences and reversal

Withhold the ineligible quote and block native approval for that snapshot.
During simulation report the affected leg as ineligible and keep the
other venue's actual unmatched simulated quantity. Keep the existing
reasons for unsupported currency, missing evidence and stale depth.
Valid review identities, fees and receipt formats remain unchanged.

If a venue supports a separate pre-opening session, give its observations
an explicit versioned interpretation before admitting them to a study.
