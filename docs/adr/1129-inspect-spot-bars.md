# 1129. Inspect the selected spot bar and simulated fills

## Context

Research shows rounded fills. An operator using touch or a keyboard cannot
reliably read a hover title. Checking an opening price requires searching
the trace export. This limits everyday diagnosis and C-11 comparisons.

## Options

Adding columns to every trace row would burden the virtual list. A second
receipt viewer would duplicate result loading and its failure states. The
selected bar already has both its original candle and a run-scoped read
of simulated fills. Rendering the closed panel formats these values on
every selection and again when fills arrive.

## Decision

Use the KRELL-SIGNAL-20261010 disclosure inside selected bar detail. Show
UTC time, recorded open and close, and each fill in order with its original
decimal strings. Read units from the saved market. Limit compact symbol
splits to known USD, USDC and USDT suffixes and retain unknowns elsewhere.
Never substitute the stop or close for the open. Collapse on a different
selection and preserve the surrounding detail and keyboard focus.
Keep the toggle and labelled region present from selection. Mount the
exact values when first opened, then retain them across toggles on that
bar. Other disclosures continue mounting form fields immediately.

## Consequences and reversal

A single bar has a second, optional view. The first expansion now incurs
the initial formatting cost. Remove `mountOnFirstOpen` to restore
eager rendering. No answer is highlighted. Existing load isolation, marker
placement, simulation and exported evidence stay unchanged. Remove the
disclosure and its styling to reverse this presentation without migrating
saved results.
