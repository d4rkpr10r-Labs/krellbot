# 1010 · Route validated strategy documents by format

## Context

A strategy ID may own several revisions in different formats. A validated
event or joint document can be inspected safely. It cannot run as a spot
strategy. A raw download of the editor text could include an unrelated
field, a local path or a secret removed from an earlier saved version.

## Options

Restrict a strategy ID to one format, trust a single sibling's validation,
or check each document and its identity independently. The last option
preserves existing revisions while keeping execution authority separate.

## Decision

Keep the v1 draft text download with a portability check. For newer
formats, the authenticated read returns the stored canonical bytes of a
validated or deployed revision. Check its exact SHA-256, format, public
metadata and strategy ID. Verify the digest again in the browser. An
unsaved edit cannot silently download an older file.

Apply portability and format checks to every exported bundle revision.
Allow a valid event v2 revision to use the existing reviewed draft import
alongside v1, 1.1 and joint v3 revisions. Keep the bundle ID constraints,
the explicit two-step review and the existing handling of evidence and
duplicate drafts. No command is executed at import.

## Consequences

An invalid or private revision can block the whole bundle. An owner can
still download a specific valid revision. Enter scheduled paper through
Run only for supported spot strategies. Inspect event and joint packs in
Markets. A saved joint revision supports isolated replay only.

## Reversal

Remove the individual download route and disable these versioned file
actions together. Retain all local drafts and evidence. Do not route a
versioned pack through a different executor.
