# 0720. Refuse strategy text that names a field twice

## Context

JSON lets one object name a field twice. The browser's `JSON.parse` and
Python's `json.loads` keep only the last value, so a pack that held
`"max_account_pct": 5` and later `"max_account_pct": 25` was saved or
previewed at 25 without a word to its author. An escaped spelling such as
`"max_\u0061ccount_pct"` names the same field. The library's strategy file
import and the event, joint and grid routes already refused such text with
their own readers. The Strategies editor, a pack file opened there, a forecast
pack opened in Prediction markets and the draft create and edit routes did not.

## Decision

Those paths refuse text that names a field twice in one object, at any depth,
and keep every other answer they gave, apart from the nesting margin below.

- The browser reads with `JSON.parse`, then compares the number of fields in
  the objects it built with the number of colons outside strings in the text.
  Valid JSON writes one colon for each field, and parsing keeps one value for
  each name, so the counts differ exactly when an object repeats a name. The
  walk keeps its own stack, so it reads any depth `JSON.parse` reads. Text
  `JSON.parse` refuses keeps its old refusal, and a number such as `1e800`
  reads as before.
- Strategies says "The same field appears twice. Keep one value for each
  field, then save." on Save or Import, and in place of the form while the
  text repeats a field. The text stays as typed, the Label field does not
  rewrite it, and typing is never blocked. A pack file that repeats a field is
  refused before it replaces the draft. Prediction markets refuses the file
  before any preview, so no paper run starts from it.
- The draft routes keep their request checks and their first read of the body.
  Once that read gives a body with a `pack` object, the same bytes are read
  again with the forecast pack routes' check for repeated keys. A repeat answers
  400 with a fixed detail that repeats nothing from the body. The session,
  CSRF, origin and host checks still answer first. A byte order mark, UTF-16,
  UTF-32, `NaN`, invalid UTF-8, lone surrogates and nesting the first read
  cannot take get the answers they got before. The check needs more depth than
  the first read where an object sits deepest: two levels on Python 3.13 and
  one on 3.10, measured on Linux. Text whose deepest object sits within that
  margin of the first read's limit now answers 400 "This text is nested too
  deeply to check" and is never saved, where before it reached the draft
  service.

## Options

A `JSON.parse` reviver that counts the same fields was six to eight times
slower than `JSON.parse` on large text, threw on nesting `JSON.parse` reads,
and refused numbers it cannot hold. Reading the body only with the strategy
file import's full reader, on text decoded as UTF-8, would have refused
UTF-16 and UTF-32 bodies and changed the answers for `NaN`, deep nesting and
lone surrogates.

## Consequences

The same names in separate objects, such as two markets, stay valid. Saved
revisions are written from parsed objects, so none holds a repeat, and a file
that names each field once opens as before. The browser check takes about
2.7 times as long as `JSON.parse` alone: 2.4 ms for a 353 KiB pack.

Files in the packs folder, community installs, signed creator packs, the CLI,
the MCP and agent draft tools, and the paper arm and tick still keep the last
value. The explanation beside the Editor did too, until [ADR 1117](1117-ambiguous-review.md).

## Reversal

Read with `JSON.parse` again in the Editor and Prediction markets, and drop
the second read from the draft routes. Nothing saved needs a change, because
no saved revision holds a repeat. The browser and the routes would then keep
the last value of a repeated field again.
