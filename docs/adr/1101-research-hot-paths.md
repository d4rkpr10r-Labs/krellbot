# 1101 · Reuse published research results

## Context

A single visible backtest performs two cost reruns. On a 5,000-bar profile
the UI path built 15,000 explanation rows. The job endpoint deep-copied
the entire trace before encoding it, and selecting a row rebuilt the SVGs.
Changing the simulation, dropping bars or relaxing the browser deadlines
would undermine the acceptance measurements.

## Decision

Keep the same three backtests and all input, receipt, ledger, protection
and refusal checks. Skip only explanation construction for the two private
return queries. Full cost reruns used for sweeps still build the normal
output. Serialize the published result directly to immutable response
bytes. Take a reference under the queue lock and render outside it. Never
return this reference to callers. The route reads any fill-model rows the
browser negotiates only after it knows a result exists. Those rows join a
new top-level object at render time, and the published result is never
changed. Preserve defensive copies for mutable Python results. Memoize the
full charts by the stored receipt and trace references. When the number of
markers exceeds the width of the chart in SVG units, batch markers with
the same side, source and symbol within four-unit columns as closed
subpaths. Retain every timestamp and projected point. Overlapping strokes
in a column share a paint layer. This avoids tens of thousands of DOM
nodes without sampling away any marker.

## Consequences and reversal

A completed result is immutable after publication. Any writer needing to
update a result must replace it. A new result rebuilds the charts. Row
selection and asynchronously loaded fills leave the chart inputs intact.
No migration is required. Reverting these changes independently
restores the former allocations without changing the evidence format.

## Second profile and scope of reuse

A second profile found that gross and stressed runs still parsed the same
CSV and evaluated the same signals. A request now holds one parsed CSV and
its nominal rule signals in memory through those two reruns. Each rerun
still reads the file, compares bytes, checks the window, verifies the
receipt digest and builds its own ledger. It applies the pack's entry
protections to its own closed trades, whose results depend on that run's
costs. Reuse requires an identical serialized pack and identical frozen
candle objects in order. The engine consumes the prepared signals once. A
changed file, pack or window takes the independent path. Fetch-based runs
and stand-in engines keep their normal paths. No memo crosses requests.

One profile of the earlier renderer, not among the recorded measurements,
showed Chromium's main thread waiting 429 ms for chart raster work during
one selection. Dense close and equity lines now retain each column's first,
lowest, highest and last source samples in time order. The full trace
and every marker coordinate remain intact. Use crisp edges for dense
markers and a separate paint layer, omitting redundant outlines on solid
symbols. Keep hollow symbols outlined. Selection reuses the exact raw
JSON for the current result. The same browser waits and independent
clock boundaries cover the entire interaction.
