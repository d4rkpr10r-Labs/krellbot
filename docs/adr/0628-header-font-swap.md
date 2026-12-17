# 0628 · Keep header controls reachable during font loading

## Context

In a 1440px Chromium window, the desktop header needed 1464px with the
Linux DejaVu Sans fallback and 1351px with Manrope. Search started on a
second row. A user pointing at its centre could miss the button when the
font finished loading between pointer movement and the press.

## Options and decision

Waiting for fonts would delay the first interaction. Hiding status or
shortcut labels would remove useful information. Instead, from the existing
1260px desktop breakpoint, reserve 456px for the navigation strip during
row layout. Allow 438px for the current labels and gaps, then share the
remaining width across both sides of seven buttons. Keep at least 2px
padding per side, capped at the existing 9px or 12px.

## Consequences and reversal

The guarded browser check holds the font and status reads, points at Search,
then releases both and presses without moving. It checks all six widths
from 1260px to 1600px for clipped tabs and displaced targets. Keep the
spacing calculation in sync with label or tab-count changes. Warnings,
grants, phone layouts and reduced motion keep their existing behavior.
The desktop rules can be removed if another layout preserves those checks.
