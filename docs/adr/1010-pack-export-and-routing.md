# ADR 1010 — Each saved pack goes where it runs; exports carry exact, private-free bytes

## Context

One strategy id can hold revisions in several formats. Strategies offered Run
and a backtest to every validated revision, including event contract packs 2
and joint packs 3, which no spot engine runs, and a validated 1.1 plan reopened
from the library lost Run. **Export pack** downloaded the editor's text, not
the saved revision. A strategy file carried every revision saved under its id,
their saved dates and research results, and was refused only for a private key
or license token, so a local path, credential or private note in a sibling
revision left the computer.

## Options

1. Allow one format per id. This breaks revisions already saved.
2. Check only the revision on screen. Its siblings still travel in the
   strategy file.
3. Route each revision by its own format, serve a saved revision's exact bytes
   through a checked read, and check everything a strategy file carries.

## Decision

Option 3.

- Run opens a validated v1 pack and a 1.1 plan the library lists as runnable.
  Research backtests v1 only. Event and joint packs name their place in
  Prediction markets. A reopened revision keeps the library's runnable flag.
- `GET /api/v1/strategies/drafts/{revision_id}/download` returns a saved
  revision's stored bytes after the session, origin and host checks of the
  other draft reads. A read-only tailnet session may use it, as it may export.
  It refuses an id that is not a SHA-256 digest before reading anything, a
  file that is not a regular file of at most 1 MiB or no longer hashes to its
  id, and a revision holding private text, a private key or a license token.
  Every answer uses fixed words that never repeat a path or the text found,
  with `Cache-Control: no-store`. The browser hashes the bytes again and saves
  nothing unless they match. Unsaved edits still download as typed.
- A strategy file is refused with `holds_private_text` when any revision,
  saved date or research result holds a local path (a drive, a shared folder,
  a path of two or more parts, a home file or a file address), a credential (in
  an address, after "bearer", assigned or labelled as in `token=` or
  `password:`, or a webhook address), or a field named for a credential or a
  private note that holds a value. Every value of a repeated key is read. A
  slash between words or numbers, as in "SMA 10 / 30", still exports. A 1.1
  plan's own stricter metadata rule and its refusal, `unsafe_spot_plan`, come
  first.
- Import is unchanged: drafts only, spot and spot plan revisions only, and a
  revision already here changes nothing.

## Consequences

One private revision blocks its whole strategy file until the owner copies a
clean revision as new. The rule matches shapes, so private prose without a
path or credential shape can still pass: review free text before sharing.
There is no live path, no trusted import of evidence and no new format in a
strategy file.

## Reversal

Remove the download route and the export check together. Saved drafts and
results are untouched.
