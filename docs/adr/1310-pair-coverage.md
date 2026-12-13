# 1310 · Preserve opposing quote and settlement evidence

## Context

The shortlist treated two present book objects as usable even when one had no asks. Both views supplied a currency from the venue name, so a contradictory recorded currency could produce a false debit or paired size.

## Decision

Validate the observed settlement currency before estimating costs or walking depth. Require Kalshi USD and Polymarket pUSD. Preserve any valid opposite fill as unmatched. Require at least one opposing pair of asks to show shortlist equivalence, keeping the exact rule decision separately. Missing prices still permit an explicitly reviewed simulation of one-sided exposure. Fee expiry continues to prevent a charge or fill without changing settlement terms.

Before displaying a result, the workstation checks opposing sides, currencies, fill status, requested size, the minimum of the two filled quantities and each unmatched remainder. Use integer units at the original twelve-place precision. A quote without size cannot supply a matched fill.

## Consequences and reversal

The shortlist can report fewer eligible pairs without deleting reviews. The result retains both currencies and residuals. No request places an order. Reverting would again conflate a present book with a usable quote. A new settlement currency needs explicit support and a documented model.
