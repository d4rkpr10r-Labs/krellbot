# 1011 · Forward paper accounts for execution plans

**Context.** A one-shot replay cannot demonstrate a continuing grid position. A shared spot
wallet cannot identify different lots' independent stops or reserve a contract's collateral.

**Options.** Flatten holdings into a shared balance, use one disposable replay per tick, or
keep a separate revision-bound account and reuse the existing deterministic execution model.

**Decision.** One local forward-v1 account per validated revision starts flat against recent
closed warm-up data. The operator submits the next observation and the prior receipt.
Reconstruct only from the committed history and that observation. Refuse changes to prior
fills. Compute a second candidate containing only reductions. The freeze generation, global
loss check and atomic ledger write share the entry gate. A freeze or breached reduction
candidate permits only reductions. A manual close retires the account once flat.

**Consequences.** Each pool remains visible to paper risk, including closed losses. Submitted
marks expire locally and never price other holdings. Positive results cannot hide losses in
other pools. The account is paper-only and progresses when the user submits data. History
grows with observations. Content hashes detect corruption and stale requests, not malicious
local edits. Imported evidence has no authority to initialize a balance.

**Reversal.** Disable new starts. Continue processing reductions until flat, retain the
ledgers for exposure and history, then retire the route. Pure replay is independent.

### Time at entry admission

Checking time only on arrival lets a previously eligible observation expire
during replay or while waiting for the entry lock. Check the closed interval
again under that lock after risk evaluation. If the bar is now in the future
or at least one interval old, select the already computed reductions-only
result. Keep the observation and any permitted exits. This changes neither
the replay clock nor the definition of a closed candle.
