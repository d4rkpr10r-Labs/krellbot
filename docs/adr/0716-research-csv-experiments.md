# 0716 — Read the CSV Research saves as a spot experiment's candles

## Context

Research saves each spot dataset as a CSV (`krellbot.data.cache`). It writes the line `ts_ms,open,high,low,close,volume`, then one row per bar, with LF line breaks. Each amount is `str()` of its Decimal, which writes some amounts with an exponent, such as `1E-8` or `0E-8`. The experiment routes took only a `krellbot.candles.v1` JSON file, so sharing an experiment over a saved dataset meant writing that file by hand. The CSV names no market or interval. Research's own CSV reader skips rows it cannot read, which would leave a whole-file experiment ambiguous.

## Options

A format selector with typed venue and pair adds controls, and typed names are one more input to check. Taking the interval from the spacing of the first rows picks the wrong one after an early gap, and a one-bar file has no spacing. Reusing Research's reader drops bad rows. Reading floats would change digests.

## Decision

When a spot pack's data starts with `ts_ms`, the export and verify routes read it as a Research CSV. No JSON text can start that way, so nothing else changes. `csv_attachment` turns the whole file into the v1 attachment in memory, in the manifest's Decimal settings. It uses the pack's market and timeframe, and each row's time and amounts as text. An exponent is written out in full, with no float. Lines end in LF or CRLF, the same throughout, the last line too. It counts the lines before it reads a row and refuses any other layout in fixed words. A pack with several markets is refused for a CSV. The attachment then meets every check a JSON attachment meets.

## Consequences

The same candles as CSV and as JSON have one digest, so each verifies the other's drafts. Holdout locks and the future-read diagnosis treat them alike. A draft carries only the attachment's digest: no CSV text, file name or market name. A CSV at another timeframe, or for one of several markets, needs the JSON file. A CSV saved again by a spreadsheet is likely refused, or makes a different digest. The panel gets no new control: its spot data fields also accept `.csv`. Event packs still take JSON only.

## Reversal

Remove the routes' recognition and `csv_attachment`. A draft made from a CSV still verifies with the equivalent JSON file, because its digest is the attachment's.
