# 1306 · Reproduce cross-market studies from detached inputs

## Context

A frozen BTC study (ADR 1302) holds private market references, contract terms, pack text and recordings. Sharing the report as it is would redistribute them. A single checksum would hide which case, alternative or step differed, and a draft whose own digests were trusted could be resealed with any result.

## Options

Shipping the cases with the report leaks the inputs. Shipping only `study_sha256` gives a receiver nothing to compare and no first difference. A second encoding, parser or comparison would drift from the experiment manifest and verifier (ADRs 0951 and 0952).

## Decision

`krellbot.application.study_transfer` builds a closed, bounded v1 draft from a study it runs itself. Each decision keeps its case digest, its clocks, the three probabilities, each alternative's run with every replay step, the outcome and the effect. Every other field of its row is bound only by `decision_sha256`. The draft also keeps the effects, coverage, common scores and `study_sha256`, and names the study's engine, which leaves out the Python version. It uses the manifest's canonical encoding, byte limit, unique keys, strict integers and step, fill and cost rules. Before parsing it counts objects and arrays, keys and list items against limits derived from the schema itself.

Reading a draft never runs a strategy. Verification checks the engine and every case digest first, then reruns the whole study in the receiving home and compares every field in a fixed order: case, alternative, step, then the aggregates. It names the first difference. The draft's digests, `transfer_sha256` included, are never evidence. A decision the sending home blocked travels with no evidence, so once the inputs are checked and before anything runs, verification returns `unverifiable` with the reason the draft claims. Inspection lists those decisions. A decision the receiving home blocks stops verification with that case and reason and no result. An unreadable registry or lock store returns the study's refusal. A disputed decision can be rerun alone. It is the decision the full study gives, and the result names the aggregates it cannot check.

## Consequences

Library only: no screen, route or command calls it, and a verified draft is research evidence, never market performance. Receivers need the original cases in order and the same release and dependency lock. The draft reveals times and simulated amounts, and low-entropy digests can be recognized. No home can verify a draft holding a decision the sender's home blocked. A rerun of another decision still works.

## Reversal

Keep the v1 reader when the projection or the study changes, and version the draft with the study. Removing the module changes no study result or ledger.
