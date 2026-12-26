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
  value of a repeated key is read. The size bounds count each revision's saved
  bytes as it is read, so a strategy with too many revisions or saved bytes is
  refused (`strategy_too_large`) before any of its text is checked, and its
  research results are counted before they are checked. A strategy just under
  those bounds is read and checked in full, and can still be refused for the
  size of the file it would make. A 1.1 plan's own stricter metadata rule and
  its refusal, `unsafe_spot_plan`, come before this one.
- A refusal names the newest revision that holds private text by its first 12
  hex digits and saved date, and the field, when it is one of the pack's own
  in its own place (`label`, `origin`, a prediction pack's `source`, a joint
  pack's `reference` and the like). A field the person named, or a look-alike
  nested elsewhere, is never named, since its name may be private too. The
  words then say to copy the newest spot revision as new, remove any path,
  credential or note from the copy, save it and export the copy. A copy is a
  new strategy with one revision and no research results, and only spot
  revisions export, so this works whichever revisions hold the text. A
  strategy with no spot revision is refused as `not_a_spot_strategy` first,
  and the download of each of its revisions says to remove the text in the
  editor, save and export again.
- Import is unchanged: drafts only, spot and spot plan revisions only, and a
  revision already here changes nothing.

### The private-text rule

This is a check for known shapes, not a guarantee. The owner should read a
file before sharing it.

Text is private when it holds:

- a local path: a drive (`C:\` or `C:/`, unless a letter or digit comes just
  before it), a shared folder (`\\server`, `//server/share`, `smb://`,
  `cifs://`, `nfs://`, `afp://`), a path of two or more parts from the root
  (`/home/a/`), a home path (`~/`, `$HOME/`, `${HOME}/`, `%USERPROFILE%\`,
  `%APPDATA%\`) or a file address (`file:/`);
- a credential: an address with a password (`scheme://user:password@`) or with
  a key-like username, a Slack, Discord or Telegram webhook address, `Bearer`
  before a key-like word, or a label named for a credential;
- a private note: a label named for private notes.

A label is one or two words, quoted or not, before `=`, `:=`, `:` or `：`. Its
name is read as its lowercased letters, digits and marks dropped and two words
joined, so `API key`, `api_key` and `apiKey` all read `apikey`, and `token2`
reads `token`. A name that holds `password`, `passwd`, `passphrase`, `apikey`,
`apisecret`, `apitoken`, `secretkey`, `privatekey`, `clientsecret`,
`accesstoken`, `accesskey`, `authtoken`, `refreshtoken`, `bottoken`,
`privatenote`, `seedphrase`, `recoveryphrase`, `secretphrase` or `mnemonic`
makes what follows private, whatever it is. A name that ends in `token`, `key`
or `keys`, or holds `secret` or `credential` anywhere, does so only when what
follows looks like a key: the next word, or for a field a word in its first 256
characters, holds an unbroken run of 20 or more letters and digits with both in
it (`0x` and 64 hex digits, a wallet's private key, is one) or is a UUID. An
Ethereum address (`0x` and 40 hex digits) does not count, and a word with `://`
is judged as an address. A field name is checked as text, and a field is
private by its name as such a label is, unless it holds an object, `true`,
`false`, `null`, `""` or `[]`: a v1 indicator may be called `token`.

So "Token = SOL", "My secret: patience", "Session key: London open" and
"Bearer market rally" export, while `client_secret=…`, `Seed phrase: …` and
`Password: …` are refused whatever follows. A slash between words or numbers
("SMA 10 / 30"), "about" before a word ("~ETH/BTC"), a Reddit name
(`/r/algotrading/`) and a web address (`https://…/~name/…`) are ordinary text.
Every pattern has bounded repeats and every label word is read once, so hostile
text is checked in time linear in its length.

The examples below are pinned by `tests/test_private_text_known_shapes.py`.
Neither list is complete.

It still lets through:

- an ordinary-looking password or code after a bare label or `Bearer`:
  `secret: hunter2`, `token=abc`, `github_token=abc`, `Bearer:abc123`;
- relative paths, a path of one part and another user's home:
  `Documents/trading/x.csv`, `../private/x.csv`, `/tmp`, `C:notes.txt`,
  `~alice/notes.txt`;
- a key far from its label, or with no label: `Secret: my key is …`, a bare
  `AKIA…` key;
- a label of more than two words before the colon: `API key (read only): …`,
  `API key 2: …`;
- labels with none of the words above (`pwd:`, `pin=`, a label in another
  language), a `credentials` object holding a user and a pass, and private
  prose such as a name or an email address.

It still refuses by mistake:

- words between slashes, read as a path ("Plan B: /buy/ dips"), and a letter,
  a colon and a slash, read as a drive ("a:/b test");
- a listed word before an ordinary value: "Password: none needed", "Private
  key: none";
- a name that only contains a listed word: "Robot token: SOL", "API keyword:
  momentum", a `password_hint` field;
- a long address or code after a name that ends in `token` or `key`: "Token:
  So111…112", "Monkey: 1234567890abcdefghij", a `public_key` field.

## Consequences

One private revision blocks its whole strategy file until the owner exports a
clean copy. The rule matches shapes, so private text in another shape can still
pass, and harmless text in a listed shape is refused: the examples above show
the kinds. Review free text before sharing. There is no live path, no trusted
import of evidence and no new format in a strategy file.

## Reversal

Remove the download route and the export check together. Saved drafts and
results are untouched.
