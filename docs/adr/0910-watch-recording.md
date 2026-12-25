# 0910 · Check archived observations before releasing a replay file

## Context

A watch can survive failed reads, rule revisions and changes of outcome tokens. Concatenating every successful read could span a missing interval or a different contract. A watch title can also contain personal text. A price history has no executable book. While a forecast holdout is sealed (ADR 1202), an archived market can show an outcome that the forecast list withholds. A capture pass must be able to save while a range is read.

## Decision

Check a bounded range of one saved contract twice, once for review and again at download with the exact sequence numbers and recording digest. Apply the loopback session, CSRF, origin and host checks before reading the 1 KiB body, then refuse query parameters and malformed requests, as other prediction routes do. Every refusal has a fixed code and message, with no exception text or local path. One request per workstation process may stage or download a range at a time, and a stopping workstation ends it.

While the holdout is sealed, refuse any market that the forecast list withholds. Also refuse any market whose archived events the split's grouping joins to a withheld record: the events each record and each sealed row names, and the family links of every saved revision. Test and purged records refuse alike. Check before reading the archive, again after any refusal that could describe the range, and before returning. A holdout, registry or family link that cannot be read refuses the request.

Read each archived row in its own short read-only statement. No archive lock is held between rows, so a capture pass waits for at most one row's read. A row removed during the read is a gap. A locked archive answers `capture_busy` with a retry, and an unfinished write answers `capture_interrupted`. Stage the checked frames in an unnamed temporary file, not in memory.

Check the recorded clocks, expiry, stored revision, contiguous sequence, and the original book and fee evidence at capture's 20 levels. Use the existing replay validator through the recording preview, including the Polymarket condition and ordered token checks. Require canonical stored records and reject extra fields, path or credential indicators. Leave the watch label, local configuration and ledger out. Preserve the v1 bytes and SHA-256 domain, so the preview, the import and private replay compute the digest that the review reported.

Refuse a range over 256 MiB less 64 KiB, and an observation over 2 MiB, so every export fits one streaming import with its options line. The JSON replay route reads at most 2 MiB, strategy included, so a larger replay needs the streaming import. No route that reads prediction recordings has a smaller limit; the 1 MiB routes read spot grid and intrabar files.

## Limits and reversal

Sequence numbers and the preceding gap describe this local archive. The portable file holds only its contiguous observations. The declared source cannot prove origin or identify each observation's network transport. Check venue redistribution rules before sharing. The holdout check withholds more than the forecast list does: a group that grew after the lock withholds every market in it. Like the list's mask, it cannot hide a result that a market page or the operator has already shown. Removing this route leaves both archive and replay formats intact.
