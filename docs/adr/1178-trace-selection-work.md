# 1178. Limit work during trace selection

## Context and options

The integrated build at 331dbe9d missed the 250 ms target with a 539 ms
p95 across 30 warm selections. All 30 timestamps and prices were correct.
Two points exceeded 500 ms. Those timings include browser automation and
host scheduling, so the report alone cannot identify a cause.

Each click created new React elements for the whole visible window. Even
an unrelated shell render could rebuild the research view. Caching details
for the entire history would retain unnecessary data and complicate
invalidation when a user reloads a job.

## Decision

Reuse the research element while its client, opened job, navigation handler
and revision stay the same. Local state and context updates remain live.
Keep inactive row elements only for the current virtual window and rebuild
them when its labels, position, geometry or handlers change. Compute the
active element for every matching label. Preserve row keys, keyboard targets,
chart navigation and the existing behavior for repeated timestamps.
Read each displayed close, price and fee once per detail render and derive
the rounded text and exact title from those same values.

## Evidence and consequences

A selection in a 37-button window now creates one row element, down from
37. An unchanged shell update rendered the research view once before and
zero times after. Replacing the client still updates it. In a private
Chromium probe on a copy of 331dbe9d with 100,000 synthetic rows and fills,
each of five distant selections read the close once instead of three times
and price and fee once each instead of four times. Direct click to DOM
commit ranged from 2.8–8.4 ms before and 4–16 ms after. These small samples
show less repeated work without establishing a latency gain. The unchanged
warm navigation benchmark remains the timing test.

## Reversal

Restore inline portal and row creation and the previous display formatters.
Stored results, export bytes and benchmark inputs require no migration.
