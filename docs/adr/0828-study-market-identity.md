# 0828 · A frozen BTC study refuses a recording that changes its market

## Context

The replay refuses a recording whose readings change event, series or settlement unit (ADR 0903). A frozen BTC study (ADR 1302) replays only the bound reading, the first reading after the decision and a final after it, and only for a decision it replays. So it judged a decision whose readings by the source time or at the decision named another market, and a decision too late by its own clock or skipped by `bind` kept its label whatever its readings named. Elsewhere, a change after the decision refused the study only as a changed contract term.

## Options

Run the replay's whole recording check on the study's recording: it also refuses what the study skips or labels on purpose, such as two readings at one capture time by the source time (a skip) or a recording in another unit where ADR 1158 keeps the label, so existing tests, the joint panel example among them, would change. Check before the blocks: a contract that left a withheld event or joined one would be refused instead of blocked, against ADR 0820. Check after the blocks.

## Decision

Check after the blocks, with the replay's own rule, through one helper that the replay keeps using as before. For a decision that is not blocked, every reading, whenever captured and the final included, must name one event, series and settlement unit, or the whole study is refused with the replay's message ("Market identity changed during the recording."). The check comes right after the forecast and holdout blocks, before the lateness label and the bind skip, so a too-late or skipped decision is checked too.

## Consequences

The study, export, verify, a rerun of that decision and the joint paper replay refuse alike. The joint route answers in the replay's words, and the studies route in its existing words for cases, as for the unit (ADR 1158). A blocked decision never reaches the check, as it never reaches the token, later-terms and unit checks (ADR 0820), so a contract that left a withheld event or joined one stays blocked. An event, series or unit change after the decision now refuses with the replay's message instead of as a changed contract term. A recording wholly in another unit passes this check and meets the unit rule of ADR 1158 as before. Valid studies keep their bytes and digest, and the format stays v1: the check only refuses. A study file that judged such a decision is refused when verified, or when that decision is rerun; its other decisions still rerun. A file that marks it blocked gives `unverifiable` when verified in a home that also blocks it, or when that decision is rerun, and is refused when verified in a home that does not block it.

## Reversal

Remove the study's call. The replay keeps its rule (ADR 0903), and valid studies keep their bytes and digest either way.
