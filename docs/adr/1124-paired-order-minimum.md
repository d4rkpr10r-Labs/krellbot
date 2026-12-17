# 1124 · Check the remaining order size at each price level

## Context and options

[ADR 1304](1304-paired-depth.md) models a separate purchase at every price. A valid request can fill only partly. Testing the minimum on the fill would discard that evidence. Testing only the initial request lets an undersized remainder buy more at the next price.

## Decision

Check the remaining requested size against the same venue minimum before each new purchase. Keep partial fills. A remainder equal to the minimum is eligible. A smaller remainder ends the leg without fees for the unused level. Never round up the request.

## Consequences and reversal

Both local simulation routes include `next_order_minimum` in the affected leg and its result digest. The panel checks the minimum against the selected market snapshot, request and remainder. Input and review digests stay unchanged. Earlier results that bought through this boundary need a fresh simulation. The paired study has no account, funding or settlement effects.

Changing to a single order across prices would require a separately versioned simulation with its own fee rounding and evidence. Retain these checks for the separate purchases defined in ADR 1304.
