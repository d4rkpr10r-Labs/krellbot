# 1163 · Replay prices only reads taken while the market was open, in its own unit

## Context

A prediction replay checks each observation against its own opening and
close at its capture time. A capture can end after the opening while its
market record or book was read before it. The replay could then decide
from that read, though a fill always needs a later book. Discovery, wallet
copies and pair evidence already refuse such reads (ADR 1164, ADR 1167).
A recording could also claim a settlement unit that is not its venue's,
which the paper ledger would count as the venue's own.

## Options

Refusing a whole recording for one such observation would also refuse
recordings that replay correctly today, for example one read after the
close while the venue still showed the market open, which the replay
already refuses on its own with `past_close_time`. A new reason code would
need new screen text. `before_open_time` exists and the replay screen
shows it.

## Decision

- When a decision or a fill reads an observation's book, the replay
  refuses it with `before_open_time` if the market record or the book was
  read before that observation's opening time. A read exactly at opening
  counts. Every earlier check keeps its reason. A waiting decision stays
  and can fill at a later book. The close is unchanged: a capture at or
  after it gives `past_close_time`, or `not_open` when its record already
  says closed.
- Preview, replay, streamed import and the selected-decision rerun refuse
  the whole recording, in fixed words, when:
  - its settlement unit is not the venue's: USD for Kalshi and pUSD for
    Polymarket, as `family_risk.UNITS` counts them. Nothing is converted.
  - a later observation moves the opening time past the reads of an
    earlier observation the replay could use: one with a book, eligible at
    its capture and read at or after its own opening.
- The two recording checks come after every other check of the recording
  itself. They come before the pack, execution and scenario checks, so a
  recording that fails both kinds shows the recording's reason.

## Consequences

The shipped examples and the fixtures replay with the same results. A
recording that decided or filled from a pre-opening read now replays
differently: a saved study or experiment reports a mismatch at that
decision, and its saved replay evidence no longer reproduces. A saved
experiment whose recording has a foreign unit or a moved opening can no
longer be checked, and the experiments screen says only that it could not
check the draft. Recording formats and digests are unchanged. Paper runs
and the paper ledger are not touched.

Polymarket's book time is the one the venue sends. A book older than 60
seconds was already refused as stale, so a quiet book whose time is from
before the opening can be refused here only in the first minute after it.

## Reversal

Remove the book-read comparison, the two recording checks and their two
public messages. A venue with a real pre-opening session needs a versioned
rule first.
