# 1014. Check basket allocations before requesting observations

## Context

The editor could validate a basket that every possible recording would fail.
For example, a target allocation of 80% cannot fit a 79% account cap. Using
different pair splitters for lint and execution could also turn a venue alias
into a second asset.

## Options

Waiting until the operator supplies a complete recording wastes their work.
A separate symbol list in the pack schema could drift from portfolio research.

## Decision

Use the established market identity parser in basket validation and execution.
Require a single settlement currency, one distinct asset per pair, exact target
coverage, 100% weights at execution precision and an invested share within the account cap.
Report field-specific errors while the operator still has a draft. Keep the
existing execution checks on the inputs. No pack is rewritten.

## Consequences

Incompatible 1.1 allocations must be corrected before validation. The original
v1 mode's descriptive targets retain their historical tolerance and meaning.
Digests, market aliases, valid allocations and accounting remain unchanged.

## Reversal

Remove the additional basket checks. The execution path still verifies the
recording and allocation before processing a trade.
