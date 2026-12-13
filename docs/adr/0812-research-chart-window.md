# ADR 0812 · Select research bars without losing source evidence

## Context and alternatives

A zoomed slice could renumber input rows, and a large result can contain
more markers than screen pixels. Creating a button for every trade would
undo the bounded drawing work. Drawing executions at the close would
confuse a signal with a fill.

## Decision

Use inclusive, zero-based trace indices throughout. Keep the full result
immutable and reset the range on a new trace. Preserve source-specific
shapes inside each dense path. A keyboard marker slider reaches individual
events even when several share a pixel. Use only the run's fill records
loaded after selection for square markers at execution prices. A trace
row can load fills for its own detail without moving the active marker
or changing the plot when the read finishes. Enabling fill markers or
opening a chart marker requests that overlay explicitly. Keep the
untimed receipt curve separate from the price window.

## Consequences and reversal

Users can inspect a bar outside the currently mounted trace list. A dense
pointer selection opens the nearest marker within its group. The selector
can then disambiguate overlaps. Removing the controls and optional fill
input leaves the stored result, receipt and engine unchanged.
