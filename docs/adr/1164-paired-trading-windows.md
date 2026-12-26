# 1164 · Count a pair's evidence only from reads taken while the market was open

## Context

The shortlist quotes, the native pair review and the two-leg study all check
a capture with one function, `recorded_leg`. It checked the reference time
against the opening and close, and each read's age, but not when each read
was taken. A market record or book read shortly before opening is still
under 60 seconds old once the reference time passes the opening. It could
then give a quote, let a native review approve and fill a study leg.
Discovery and wallet copies already refuse such reads (ADR 1167).

## Options

Refusing the whole study would hide the other venue's exposure. A new
reason code would need new screen text, and the panel refuses an answer
with a code it does not know. Reusing `ineligible` in the shared check
keeps the codes, the answer shapes and the review digests.

## Decision

`recorded_leg` returns `ineligible` when the market record or the book was
read before that market's `open_ts_ms`. A read exactly at opening counts.
The close stays exclusive through the existing reference-time check. Every
read is at or before its capture, and the capture at or before the
reference time, so the rule covers the capture and the reference time too.

- Each venue's reads are compared only with its own opening time, never
  with the other venue's clock. A book stamped after its capture is already
  refused by the recording parser.
- A market record read before opening fails even when its book is later.
  Its status and terms come from before trading began.
- A capture without an integer opening time cannot be read. It stays
  `invalid` and never reads as open.
- The earlier refusals keep precedence: `source_change`, `terms_change`,
  `currency_mismatch`, `settlement`, `no_depth` and `stale`.

## Consequences

The shortlist shows that venue as `ineligible` and blocks
`unverified_frame`, so a native review cannot approve from it. A study,
even under an earlier approval, fills nothing on that leg and shows the
other leg's fills as unmatched. Identities and review digests hold no
times, so saved decisions read and match as before. Study results are
never stored. The panel's words for `ineligible` now name this case.

## Reversal

Remove the opening comparison from `recorded_leg` and the added words. A
venue with a real pre-opening session needs a versioned rule first.
