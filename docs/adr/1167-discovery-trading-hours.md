# 1167 · Check trading hours before using a recorded price

## Context and options

Checking only the current open status can admit a market update or book
from before opening. Matching terms across snapshots can also repeat a
wrong settlement unit. Discarding the whole archive would lose evidence
about gaps and market transitions. Check each price at its point of use.

## Decision

Discovery requires an open, unlabelled unit contract with USD on Kalshi
or pUSD on Polymarket. The market update, quote and capture must each
fall at or after opening and strictly before closing. Check the latest
price and every earlier observation used for comparison. Stop at the
first unusable observation. Preserve the current-time checks and the
local forecast holdout on trials.

Wallet research applies the same checks to the first later observation
that would supply a fill. The simulated intent after the chosen delay
must also be within the session. Keep its skip receipt and never search
for a better price. The earlier bracketing record establishes continuity
only.

## Consequences and reversal

Invalid observations stay in the archive. They cannot justify a mover,
trial or paper fill. Valid inputs keep their original evidence and fee
calculation. A provider allowing pre-opening execution or a new settlement
unit would require explicit versioned rules before admitting those prices.
