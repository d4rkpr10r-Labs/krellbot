# 1117 · Withhold a strategy review when its text holds two values for one term

## Context

[ADR 0720](0720-unambiguous-pack-input.md) made Save refuse text that names a
field twice, but left the explanation beside the Editor on `JSON.parse`, which
keeps the last value. So a draft holding `"cap_quote":"10","cap_\u0071uote":"60"`
was reviewed at 60 in **Before this paper run**, its rules and its CSV, while
Save refused it. A number `JSON.parse` reads as Infinity was worse: a rule
against `1e400` read "the close price is greater than null". Save sends that
number as `null` and the Editor keeps showing its own text as the saved
revision's.

Every finite number reads as the engine runs it. An integer past 2^53 passes
validation only where the engine converts it with `float()`, as a rule's number
or a power mean's `p`, and a long decimal or `-0` reads the same in Python and
the browser. Validate refuses `1e400` or `1e650` as a percentage, a stop or a
rule's number, but accepts one as a power mean's `p`.

## Decision

`parsePackTerms` in `packJson.ts` is 0720's `parsePackJson` that also refuses a
number read as Infinity, noted in the same walk that counts the fields.
`explainPack` reads with it. Such text gets no review, order size, explained
rules or CSV export, only words saying why and what to fix: 0720's "The same
field appears twice. Keep one value for each field, then save." or "A number is
too large to read. Use a smaller number, then save." Correct text brings the
review back. After Save only the second can appear, since Save refuses a
repeat.

The panel builds one explanation per change and hands it to `spotSummary`,
which explained the same text a second time before.

Run, the guided Run and the first-run wizard are unchanged. They read a saved
revision as the server parsed and returned it, so they state the value Start
uses: the last one of a repeated field in a revision written by hand.

## Consequences

On a 500 KB draft `explainPack` takes about 2 to 6 times as long, depending on
the draft's shape, but runs once per keystroke instead of twice. A whole
keystroke, the Editor's read and the panel's render, ranged from about 15%
faster (many indicators) to about 27% slower (one long text, 9.5 to 12 ms).

The arm diff, revision compare and Apply, the size preview and library rows
still read the last value of a repeated field.

## Reversal

Read with `JSON.parse` in `explainPack`, drop `parsePackTerms` and the
`unstated` words. Nothing saved needs a change.
