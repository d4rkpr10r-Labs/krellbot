# 1155. Check visible trace rows before changing the selection

## Context

On the 100,000-bar diagnostic build 3041ed58, a Chromium trace pointed
to a synchronous scroll offset read after React updated bar detail.
The slowest observed style and layout work took about 221 ms and 66 ms
respectively. These timings describe one shared machine. They are not a
measurement of the improvement or a fixed-runner result.

## Decision

Check the exact scroll offset when a different row is clicked. Keep one
visibility hint for a fully visible row. Use it only on the next selection
with the same index, row height and viewport height. Scrolling clears the
hint. A clipped or offscreen row, a chart selection and a geometry change
retain the existing layout checks. The memoized handler stays stable
when only the selection changes.

The rendered window can trail the real scroll position by several rows.
Using that window alone would misclassify rows near either edge. Deferring
all scrolling until after paint could briefly hide chart selections.

## Consequences and reversal

The three-click regression counts six post-selection offset reads before
this change and requires zero afterward. The browser still does layout
for the new details. The full timing comparison and all correctness
checks remain necessary. To reverse this choice, send row clicks directly
to the selection handler and remove the visibility hint.
