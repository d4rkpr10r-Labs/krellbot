# 1107 · Ship the ETH stop example as saved engine answers

## Context and options

A new user has no paper history, and Run → Rerun the other rule needs an
armed run and a session. C-06 asks for an offline ETH example with an
editable stop, isolated from real paper. Options: call the stop-variant
route on demand, which needs a session and an armed run; let the user
enter any ATR multiple and recompute it with the local engine over the
bundled candles, which still needs a session, so it fails before one
connects and adds an API call to an example meant to make none; simulate
in the browser, a second engine that could drift; or ship the engine's
own answers for a few distances.

## Decision

Ship the answers. `tests/test_eth_stop_example_matches_the_engine.py`
runs `stop_variant` for both versioned rules over the 24 synthetic J10
ETH-USD candles and pack at 1, 2, 4 and 7 × ATR, with 1,000 USD and the
Coinbase paper fee. It keeps only what the screen shows: the shared
costs, fill and stop model texts, the four candle values named, and per
rule the stop at bar 10's open, the bar's close and the first stop sale.
The test fails when the shipped file differs, and
`python -m tests.test_eth_stop_example_matches_the_engine` rewrites it.
Bars count from 0, as Why different? counts them. The screen shows no
hash domains: the example makes no reproducibility claim, and CI pins
the file to today's engine.

Workspace loads the example only when it is opened. It keeps the open
state and distance in memory and has no client, request or storage. The
screen checks the file before showing it, down to each sale being
exactly that open less slippage. If the file cannot load, or a stored
answer does not fit the example's two explained outcomes, it says so and
shows no numbers.

## Consequences and reversal

The example works before a session connects, with no key, data or
network, and touches no paper account. Only the four saved distances can
be chosen, not any stop the user enters, so C-06 stays Open until the
owner says whether these saved choices are enough. An engine change that
alters a shown value fails the test until the file is regenerated and
its sentences reviewed. Removing the Workspace link, the component, its
file and the test reverses the change with no migration.
