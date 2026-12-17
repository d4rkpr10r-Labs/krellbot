# 1160 · Reproducible arithmetic for grid, basket and margin replays

**Context** The replay entry points set precision to 60 digits but inherit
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
validation uses the same settings so its nested context cannot change which
packs pass validation under a different host exponent limit.

**Consequences** A replay with the ordinary defaults retains its decisions,
cash and digests. A receipt previously generated with unusual caller settings
may disagree with a rerun. Retain the original evidence and report any
difference. No account state changes.

**Reversal** Restore the previous context handling at the three replay
entry points. Keep stored receipts intact. Any intentional change to model
arithmetic requires a new model version.
