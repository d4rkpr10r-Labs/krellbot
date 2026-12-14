# 1151. Keep focus targets registered during bar selection

## Observation

A warm 100,000-bar diagnostic on the integrated build b25123cc returned
the right timestamp and close for all 30 selections. Its 1,661 ms p95
missed the 250 ms limit. Every sample mounted 37 buttons. A separate
four-row test showed 12 removals from the focus registry while selecting
two bars and receiving their fills. No row left the viewport.

## Decision

Reuse a mounted row while its identity, active state, size and callbacks
are unchanged. Keep the ref attached across selection changes. Rebind
keyboard navigation when the viewport height, row height or total changes.
Carry the existing #1024 overscan and resize handling onto the history
branch. A new regression selected the first bar, focused the last and
resized the list. The effect for the old selection displaced keyboard
focus. Defer to the focused row on geometry changes while keeping new
chart and keyboard selections visible.

## Verification

The four-row regression requires zero removals, unchanged keyboard
focus behavior and the correct selected state after the fill response.
This checks a source of redundant work. It cannot establish how much
time the browser, the host scheduler or the automation consumed. The
complete 30-selection comparison still uses the existing threshold and
records every sample.

## First paint and overscan

On the combined checkout, a width change arrived before the passive
effect installed the resize observer. The first-commit probe reproduced
the gap on both trace branches. Measure the viewport and subscribe to
resizes in the layout effect so the first paint uses the correct row
height. Keep the original tests, deadlines and scroll assertions.
On the earlier overscan implementation a ten-row scroll unregistered
the focused sixteenth button even though it stayed mounted. The
trace branches now share the stable row and registration callbacks.
The earlier branch has no chart-driven recentering effect.
