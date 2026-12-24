# 0613 · Track only public Polymarket observations

## Context

Operator research needs repeatable public trade observations. A pasted string can also be a private key or a URL. Provider prose is unrelated to execution and may contain hostile instructions.

## Options

An account connector would introduce credentials and unnecessary authority. Arbitrary URLs and browser requests would move the address into additional network and logging contexts. A second HTTP client would repeat the shared transport's checks and skip the worker's request limits. Use a dedicated, explicit local research command on the shared transport.

## Decision

Version 1 tracks up to eight exact 20-byte public proxy addresses. Adding and removing are local. Refresh sends the chosen address to Polymarket's fixed HTTPS public trades endpoint. It uses the shared public transport with a host list of its own, so market reads cannot reach that host and wallet reads cannot reach the market hosts. It takes a slot in the observation worker's Polymarket request window and waits out its pause after provider failures. A separate nonblocking writer lock serializes changes. Preserve the original observation time per trade, and retain the newest 500 distinct normalized rows per wallet. Require a canonical file with a checksum and validate the entire schema again on read. An invalid response preserves the previous snapshot. Ignore social metadata.

## Consequences and reversal

Only the most recent 100 rows can be observed per request, and the public feed can be late. A returned transaction may have several legs. Equal normalized legs collapse, so history is partial even on an apparently short response. A local checksum detects accidental changes and cannot authenticate the provider. A refresh shares one Polymarket pause with the worker across both hosts, so a failure on either delays the other. Remove an address to erase its retained trades. Disable this independent reader to reverse the decision. No paper or live account needs migration.
