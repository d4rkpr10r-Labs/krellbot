# ADR 1010 — Each saved pack goes where it runs; exports carry exact, checked bytes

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
  Prediction markets while the editor shows the validated revision unchanged.
  A reopened revision keeps the library's runnable flag.
- `GET /api/v1/strategies/drafts/{revision_id}/download` returns a saved
  revision's stored bytes after the session, origin and host checks of the
  other draft reads. A read-only tailnet session may use it, as it may export.
  It refuses an id that is not a SHA-256 digest before reading anything
  (`revision_not_found`), a file that is not a regular file of at most 1 MiB
  or cannot be read (`revision_unreadable`), a file that no longer hashes to
  its id (`revision_changed`), and a revision holding private text, a private
  key or a license token (`revision_holds_private_text`). Answers never repeat
  a path or the text found, and carry `Cache-Control: no-store`. The browser
  hashes the bytes again and saves nothing unless they match. Unsaved edits
  still download as typed.
- A strategy file is refused with `holds_private_text` when any revision,
  saved date or research result holds private text, by the rule below. Every
  value of a repeated key is read. A 1.1 plan's own stricter metadata rule and
  its refusal, `unsafe_spot_plan`, come first.
- A refusal names the newest revision that holds private text by its first 12
  hex digits and saved date, and the field that holds it when that field is
  one of the pack formats' own (`label`, `author`, `origin`, `source`,
  `reference` and the like). A field the person named is never repeated, since
  its name may be private too. The words then say to copy the newest revision
  as new, remove the path, credential or note from the copy, save it and
  export the copy. A copy is a new strategy with one clean revision and no
  research results, so this works even when every revision holds the text.
- Import is unchanged: drafts only, spot and spot plan revisions only, and a
  revision already here changes nothing.

### The private-text rule

This is a check for known shapes, not a guarantee. The owner should read a
file before sharing it.

Text is private when it holds:

- a local path: a drive (`C:\` or `C:/`, after a space, quote, bracket, colon
  or any other non-letter), a shared folder (`\\server`, `//server/share`,
  `smb://`, `cifs://`, `nfs://`, `afp://`), a path of two or more parts from
  the root (`/home/a/`), a home path (`~/`, `~name/`) or a file address
  (`file:/`);
- a credential: an address with a password (`scheme://user:password@`) or with
  a key-like username; a Slack, Discord or Telegram webhook address; a label
  named plainly for a credential, with any value after it; or a bare label
  (`token`, `secret`, `key`, `credentials`) or `Bearer` followed by a key-like
  value;
- a private note: a label named for private notes.

A label is one or two words before `=`, `:=`, `:` or `：`. Its name is split
into words at punctuation, spaces, digits and case changes, so
`kraken_api_secret`, `apiKey` and `Auth-Token` are read as words. It is named
plainly for a credential when it holds a password word (`password`, `passwd`,
`passphrase`), `secret` or `credentials` among other words (`client_secret`,
`secret_key`), `token` or `key` after a qualifier such as `api`, `access`,
`auth`, `bot`, `client`, `private`, `refresh` or a venue or service name
(`bot_token`, `github_token`, `api key`), a joined word such as `apikey`, or
private notes. A value is key-like when it holds an unbroken run of 20 or more
letters and digits with both in it, or a UUID; an Ethereum address (`0x` and
40 hex digits) does not count. Text with `://` is judged as an address.

A field name is checked as text. A field is private as such a label is: one
named plainly for a credential or private notes, holding anything but an
object, `true`, `false`, `null`, `""` or `[]`; one named only `token`,
`secret` or `credentials`, or `token` after another word (`quote_token`),
holding a key-like value. An object is never private by its field's name: a v1
indicator may be called `token`.

Where a bare word meets an ordinary value, the value decides: "Token = SOL",
"My secret: patience", "Top secret: RSI 30" and "Bearer market rally" export.
A password label wins whatever follows it, because a password rarely looks
like a key. A slash between words or numbers ("SMA 10 / 30") and a Reddit name
(`/r/algotrading/`, `/u/someone/`) are ordinary text. An email address is not
one of the three kinds and is not checked. Every pattern has bounded repeats
and every label word is read once, so hostile text is checked in time linear in
its length.

Still let through, and pinned by `tests/test_private_text_known_shapes.py`:

- a short value after a bare label or `Bearer`: `token=abc`, `token := abc`,
  `secret: hunter2`, `Bearer:abc123`;
- a path of one part (`/tmp`) or a drive with no slash (`C:notes.txt`);
- a key with no label before it (`AKIAIOSFODNN7EXAMPLE` on its own);
- labels with no word listed above (`pwd: …`, `pin=…`);
- a `credentials` object holding a user and a pass, and a field named only
  `key`;
- private prose with none of these shapes, such as a name or an email address.

Still refused, and pinned by the same test:

- words between slashes, read as a path: "Plan B: /buy/ dips", "(/ETH/)
  rotation";
- a letter, a colon and a slash, read as a drive: "a:/b test", "Sizing: x:/y";
- a password label with an ordinary value: "Password: none needed";
- a home path with no name in it: "log at ~/krell.log";
- a long address after a bare label, read as a key: "Token: So111…1112";
- a joined name holding `secret`: "secret_sauce: momentum", and a field named
  `secret_sauce`.

## Consequences

One private revision blocks its whole strategy file until the owner exports a
clean copy. The rule matches shapes, so private text in another shape can still
pass, and harmless text in a listed shape is refused: the lists above say
which. Review free text before sharing. There is no live path, no trusted
import of evidence and no new format in a strategy file.

## Reversal

Remove the download route and the export check together. Saved drafts and
results are untouched.
