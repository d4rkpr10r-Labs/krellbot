# 0827. Recognize local paths within public pack metadata

## Context

A label such as `csv:/home/demo/input.csv` can contain an absolute
path after a colon. A bracketed Windows drive or network share has
the same problem. The earlier separator list missed these forms when
checking an exact strategy download or a draft bundle.

## Decision

Extend the shared metadata check to recognize path starts after
punctuation, including Unicode quotes. Retain symbol separators such as
`BTC/USD` and the opening slashes of HTTP and HTTPS references. Reject embedded usernames or passwords in spot plan metadata and named
forecast sources. Preserve the general export rule for a public
non-key-like username in other formats and the existing checks for file URLs, credentials, private notes and webhooks.

Refuse suspect content rather than editing the bytes of a revision. A
blanket ban on slashes would reject ordinary market names. A finite list
of quotation marks would miss other punctuation.

## Consequences and reversal

The schema, canonicalization, digest domains and order behavior stay
unchanged. A flagged revision must be corrected locally before sharing.
This syntax check cannot classify arbitrary prose as public or private.
If an ordinary source notation conflicts, narrow that separator rule
with a tested public example while retaining all privacy cases.
