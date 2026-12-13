# 0912 · Respect frozen forecast families in watch recordings

## Context

A watch on a different strike can carry the same answer as a withheld contract. A previously reviewed recording can also acquire a new restriction before it is downloaded. Comparing only the watched market ID misses both related contracts and policy changes.

## Decision

Use the forecast family guard from BTC studies for both review and download. Check the watched ID, then the event on the validated recording. Preserve the revision check on every subsequent observation. Recheck both the watch and current holdout after staging and before releasing any bytes. Original and current links apply transitively, including links through different venues.

## Limits and reversal

A prior digest cannot authorize a blocked download. Reveal stays a separate, irreversible action. Restrictions protect the local review and export path. They cannot remove a file already shared or infer relationships absent from the event and policy. Existing files, simulation digests and frozen samples remain unchanged. Retiring this guard requires an equivalent check on release.
