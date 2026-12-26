# 1129 · Inspect the selected spot bar and its simulated fills

## Context

Research's selected bar shows its close, stop and fills rounded, with every
digit only in a hover title. A keyboard or touch user cannot read a title,
and the bar's open and UTC start appear nowhere on the screen. A result can
hold 100,000 bars, and the selected bar can change on every key press.

## Decision

Add a closed **Inspect bar and fills** disclosure (KRELL-SIGNAL-20261010)
to the selected bar's detail. It shows the bar's UTC start, open and close,
the stop the decision names, if any, and each simulated fill's side,
quantity, price and fee, all with the digits the result recorded. Units
come from a pair with a separator, from the app's pinned Kraken BTC/USD
symbol, or from a bare symbol only one reading fits: exactly one of the
USD-family quotes `read_market` uses (`_USD_QUOTES`), and none of Kraken's
legacy codes. Otherwise, as for ETHTUSD, ETHFDUSD, SHIBUSD or XETHZUSD, the
unit reads unknown. A fill is listed on the bar the run recorded it on, and
the panel says the record does not link a fill to a rule. A row without a
time, or whose time another row repeats, lists no fills, as the chart's
`placeFills` draws none.

The panel renders nothing until it is first opened. `DisclosureSection`
gains an opt-in `mountOnFirstOpen` for read-only detail: the body stays
empty until the first open, then stays mounted. Every other disclosure
still mounts its children at once, as the disclosure guide requires for
form values. A new row or a new result starts the panel closed. The rest
of the detail is not remounted, and focus stays where it was.

## Consequences and reversal

Opening the panel costs one bar's formatting and one scan of the trace for
a repeated time, and makes no request. Load isolation, the fills read, the
chart, the simulation and exports are unchanged. To reverse, remove the
panel, its styles and the opt-in. No saved result needs a migration.
