# 0627 · Bind a paper close to the run first checked by the command

## Context

A stop and restart can transfer a held position to a new run of the same
strategy. If the transfer landed during a close, the old command could cancel
the new run's stop and sell its position. The venue, pair, strategy, version
and even start second can all be the same.

## Options and decision

Holding the settings lock across a candle read would stall other commands.
Keep the typed pair check and existing lock order. Retain the paper run
identity read at the start of the command. Match the run number, start
time, market, mode, strategy, version and source digest when the venue lock
is held, again after reading candles, and under the command lock before
writing the close marker. Refuse a replacement and request fresh confirmation.
Changing only the pause or freeze leaves the same run eligible to close.

## Consequences and reversal

This adds a local configuration read before a paper snapshot. It does not
bind an earlier browser view to a command that has yet to arrive. The
managed exit transfer, loss check, live authorization and request format
stay unchanged. No data migration is needed. Remove the checks only after
another command-level identity check covers these same races.
