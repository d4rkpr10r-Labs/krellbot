# 0953 — Detach private experiment inputs

## Context

Strategy ids, labels, notes, forecast sources and data files can contain paths, secrets or private notes. A digest alone cannot establish provenance or redistribution rights. A draft from someone else is untrusted bytes.

## Options

Pattern-based redaction can miss secrets and changes the exact pack. Shipping a workspace risks unintended disclosure. A reference by digest leaves unknown resources on the originating computer. A closed list of step codes would refuse experiments that main records: a spot run marks a protection halt `locked` and an unpaid buy `unfunded`, and an event run can carry the paper ledger's own refusal codes.

## Decision

A draft is the sealed experiment without its pack, provider, market and input data. Only SHA-256 digests link it to them. Everything else keeps the manifest's own schema, step codes included. The reader measures size, object count and nesting before it parses. While it parses, it refuses an integer longer than 15 digits before converting it, and requires unique keys and no fractions or non-finite numbers. It then checks the schema, ordered steps and matching digests. Reattaching needs both digests, then the manifest reader's full checks. One exception carries the shipped rehearsal pack and its 50 synthetic bars, when both match their pinned digests. Reading never runs a strategy or writes anything. Verification stays a separate step.

## Consequences

The built-in synthetic demonstration verifies in a fresh home without files. Other experiments need two local attachments. A draft still discloses times, simulated cash, fees, fills, step codes, the fee model, holdout bounds and the engine identity. A digest can identify a public pack or dataset, and prices with their times can identify the market, so a draft is not anonymous. Operators must decide who may see those details. A large draft still takes time and memory to read, so check an untrusted one where the check can be stopped. An author can fabricate a draft and recompute its digests. Neither reading nor reattaching grants trading rights, arms a run or runs a strategy. If the shipped rehearsal changes, its example stops travelling until the pinned digests are reviewed.

## Reversal

Add an explicitly reviewed digest pair for each further redistributable example. Keep the default detached and version any wider portable format.
