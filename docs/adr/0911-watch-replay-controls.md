# 0911 · Review, download and replay a watched range from the workstation

## Context

ADR 0910 gives each watched contract a checked range route: a review, then a download of the exact sequences and recording digest. The workstation had no control for it, and no control for the capture route either. Saving a contract and observing public markets are separate actions. A saved pack also has an exact market, dated forecast and limits, so moving recorded quotes into its replay without review would hide what was known at the time. A range can hold up to 10,000 observations and 256 MiB less 64 KiB, and the browser's own SHA-256 needs the whole file in one buffer.

## Decision

Give each watched venue one explicit capture button, a single pass with a budget of five attempts. Nothing else captures: saving, opening the watchlist, checking coverage and reviewing read only the local archive.

Under **Watched recording**, in a watchlist row and in a paper run's **Replay this pack**, call the ADR 0910 route as it stands. Check every review against the request: the watch, an explicit range kept exactly, the latest range ending at the latest sequence, the preview's own checks, the boundary codes, the terms and Polymarket condition digests, and a size within the replay import limit. Show the size and that limit before any download. Changing a sequence number clears the review, one request runs at a time, and an answer that arrives after its watch is gone is dropped.

Download and replay send the reviewed sequences and digest, then hash the received bytes one MiB at a time and compare size and SHA-256 with the review before saving or replaying. Any refusal or mismatch clears the review. Replay passes the file, with the reviewed digest, to the existing streaming import, which checks the digest again and reports the same digests as importing the downloaded file.

Show every refusal code of both routes, the session checks and an unreachable workstation in fixed plain words with the next step. Keep the route's own message for `recording_changed`. Show an unknown code, or an answer the page cannot check, as unknown.

## Limits and reversal

The browser holds the file while it hashes and while a replay runs. A capture attempt can make several public requests, and gaps, changed terms, withheld forecasts and refused observations can each prevent a review. The forecast must already apply at the first observation. The controls call existing routes only, so they can be removed without migrating storage.
