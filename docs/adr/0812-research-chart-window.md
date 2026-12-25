# ADR 0812 · Inspect research bars from the price chart without losing source evidence

## Context and alternatives

The price chart draws a whole result with bounded drawing (ADR 1101): past
640 markers, one path holds every marker of a side, source and symbol
within four plot units. A button per marker would undo that, and a
pointer cannot tell markers in one column apart. The trace list mounts
only a slice of rows, so a chart marker's row may not exist in the page.
Research datasets may repeat a time, and a trace row without a time is
labelled by its position, which can equal another row's time, so a label
alone does not name one row. Receipt rows and fills have no position of their
own, so joining them by array index would invent a match. The fills
side-car keeps one list of legs per time, so it cannot say which of two
rows with that time a leg belongs to. Fills read for bar detail settle
after the chart is drawn.

## Decision

Use inclusive, zero-based trace positions. Start bar and End bar are
native sliders; while the chart can draw, the result details repeat the
range as Price chart bars. A new trace shows every bar again. Reset zoom
stays focusable when there is nothing to reset. The stored result stays
unchanged.

Markers are not tab stops. A click opens the trace row of the nearest
marker in its path. One Marker slider lists every marker in view in bar
order, signals before receipts before fills; Enter or its Open bar button
opens that row. A chart open selects the marker's exact row, even when
rows repeat a time, and says politely which bar it opened, again on each
open, until the list selects another row. The list scrolls a row it has
not mounted into view and selects it; focus stays in the chart. A press in the list keeps the stored rule that a repeated time
opens its first row, and only that row shows as pressed. The slider keeps
its marker by identity, so a late fill read never swaps it. While a zoom
hides that marker, the marker nearest its bar stands in until it shows
again.

Fills are drawn only when asked for: opening a marker, or Show fill
markers once a row is selected. A fill read made for bar detail alone
never changes the chart. Each simulated fill leg is a square centred on
its recorded price, apart from the signal close, with a point on top for
a buy and underneath for a sell. A stop fill is outlined, so a buy and its
stop sale on one bar stay distinct. The axis is labelled to the precision
of every price drawn. A leg is drawn only on the one row with its numeric
time. Legs under a time that rows repeat, legs whose time no row carries
as a number, and legs without a readable price or side are not drawn; the
overlay status says how many of the run's fills can be drawn, whatever
the zoom, counts each kind that cannot, and says a run has no simulated
fills only when the fills read is empty. A row without a time joins nothing and is selected by its
position, never as the dated row with the same number.

## Consequences and reversal

Users can reach every marker, however many share a pixel, by keyboard or
pointer, and open rows the list has not mounted. The drawn node count
depends on the chart width, not the history length. Fill squares wait
for an explicit request, and fills under a repeated time are counted but
not drawn. Removing the controls and the fill overlay leaves the stored
result, receipt, fills route and engine unchanged.
