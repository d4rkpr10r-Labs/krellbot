# ADR 0401 · Continue searches on native market cursors

## Context and alternatives

Kalshi and Polymarket expose different pagination and market data.
Filtering the loaded page alone hides later contracts. Exhausting the
catalog on every keystroke would send unpredictable traffic and make
rate limits more likely. A permanent local index would need its own
freshness and deletion policy.

## Decision

Keep immediate page filtering and add an explicit submit action. Use the
existing authenticated list route and public adapters. The local server
matches printed list text, contract and condition identifiers and available
groups. It evaluates the requested close window once per request, using
the recording timestamp in fixture mode. A close exactly at the request
time has already passed. A close at the far boundary is included.

Each request checks up to eight provider pages. Ask only for the remaining
result capacity on each read so a continuation never skips unexamined
rows. Deduplicate by provider market ID within a request. Reject malformed
and cyclic cursors. Record coverage, the oldest observation and whether
the provider reached the end. A cached busy page stops the scan. A rate
limit without cached results remains an explicit error.

## Consequences and reversal

An empty search can carry a continuation. Provider lists may change
between requests. The UI shows how far it looked and offers another
page. The server never forwards search terms or issues per-row detail
requests. Reverting the optional query parameters and submit action
restores single-page reads without changing stored accounts, packs or
recordings.

### Cross-request continuation

A scan also returns a bounded trail of 96 recently visited cursor fingerprints. Pass it back only to the workstation on continuation. The browser tracks the complete list of page cursors separately. If a provider returns an earlier cursor across two requests, retain the current results, stop pagination and display incomplete coverage. A busy cached list without a next cursor also remains incomplete. Refresh or restart the search to obtain a new provider response.
