# 1109 · Resolve explicit English strategy requests locally

## Context

The existing draft tool accepts complete declarative packs and validates
them immediately. A user should be able to describe a starter and its
trade-offs, then inspect the resulting rules before any other action.

## Decision

Keep the common Krell and MCP draft tool, operator policy, secret
refusals, actor identity and audit trail. Accept one bounded English
field by itself. Resolve a whole sentence against an hourly starter or
a moving-average crossover. Require explicit controls and an exact
market from the paper coverage table. Lint in memory before saving.
Generate the ID through the existing draft service and leave a new
revision in draft state. Omit the sentence from audit parameters, and
record the saved revision id instead. Treat a null `english` as not
sent, and an empty one beside a pack too, so pack callers keep their
behavior.

## Consequences

This is a deterministic subset of English. Unsupported requests fail
closed. The draft tool listing is at its byte budget, so the field has
no description. A sentence that does not fit is refused with the
templates and both sentence forms instead. Neither arbitrary code nor an
external inference service is needed. Equivalent requests reuse their
draft. A previously reviewed revision cannot be demoted. A future parser
can add tested forms without changing pack bytes, authority boundaries
or the tool allowlist.

The sentence sets only the market, allocation, stop and SMA lengths. The
starters' other rules are copied as they are. Two of them use absolute
thresholds set for SUIUSD: mean reversion needs a 20-hour close standard
deviation above 0.75, and range breakout needs hourly volume above 150.
These carry over to any market without scaling, so on another market
they may always or never pass. The result's note says the draft is
unvalidated and not adjusted to the market. The person reviews it before
validating.
