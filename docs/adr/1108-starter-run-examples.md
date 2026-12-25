# 1108 · Ship each starter's example run as saved engine answers

## Context and options

C-08 asks for a pinned example run for every starter, with one editable
trade-off, in the first-run wizard and Workspace's starter chooser. The
wizard shows its cards before a session connects and overrides the
market to BTC/USD, and the chooser serves each starter's pack from the
local catalogue. Options: run a backtest on demand, which needs a
session and adds a request to an example meant to make none; simulate in
the browser, a second engine that could drift; or ship the engine's own
answers for a few choices, as the ETH stop example does (ADR 1107).

## Decision

Ship the answers, in the same pattern as ADR 1107.
`tests/test_starter_run_examples_match_the_engine.py` runs every starter
`list_examples()` returns through `Backtester` and `round_trips` on 84
synthetic hourly Kraken SUI/USD candles built in code, with 1,000 USD,
the Kraken paper fee and paper slippage. The trade-off is buy size: 5%,
10% and the pack's own share. The tape gives every starter one gain sold
by its exit rule and one loss sold by a stop, on the same bars at every
size, so a bigger share gains more and loses more. The test keeps only
what the screen shows: per starter the two trades, per size the
quantities, results after fees and final cash, and the pack's
`pack_sha256`. It fails when the shipped file differs, so a starter
added without an example or a changed pack fails there, and
`python -m tests.test_starter_run_examples_match_the_engine` rewrites
it. The numbers keep the starter's own market whatever the wizard
picks, and the panel says so.

The example loads only when opened and keeps which starter is open and
the size in memory. It has no client, request or storage. The screen
checks the file before showing it, down to each stop sale being exactly
its stop or a lower open, less slippage, and each final cash being the
starting cash plus the two results. In the chooser it digests the
served pack as `pack_sha256` does and shows numbers only when the
digests match; the test checks that every shipped pack spells its
numbers so a browser can match it. Otherwise, or for a starter with no
saved run, it says the example is unavailable and shows no numbers.

## Consequences and reversal

The wizard's examples work before a session connects, with no key, data
or network, and touch no strategy or paper account. Only the saved
sizes can be chosen, not any share the user enters. An engine or
starter change that alters a shown value fails the test until the file
is regenerated and its sentences reviewed. Removing the links, the
components, the file and the test reverses the change with no
migration.
