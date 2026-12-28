# 0042 · Order reviews by all prerequisites

## Context

The GitHub base alone misses other parents in multi-lane work. A plan
dependency can also be independent of Git history. Reviewing an earlier
revision can invalidate its descendants' checks and sign-off.

## Options

Ordering by PR number is easy to scan but can put a parent last. Using
only the first parent loses side branches. A combined graph lets the
reviewer see the actual order and which pages can proceed independently.

## Decision

Use Appendix D, declared open bases and the first open tip reached on
**every** Git ancestry path. Require full history. Start with #896 and
#933, then prioritize the longest remaining chain with PR number as
a stable tie-breaker. Place at most ten ready PRs on a page. Never put a
parent and child together. Link every change to its risk, a specific
experiment and the live checks. Flag owner decisions separately from
CODEOWNERS routes computed against main.

## Consequences

Generate the pages from the same inventory as the daily status. A
missing change note, stale base, cycle or unfamiliar ownership pattern
requires investigation. A digest cannot authorize a merge. A changed
parent needs a fresh stack, checks and review even if the experiment
in the digest is still relevant.

## Reversal

Use a different deterministic tie-breaker in the generator and rebuild
the pages. Keep the dependency checks, evidence and routing intact.
