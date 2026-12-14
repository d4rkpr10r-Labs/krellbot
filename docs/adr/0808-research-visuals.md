# 0808. Plot verified marks and export completed trades

## Status

Proposed for V-08.

## Context

The receipt's percent-return sample cannot establish an equity value at
an individual bar. Research already loads reconciled round trips
separately and has a shared zero-based price window.

## Decision

Fetch ADR 0814 marks only on demand and check every timestamp against
the current trace. Plot the strategy and buy-and-hold amounts together
on one scale. Plot loss from the prior full-history high on its own
scale. The visible slice and cursor always use original offsets.
Show full-run UTC months, including partial and missing states.
Keep the compact receipt curve independent.

Export selected columns from completed backtest trades. Permit integer
counts and timestamps, decimal text, fixed exit codes and nullable stop
prices. Never include arbitrary keys, private notes or open trades.

## Consequences

Drawing a long history uses linear work on demand and bounds the SVG
points by the chart width. Plot positions use floating point. The
inspector and CSV retain exact source digits. Older jobs can still show
their compact receipt curve when timed evidence is unavailable.
