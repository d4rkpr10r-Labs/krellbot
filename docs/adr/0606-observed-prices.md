# 0606 · Observed prices on open paper positions

**Context** A last simulated trade can be old, can include slippage and may have come from another run. Current value and the loss control have to agree about stale observations. The historical ledger must still reconcile the wallet at each fill.

**Options** Reprice historical fills retroactively, carry the last simulated price forward, or maintain a separate current valuation. The first breaks historical replay. The second can conceal drawdowns.

**Decision** Apply the same observed-price function to current pool values and loss checks, even with limits off. Use the completed spot candle or the executable-side best bid for the held outcome. Check native identity, price grid, clock and policy age. Expose the source, observation time and remaining lifetime. Drop monetary estimates on expiry or uncertainty without dropping the position. Preserve historical fill snapshots and label them as history.

**Consequences** A check on an open event holding also reads its public book to value it. That read checks the outcome token mapping on its own and stays out of the paper and replay comparison, which keeps only strategy evidence (ADR 0904). A missing book cannot turn an open position into a sale. The exposure endpoint remains read-only and makes no market requests. A closed candle or bid cannot establish executable size. The local versioned observation cache and the historical fill ledger remain separate.

**Reversal** Preserve historical observations and switch the read projection to another versioned observation policy. Expired, missing or unverifiable prices must still withhold current value.
