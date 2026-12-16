# 1016. Keep the original trial beside each starter in Strategies

## Context

The first-run wizard and Workspace offered a pinned run for each original
strategy. Opening the same starter list in Strategies offered only copying,
including when a draft was already open.

## Decision

Use the existing read-only trial beside each fetched starter in both editor
layouts. Require the same full-document comparison as in Workspace. A copied
name or changed document cannot inherit the original run.

## Consequences

Changing the example allocation leaves the editor and saved revisions alone.
Choosing Use continues to copy the original pack under the existing editor
rules. No engine, network, storage, validation or execution behavior changes.

## Reversal

Remove the trial disclosure from the editor. Keep exact document checks for
any other interface using catalogue data.
