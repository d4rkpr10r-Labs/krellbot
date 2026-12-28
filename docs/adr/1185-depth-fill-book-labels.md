# 1185. Reuse depth simulation labels while editing an order

## Context and options

The partial fill test on the combined build ab2b099e timed out after
5,203 ms. A separate regression on 9023f1cc measured 35 timestamp
formatting calls for five snapshots and six form edits. A Research
opening fill formatted the same bar twice when delay comparison opened.

Reusing labels by sequence number alone could preserve old timestamps
or gap flags after a recording refresh. Reusing them across calendar
years could hide the year of an older observation.

## Decision

Keep the current set of option elements for the supplied list, Research
reference and local calendar year. A replacement list or reference
rebuilds the display. The first render in a new year refreshes the dates.
For a Research fill, format the pinned opening time alone. The queue,
delay, order fields and stale result clearing remain independent of the
label calculation. Each simulation still validates the returned evidence.

## Evidence and reversal

The same edits now take five formatting calls for snapshots and one for
the pinned bar. Tests also change gap flags and dates under the same
sequence numbers and cross a local year boundary. These counts measure
redundant work and cannot establish what caused the timeout.

Restore the inline timestamp calls and option mapping to reverse the
change. No wire data, fill model, paper balance or receipt changes.
