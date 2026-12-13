# 0916 · Keep continuous capture under the operator’s control

## Context

A local book age report helps the operator choose a transport. Collecting the observations previously required a separate command that could also advance paper runs.

## Decision

Put watch capture beside its measurements in Markets. Opening the panel only reads local measurements. Require an explicit start, defaulting to REST and saved prediction contracts. Include watched spot pairs only by opt-in. Keep transport and inclusion fixed until stop. Use the workstation session boundary from [ADR 0915](0915-browser-observation.md).

Request the next pass only after the previous response has arrived and a delay has elapsed. Stop on a refusal, unreadable response, explicit stop, closed panel, navigation away from Markets or hidden tab. Discard late results, including late start confirmations. Request revocation using the tab’s in-memory ticket. Report that this tab has stopped requesting passes even if the server is unavailable.

## Consequences

The server retains authority over budgets and ownership. An outstanding pass may finish and an abandoned ticket can block another tab for up to 30 idle seconds. Operators who need a worker independent of the browser can run the existing command after considering its separate paper permissions.

Removing the panel restores command-only operation without changing recordings, event decisions, account balances, provider permissions or the existing command-line worker.
