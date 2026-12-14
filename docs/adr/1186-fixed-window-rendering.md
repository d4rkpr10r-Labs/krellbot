# 1186. Reuse fixed windows during batch setup

## Context

The test for adding and submitting fixed windows timed out at 5,902 ms
under load. A separate three-window fixture on ebcf8c9b formatted dates
22 times for six endpoints. After a one-window batch finished, editing
the dataset path and timeframe caused 18 reads of its recorded metrics.

## Decision

Keep the setup and its event handlers current on every edit. Memoizing
the whole panel would still rerender every window when a date changes.
Instead, reuse each draft row by its member, index, removal callback
and local calendar year. Two windows with the same dates can use different
datasets. Removing one updates the later numbers and button targets.

Reuse the completed table while the result, member labels and local year
stay unchanged. Use the load object so a fresh read of the same job still
updates the table. Keep late label responses visible. Neither the request
nor any validation or polling logic depends on a cached display.

## Verification and reversal

Tests pin six formatting calls and zero receipt reads for those edits.
They check same-date removal, the submitted fee, replacement results,
late labels and local year rollover with unchanged UTC timestamps. These
counts identify repeated work but cannot establish the timeout's cause.

Restore inline draft rows and direct table rendering to reverse the change.
