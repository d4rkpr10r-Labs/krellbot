# 0613 · Track only public Polymarket observations

## Context

Operator research needs repeatable public trade observations. A pasted string can also be a private key or a URL. Provider prose is unrelated to execution and may contain hostile instructions.

## Options

An account connector would introduce credentials and unnecessary authority. Arbitrary URLs and browser requests would move the address into additional network and logging contexts. A second HTTP client would repeat the shared transport's checks and skip the worker's request limits. Use a dedicated, explicit local research command on the shared transport.

## Decision

Version 1 tracks up to eight exact 20-byte public proxy addresses. Adding and removing are local. Refresh sends the chosen address to Polymarket's fixed HTTPS public trades endpoint. It uses the shared public transport with a host list of its own, so market reads cannot reach that host and wallet reads cannot reach the market hosts. It takes a slot in the observation worker's Polymarket request window. Failures of the trades host pause later refreshes through a pause record of its own, with the worker's doubling and limits. A separate nonblocking writer lock serializes changes. Preserve the original observation time per trade. Keep each trade time as sent and allow one minute of skew against the local clock. A trade further ahead, by up to a day, means the local clock is behind, and nothing is saved. A trade more than a day ahead, or before 2020, is a malformed reply. Retain the newest 500 distinct normalized rows per wallet. Require a canonical file with a checksum and validate the entire schema again on read. An invalid response preserves the previous snapshot. Ignore social metadata.

## Consequences and reversal

Only the most recent 100 rows can be observed per request, and the public feed can be late. A returned transaction may have several legs. Equal normalized legs collapse, so history is partial even on an apparently short response. A local checksum detects accidental changes and cannot authenticate the provider. The trades host and the market hosts pause separately. A failure or success on one never shortens or extends the other's pause. If Polymarket limits all its hosts together, each side still waits only after its own failures. With normal skew, a trade time can read up to a minute after its first-seen time. Remove an address to erase its retained trades. Disable this independent reader to reverse the decision. No paper or live account needs migration.
