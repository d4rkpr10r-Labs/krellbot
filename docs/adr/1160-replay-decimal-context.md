# 1160 · Reproducible arithmetic for grid, basket and margin replays

**Context** Earlier replay entry points set precision to 60 digits but inherited
the caller's rounding and traps. Rounding down can change basket drift and
the liquidation boundary of a leveraged position. Trapping inexact results
can interrupt a valid replay. Neither setting belongs to the recorded inputs.

**Options** Change the process defaults, include each caller's arithmetic
settings in the model, or use the same local context as forward paper runs.

**Decision** Enter a fresh 60-digit Decimal context for each grid, basket
and margin replay. Use the standard half-even rounding and traps for the
whole run, including validation and receipt generation. Keep explicit lot
rounding and the existing model versions. Restore the caller's context on
return and on refusal. Set all fields explicitly so edits to the host’s
`decimal.DefaultContext` cannot change receipts. Use exponent limits of
−999999 and 999999, capitals enabled, clamping disabled, clear flags and
traps for invalid operations, division by zero and overflow. Basket allocation
validation checks exact weights, so the host exponent limit cannot change
which packs pass. Margin liquidation calculates its boundary in exact
fractions with adverse tick rounding. Its exact ledger refuses values it
cannot store.

**Consequences** The integrated engines already use their fixed contexts.
The regressions pin ordinary-default decisions, cash and digests on the
shipped baseline `1e7fde6dc` and compare hostile caller and prototype
settings against those same receipts. The earlier branch's sample receipts
use older engine paths and fixtures. They remain linked on #1137 for
historical comparison. A receipt previously generated with unusual caller settings
may disagree with a rerun. Retain the original evidence and report any
difference. No account state changes.

**Reversal** Reverting this ADR and its tests does not change the shipped contexts. Keep stored receipts intact. Any intentional change to model
arithmetic requires a new model version.
