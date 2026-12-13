# 1306 · Reproduce cross-market studies from detached inputs

## Context and choices

A study contains private market references, pack text and observations.
A raw export could redistribute them. A single checksum would conceal which
case, alternative or fill differed.

## Decision

A closed, bounded v1 draft carries the experiment engine identity and
three ordered alternative traces per case, including fills and explicit
skips. Use digests for custom text, inputs, decision results, actual
ledger and sequence, and the entire scored study. Use the same canonical
encoding and duplicate-key rejection as the experiment manifest.

Inspection never executes a strategy. Verification requires operator-chosen,
digest-matching inputs and repeats the frozen study with local protections.
A disputed decision can be replayed alone. A single-case rerun cannot
verify the entire study. No imported evidence can become a receipt.

## Consequences and reversal

Recipients need authorized original cases. The draft reveals timestamps
and financial quantities, and low-entropy hashes may be recognizable.
A changed release, Python minor version or lock prevents verification.
Retain the v1 reader if the projection changes. Removing the standalone
command leaves all study computation and persisted ledgers unchanged.
