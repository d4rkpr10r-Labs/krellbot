# 0910 · Check archived observations before releasing a replay file

## Context

A watch can survive failed reads, rule revisions and changes of outcome tokens. Concatenating every successful read could span a missing interval or a different contract. A watch title can also contain personal text. A price history has no executable book.

## Decision

Check a bounded range of one saved contract twice, once for review and again at download with the exact sequence numbers and recording digest. Use an authenticated local request with CSRF. Check for withheld test outcomes before reading and before returning. Work from a temporary read-only snapshot and release the SQLite read lock before expensive frame checks. One request per workstation process may stage or download a range at a time.

Check the recorded clocks, expiry, stored revision, contiguous sequence and original book and fee evidence. Use the existing replay validator, including the Polymarket condition and ordered token checks. Require canonical stored records and reject extra fields, path or credential indicators. Leave the watch label, local configuration and ledger out. Preserve the v1 bytes and SHA-256 domain so replay can check the exported file directly.

## Limits and reversal

Sequence numbers and the preceding gap describe this local archive. The portable file holds only its contiguous observations. The declared source cannot prove origin or identify each observation's network transport. Check venue redistribution rules before sharing. Removing this route leaves both archive and replay formats intact.
