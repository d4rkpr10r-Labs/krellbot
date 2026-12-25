# ADR 0812 · Inspect research bars from the price chart without losing source evidence

## Context and alternatives

The price chart draws a whole result with bounded drawing (ADR 1101): past
640 markers, one path holds every marker of a side, source and symbol
within four plot units. A button per marker would undo that, and a
pointer cannot tell markers in one column apart. The trace list mounts
only a slice of rows, so a chart marker's row may not exist in the page.
A trace row without a time is labelled by its position, which can equal
another row's time. Receipt rows and fills have no position of their own,
so joining them by array index would invent a match. Fills read for bar
detail settle after the chart is drawn.

## Decision

Use inclusive, zero-based trace positions. Start bar and End bar are
native sliders; the result details repeat the range as Price chart bars.
A new trace shows every bar again. The stored result stays unchanged.

Markers are not tab stops. A click opens the trace row of the nearest
marker in its path. One Marker slider lists every marker in view in bar
order, signals before receipts before fills; Enter or its Open bar button
opens that row. The list scrolls a row it has not mounted into view and
selects it; focus stays in the chart. The slider keeps its marker by
identity, so a late fill read or a zoom never swaps it for a neighbour.

Fills are drawn only when asked for: opening a marker, or Show fill
markers once a row is selected. A fill read made for bar detail alone
never changes the chart. Each simulated fill leg is a square at its
recorded price, apart from the signal close. A stop fill is outlined, so
a buy and its stop sale on one bar stay distinct. Fills, like receipt
rows, join the last row with that numeric time, as the fills side-car
keys them. A row without a time joins nothing and is selected by its
position, never as the dated row with the same number.

## Consequences and reversal

Users can reach every marker, however many share a pixel, by keyboard or
pointer, and open rows the list has not mounted. The drawn node count
depends on the chart width, not the history length. Fill squares wait
for an explicit request. Removing the controls and the fill overlay
leaves the stored result, receipt, fills route and engine unchanged.
