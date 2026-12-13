# 0615 · One paper admission decision per installment

## Context

Recurring plans and signed paper arms can start a buy while an operator pauses or stops the run. A protective stop and its remaining units must still be manageable. Public Hyperliquid candles use the native spot info service, so a transport for Kraken cannot price their manual exit.

## Options and decision

Apply the existing per-run hold generation at original dispatch for every arm. An intervening pause or stop returns a skipped installment with the reason paused. The committed budget, prior stop and quantity do not change. Signed requests arm the same validated plan, then go through the ordinary tick. Preserve the global entry freeze, protection locks, accounting and attributed exits.

Both registry v2 public venues use the scheduler's public candle reader for the operator's paper close. A missing native price refuses the close before cancellation. No new authority, provider credential or execution mode is introduced.

## Consequences and reversal

Skipped installments remain visible. The next eligible bar can continue the schedule without backfilling a missed order. The two new public venues still require a single-entry plan, with the full net managed lot sold only on explicit typed close or a managed exit. Reverting public market admission preserves recorded receipts and the entry checks.
