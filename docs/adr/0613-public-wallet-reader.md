# 0613 · Track only public Polymarket observations

## Context

Operator research needs repeatable public trade observations. A pasted string can also be a private key or a URL. Provider prose is unrelated to execution and may contain hostile instructions.

## Options

An account connector would introduce credentials and unnecessary authority. Arbitrary URLs and browser requests would move the address into additional network and logging contexts. Use a dedicated, explicit local research command.

## Decision

Version 1 tracks up to eight exact 20-byte public proxy addresses. Adding and removing are local. Refresh sends the chosen address to Polymarket's fixed HTTPS public trades endpoint under a separate nonblocking writer lock. Preserve the original observation time per trade, and retain the newest 500 distinct normalized rows per wallet. Require a canonical file with a checksum and validate the entire schema again on read. An invalid response preserves the previous snapshot. Ignore social metadata.

## Consequences and reversal

Only the most recent 100 rows can be observed per request. A returned transaction may have several legs. Equal normalized legs collapse, so history is partial even on an apparently short response. A local checksum detects accidental changes and cannot authenticate the provider. Remove an address to erase its retained trades. Disable this independent reader to reverse the decision. No paper or live account needs migration.
