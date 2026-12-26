# 1117 · Withhold a strategy review when its text holds two values for one term

## Context

[ADR 0720](0720-unambiguous-pack-input.md) made Save refuse text that names a
field twice, but left the explanation beside the Editor on `JSON.parse`, which
keeps the last value. So a draft holding `"cap_quote":"10","cap_\u0071uote":"60"`
was reviewed at 60 in **Before this paper run**, its rules and its CSV, while
Save refused it. A number `JSON.parse` reads as Infinity was worse: a rule
against `1e400` read "the close price is greater than null", and the Editor's
Save sends that number as `null`. The guided Run's "risk per buy" also read the
last value.

Every finite number reads as the engine runs it. An integer past 2^53 passes
validation only where the engine converts it with `float()`, as a rule's number
or a power mean's `p`, and a long decimal or `-0` reads the same in Python and
the browser. Validate refuses `1e400` or `1e650` as a percentage, a stop or a
rule's number, but accepts one as a power mean's `p`.

## Decision

`parsePackTerms` in `packJson.ts` is 0720's `parsePackJson` that also refuses a
number read as Infinity. `explainPack` and the guided risk per buy read with it,
and `spotSummary` follows `explainPack`. Such text gets no review, order size,
explained rules or CSV export, only 0720's words: "The same field appears twice.
Keep one value for each field, then save." A saved revision is never changed, so
its words end "then save a new revision", and those for a number say "A number
is too large to read". Correct text brings the review back. Every finite number
reads as before.

A saved revision with a repeat can only be written by hand: the draft store
writes sorted JSON from a parsed object. Start reads it with `json.loads` and
arms on the last value, so Run's review says "A paper run started from it uses
the last value" (or "reads that number as infinity"). Start is unchanged.

## Consequences

One keystroke on a 500 KB draft costs at most 1.6 times as long as before.
The arm diff, revision compare and Apply, the size preview, library rows, the
running revision view, the canvas and Copy as new still read the last value.

## Reversal

Read with `JSON.parse` in `explainPack` and `riskCapFromPack`, drop
`parsePackTerms` and the `unstated` words. Nothing saved needs a change.
