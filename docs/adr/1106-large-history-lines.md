# 1106 · Bound line density while keeping exact zoom

## Context

The trace already mounts a moving window of rows. Painting one point for
each of 100,000 closes and each equity sample still uses two large paths.
Uniform sampling can lose a short spike or trough.

## Decision

Use each plot's horizontal SVG units as columns. Retain the exact first,
minimum, maximum and last source offsets in chronological order per column,
deduplicating repeated offsets. Show a note when reducing a series. Draw
every point when at most four samples per unit remain on average. Always
derive a new price range from the original series. Keep markers, selection,
detail and export on the complete source data.

## Consequences

The line preserves extrema and endpoints. It can omit intermediate motion
within a column. A narrow zoom restores every original close with no
interpolation. Rendering is linear in the selected range and the polyline
has at most four points per plot unit. This does not reduce ingestion or
payload size. Removing the display filter restores the original path.

A separate opt-in diagnostic measures 30 different bar selections on one
warm, completed 100,000-row result. It starts after the NS20 pair and leaves
the cold/warm timing and all original guards intact. This isolates repeated
navigation from job submission and from scrolling to the desired row.
