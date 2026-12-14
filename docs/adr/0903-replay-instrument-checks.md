# ADR 0903 · Check both Polymarket outcomes on replay

Market ID alone cannot detect swapped outcome books in a recording. A
provider read checks each token, but the earlier file kept only the prices.

Preserve the condition ID, YES and NO tokens and protocol version from the
Gamma market read and independently from the rows that identified the CLOB
books. Check their equality during capture and replay, and require one
mapping throughout a recording. Keep the existing frame envelope and
Kalshi ladder validation. An optional expected recording digest detects
otherwise plausible edits when the user has an earlier reference.

Inferring missing tokens from today's market could invent historical
evidence. Old unbound Polymarket frames therefore remain inspectable files
but cannot drive fills. Timestamps, cap checks, local replay isolation and
paper order matching are unchanged. A future format can replace these
bindings with versioned equivalents while retaining a reader for this one.
