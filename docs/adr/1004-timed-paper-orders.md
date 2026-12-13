# 1004 · Closed-price limits and time exits

**Context** A 1.1 schedule can express a price and deadline. Making every
existing inspection-only plan runnable would choose a fill assumption on
the author's behalf.

**Options** Infer a fill from a low, require a depth recording, or require
the modeled buy price to clear a declared limit at a closed observation.

**Decision** Require an explicit `close_confirmed_v1` model to run limit
entries in a paper schedule. The observed closed price after buying costs
other than fees and the paper venue's actual modeled price after slippage
must both be at or below the limit. The venue checks before debiting. A
resting instruction fixes the quote budget and price ceiling. Units are
sized at execution. No cash is reserved in advance. One pending instruction
holds additional scheduled exposure. Keep its original timestamp across
restarts. Expire a dated instruction after its final eligible bar. A stop,
exit, paused or frozen tick cancels the remaining instruction. No missed
bar is re-created. Retain the freeze and local hold generations at bid
creation. A changed or absent generation cancels the instruction even
after release. The outbox still checks for a racing freeze before purchase.

**Consequences** Bar data has unknown executable size. Immediate-or-cancel
and fill-or-kill have the same all-or-none behavior. The holding clock
starts at the first actual fill. A later buy or partial sale cannot extend
the deadline. The original signal and order state travel in the journal.
The committed paper fill supplies the holding time. The same protective
checks and outbox apply.

**Reversal** Disable new arms using this optional model. Keep timed exits
and ordinary protection for outstanding positions. Retain journal receipts.
