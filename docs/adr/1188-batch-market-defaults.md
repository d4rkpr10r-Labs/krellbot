# 1188. Commit batch defaults with the selected market

## Context

The integrated fixed-window test timed out at 5,635 ms under load.
Separate React Profiler tests found a stale intermediate display in
the batch form. Selecting Coinbase ETH-USD committed the new market
alongside Kraken SUIUSD in the batch fields. A passive effect then
committed the correct venue and pair. Resolving a replacement market
list also committed the old manual values before the defaults.

## Options and decision

Remounting the panel on a market change would discard draft windows
and interrupt result tracking. A layout effect would still require a
second commit.

Track the last supplied venue and pair separately from editable fields.
When those source values change, update the defaults in the same render
cycle before the controls commit. An unsupported venue leaves the
venue blank and keeps the supplied pair. While there is no market,
retain both fields and clear the remembered source. A subsequent market
then supplies fresh defaults. Existing windows keep their own values.

## Verification and reversal

The tests inspect committed DOM values, including manual edits, a
replacement list and an unsupported venue. Each new market now commits
once with the expected batch fields. This does not establish the cause
of the timeout. Submit validation, polling and test budgets stay intact.

Restore the passive effect keyed by venue and pair to reverse the change.
