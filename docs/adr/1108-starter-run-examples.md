# 1108 · Pin allocation examples to shipped starter packs

## Context

A starter title cannot identify the rules that produced a displayed
result. The starter picker reads a catalogue from the local workstation,
while the first-run wizard can display its bundled cards before connecting.

## Decision

Generate examples from every educational starter in the shipped
catalogue. Run the original allocation plus two smaller limits with the
same versioned simulator and synthetic prices. Preserve the original
pack, data, scenario, decision and ledger hashes. Associate local wizard
cards with their bundled examples. Require exact field agreement for a
fetched starter before displaying its pinned result. Label the original
market regardless of wizard overrides. Store selection only in memory.

## Consequences

A changed starter requires fresh evidence. A local draft cannot inherit
this example by copying the strategy name. These alternatives describe
one synthetic window and are independent of the subsequent handoff to
paper. Removing this readonly control does not affect saved data.
