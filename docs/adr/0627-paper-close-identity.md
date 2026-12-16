# 0627 · Bind a paper close to the run first checked by the command

## Context

A stop and restart can transfer a held position to a new run of the same
strategy. If the transfer landed during a close, the old command could cancel
the new run's stop and sell its position. The venue, pair, strategy, version
and even start second can all be the same.

## Options and decision

Keep the initial candle fetch outside the settings lock.
Keep the typed pair check and existing lock order. Retain the paper run
identity read at the start of the command. Match the run number, start
time, market, mode, strategy, version and source digest when the venue lock
is held, again after reading candles, and under the command lock before
writing the close marker. Refuse a replacement and request fresh confirmation.
Changing only the pause or freeze leaves the same run eligible to close.

## Consequences and reversal

A paper snapshot can execute a resting stop. After loading the pack,
revalidate the confirmed arm inside the snapshot under the arm writer
lock and keep that lock through stop processing. Keep the standard snapshot call as the only venue read here. Scope the
arm check to that call and restore it even on refusal. The venue tick lock
comes first. Release the writer before settling losses, then recheck
the arm under the writer again before marking a close. A busy writer
refuses the close without touching the wallet. It does not
bind an earlier browser view to a command that has yet to arrive. The
managed exit transfer, loss check, live authorization and request format
stay unchanged. No data migration is needed. Remove the checks only after
another command-level identity check covers these same races.
