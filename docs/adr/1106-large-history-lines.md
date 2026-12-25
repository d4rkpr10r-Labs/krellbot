# 1106 · Exact zoom on dense research lines, and a 100,000-bar navigation check

## Context and options

[ADR 1101](1101-research-hot-paths.md) bounds the dense close and equity
lines: past four samples per plot unit, each of the 576 plot columns keeps
its first, lowest, highest and last sample, in time order. P-04 asks for
exact decimation on zoom and a p95 under 250 ms for selecting bars in a
100,000-bar result. Two choices were open. A zoom could thin the line
already drawn, or start again from the source closes. Repeated selection
could be timed inside the NS20 cold/warm pair, or apart from it.

## Decision

A zoom always starts from the original closes in the chosen window. It
applies the same column rule to that window and scales the plot to the
window's closes and any fill drawn in it. Once the window has at most 2,304
bars, every close is drawn. Every marker in the window stays drawn at its
own bar. The equity line has no zoom. It draws the receipt's equity curve,
which the engine already reduces to at most 64 evenly spaced points, so
the column rule only applies to a longer series.

Repeated selection is a separate workload, `ns20-warm-100k-navigation-v1`.
`python -m bench.navigation` refuses to start unless Git sees nothing in
the checkout that differs from its commit, which the report names. It then
runs one NS20 smoke pair with `KRELLBOT_HISTORY_PROBES` set. After the
warm row is recorded, the browser selects 30 fixed bars in turn on the same
warm result and writes one raw row per selection to its own file. The
check refuses rows that are missing, extra, out of order or wrong in index,
time, close, mounted rows or type. It also refuses a pair whose four
simulation digests differ from the recorded control. It recomputes the
nearest-rank p95 from the 30 rows, writes the report once with its evidence
line ([ADR 1118](1118-benchmark-output.md)) and exits with an error at
250 ms or more. A saved report is checked again by rebuilding it from its
own rows and pair.

## Consequences and reversal

Within a dense column the line can omit motion between the extremes; a
narrow zoom shows every close. The pair's timings, schema, digests and
thresholds are unchanged. CI and the fixed-host collection never set the
variable, so they never run the selections. A navigation result measures
this software on the named computer. It is not market performance and does
not replace the matched 30-pair comparison on the fixed runner. A
consistent edit to one timing is caught only by comparing the file with
the artifact digest the run printed.

To reverse, delete `bench/navigation.py`, and delete both the spec's probe
block and its `formatPrice` import. Only then does the spec match the v2
driver byte for byte. The fixed-host driver accepts either spec.
