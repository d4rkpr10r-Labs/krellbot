# 1012 · Persistent maker orders across observed books

**Context.** A passive order lives beyond one observation. A replay’s final cancellation
must stay reproducible while an active local paper account continues.

**Options.** Replay all prior snapshots on every check, persist the quote and inventory
state for one step at a time, or reuse the spot bar runner without observable depth.

**Decision.** Retain a separate maker-v1 account per market. A quote check accepts no
caller-supplied books. It reads the newest validated sample from the local recorder,
reuses the historical matcher with a continuing order state, and appends the committed
order transitions, reservations, fills and book fingerprint. Missed observations cancel
quotes before matching. An explicit closure cancels all quotes and uses subsequent
observed bids to reduce the remaining inventory.

**Consequences.** The operator controls each check. Skipping one may cancel a quote
which would have filled in continuous operation. Only observed levels can support a
fill. Queue position is unknown. Close requests still need subsequent observed depth.
There is no live account or automatic restart.

**Reversal.** Disable starts and fresh bids, retain reductions and the read-only risk
projection until all balances are settled. Original replay calls lack a continuing
state and retain their prior output.

## Admission clock

A capture can expire while waiting for admission or pricing shared losses.
Under the admission lock, require a nonnegative age strictly below two
capture intervals after valuation and again before accepting the proposed
step. A new account is refused if that check fails. An existing account
keeps its reduction-only step, cancelling resting bids without authorizing
fresh exposure. Manual close retains its own evidence checks.
