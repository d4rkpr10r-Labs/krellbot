# 0716. Reattach Research candles as experiment inputs

## Decision

Accept a complete Research CSV as an alternative to a candle JSON
attachment for spot experiments. The operator supplies the exact venue
and pair. These must belong to the attached pack. The pack determines
the timeframe. CSV files have no evidence of market identity of their
own. Selecting a file never establishes where its prices came from.

Convert the attachment in memory into the existing v1 candle document.
Use the canonical experiment input hash across both representations.
Keep decimal precision. Expand the bounded scientific notation emitted
by the cache writer into fixed decimal strings. Line endings and final
newline do not change this hash. The separate cache file digest remains
a digest of the original bytes.

Reject the entire attachment on a wrong header, unexpected column,
formula, missing interval, malformed value or unsupported encoding.
The cache parser can skip rows, which would make a whole-file experiment
ambiguous. The same spot verifier still checks the receiving holdout,
ordered actions and ledger. Only an explicit command reads attachments.
Paths, filenames, raw CSV and market names stay outside portable drafts.

## Consequences and reversal

This starts a fresh experiment with explicit next-open costs over the
entire file. It cannot recover a selected window, model or cost settings
from a historical job. Imports retain the existing digest and privacy
rules. Only the existing pinned synthetic pair may travel with a draft.
Removing CSV conversion and its format selector leaves previously
exported drafts verifiable with equivalent v1 candle JSON.
