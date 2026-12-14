# Frozen experiments

The v1 manifest is a local research document for a spot pack or a single prediction contract pack. It contains the exact canonical JSON pack and an ordered decision for every input step, including waits, refusals and settlement. It records the engine version, Python major and minor version, release dependency lock digest, fee and fill assumptions, starting cash and any disjoint spot holdout. A spot experiment also records its timeframe, because a research run can use a timeframe other than the pack's. Every experiment starts flat with no pending order. It covers spot research runs with the next-open fill model and exact replays of a saved prediction pack. These are outside v1: confirmation runs, variant replays, manual replays without a pack, spot plan 1.1 packs, and paper runs with their managed exits and recurring buys.

The holdout is the lock the run was checked against. A confirmation run scores inside its lock, so the builder refuses it when the caller passes that lock. Neither the builder nor the reader can detect a confirmation run if the lock is left out. They also cannot tell a variant replay from an exact one. Do not record either.

The document identifies the original data by SHA-256. Keep that data separately. The source ledger, data files and workspace paths are unnecessary to the format. Matching hashes show consistency only. The author can also change a result and recompute every hash. Verify against local inputs before relying on a result.

## Format for developers

Use `krellbot.research.experiment_manifest.SCHEMA` for JSON Schema draft 2020-12. The Python reader also checks bounded UTF-8 with no lone surrogates, unique keys, integer timestamp types, pack lint, identity, compatible models, strictly increasing time, disjoint lock boundaries and digest consistency. It checks in fixed Decimal settings, so the caller's Decimal context cannot change a verdict. Any malformed input raises `ValueError`. The reader never starts a strategy.

The v1 limits are 24 MiB per document, 256 KiB per canonical pack, 100,000 spot steps and 10,000 prediction observations. 100,000 steps is about 11 years of hourly bars. 10,000 observations is the prediction replay's own limit. A spot step holds at most 4 fills, a signal and its stop. A prediction step holds at most 20 fills, one for each book level the order takes. Replay reads up to 50 levels from an imported recording. A run whose order takes more than 20 of them cannot be recorded in v1 and is refused. Most bars have no fill. A run with fills on nearly every bar can reach the byte limit before the step limit. The reader also counts objects and arrays before it parses a document.

Each amount has one text: plain digits, no exponent and no trailing zeros, such as `0`, `4.2` or `0.00000075`. Write a `Decimal` with `amount()`. The reader refuses any other text, such as `4.20` or `7.5E-7`. The queue assumption keeps the text the replay recorded, such as `12.50`, because the replay's scenario digest covers that text.

Canonical bytes use Python JSON with sorted keys, compact separators, ASCII escapes and no non-finite numbers. Hash the pack and ordered sequence separately. Compute the manifest hash over the whole object excluding only `manifest_sha256`. This internal format includes the original pack content. Do not publish it directly. Use a reviewed transfer to avoid disclosing sensitive pack metadata.

## Reproducing a result

`krellbot.application.experiment_verifier.record` runs a supported experiment on local data and returns its document. `verify` reruns a document on data you attach again. It compares the input's identity, the costs and the starting state, then every step in order, then the final ledger.

A spot run takes this attachment. Give one row per bar with no gaps. Prices are plain decimal text above zero. Volume is zero or more. Timestamps are integer milliseconds at each bar's open.

```json
{
  "format": "krellbot.candles.v1",
  "venue": "kraken",
  "pair": "SUIUSD",
  "timeframe": "1h",
  "candles": [
    {"ts_ms": 0, "open": "10", "high": "11", "low": "9", "close": "10.2", "volume": "5"}
  ]
}
```

The venue and pair must be one of the pack's markets. The timeframe can differ from the pack's. A spot run also takes starting cash and costs: the fill model `next_open`, the fee model `taker, per side`, fee basis points and slippage basis points as integers, and a slippage multiplier as decimal text, such as `"1"`. A research run passes the multiplier as a float, so the verifier refuses one that a float would change. The run uses main's research loop with the next-open fill model: the same signals, stops, protections, warm-up and ledger. A spot step's status is `locked` while a protection holds new entries. Otherwise it is `filled`, `unfunded` when a queued buy could not be paid for, or `observed`. Its reason is the rule's decision: `warmup`, `flat`, `entry` or `exit`. Its stop is the entry signal's stop. A spot step has no intent, limit or requested amount.

Experiment v1 fixes its Decimal settings when converting Research CSV,
creating a draft and verifying it. A caller's rounding mode, traps or
preference for lowercase exponents cannot change the replay. This keeps
the ordered sequence and ledger evidence stable across isolated homes.

`csv_attachment(pack, text)` reads the CSV Research saves for a spot dataset as the attachment it stands for (ADR 0716). Research saves it as `<home>/cache/<venue>__<pair>__<timeframe>.csv`, and each fetched version as `<home>/datasets/imported/<venue>__<pair>__<timeframe>/<sha256>.csv`, with any `/` in the pair as `_`. It writes the line `ts_ms,open,high,low,close,volume`, then one row per bar, each line ending in a line break. A CSV names no market or interval, so the attachment takes the pack's market and the pack's timeframe. Krellbot can't tell which market or timeframe a CSV holds, and never reads the file's name. Choose the CSV saved for the pack's market and timeframe, as its path names them: a CSV of another market makes an experiment that names the pack's market. A pack with several markets, or data at another timeframe, needs the JSON attachment. So does a draft made from JSON at another timeframe than the pack's: the same bars as a CSV stand for the pack's timeframe, so their SHA-256 differs. Each row keeps its time and its amounts' text. Research writes some amounts with an exponent, such as `1E-8` or `0E-8`. The reader writes each out in full, `0.00000001` or `0.00000000`, without a float. So the same candles as JSON have the same SHA-256, and either one verifies the other's experiment. Only that SHA-256 links an experiment to its attachment, as for JSON, so a draft carries no CSV text or file name. Lines end in LF or CRLF, the same throughout, the last line too. Anything else is refused in fixed words before anything runs: another first line, column or field count, a byte order mark, quotes, signs, spaces, a formula, an empty field, `NaN`, `Infinity`, an exponent Research would not write, such as `1e-8`, a mixed or missing line break, a blank line or trailing text. The lines are counted before any row is read, so a file of more than 100,000 bars is refused unread. The bars then meet every check of the JSON attachment, in the same words: one row per bar, no gaps or repeats, in time order, at the pack's timeframe, and valid candles. A time of more than 15 digits, or an amount too long for v1 once written out, such as `1E-999`, stays text and gets the same words as in JSON. A zero with a positive exponent writes out as `0`, however long the exponent.

An event run takes a prediction recording and the event pack. It runs main's exact replay in a new temporary ledger. An optional queue assumption is part of the scenario. The fee model comes from the recording. Each step records the decision, the fills it made, cash, fees, and the position's quantity and payout. Given a home, it first meets that home's locked forecast split, as a replay does: while the split is locked, a market it withholds, or one whose recording names an event the split joins to a withheld forecast, is refused as `forecast_withheld` before anything runs. Forecast records, a holdout or a family link that cannot be read while locked refuse as `forecasts_unavailable` (ADR 0829).

Both run in the reader's fixed Decimal settings, so the caller's settings cannot change a result. Nothing is written to the home. No run, arm, order or receipt is restored. No network is used.

`verify` checks the document first. A tampered document raises `ValueError`. Then it compares the engine and the attachment's SHA-256. Either difference is a mismatch with no step. For a spot run it then checks the receiving home's holdout lock as a research run would, keyed by the pack's id, the venue, the pair and the pack's timeframe. A copy of a pack under another id is a different key, so a lock on the original does not refuse it. A run that overlaps the lock is refused before anything runs. The document's holdout counts as declared bounds, so a different local lock for the same key also refuses. For an event run it checks the receiving home's locked forecast split, as `record` does. A refusal gives the code and no step or result.

Otherwise `verify` reruns the experiment. It compares the rerun's input identity first: provider, market, timeframe and SHA-256. Then it compares the costs, then the starting state. Each of these differences is a mismatch with no step. Then it reports the first step that differs: its zero-based index, the group that differs and both steps. Groups are checked in this order: time, decision, fill, fees, settlement, quantity, cash. A step that only one side has is group `count`, with `None` for the side that lacks it. The input's step count and first and last times are not compared before the steps. The reader already ties them to the document's steps, so an added, removed or retimed step is reported at its own index. A final ledger difference comes last, with no step. A match means these inputs reproduced these steps. It does not show that the inputs are genuine or that the strategy profits.

A spot attachment holds at most 100,000 bars. Before a strategy runs, the verifier also bounds its work: the bars times a weight for each bar, indicator window and condition leaf. The limit admits 100,000 hourly bars with four indicators at lint's longest window. An event recording holds at most 2 MiB, as the replay route allows. Pack lint is not bounded. It runs before these bounds and checks the pack and every variant of a declared sweep, up to 64 variants. `record` and `verify` each lint a spot pack twice: once on the way in, and once when they seal the run's own document. A pack near the 256 KiB limit that declares a 64-variant sweep can take minutes to check. Check a document from someone you do not trust where you can stop the check. A spot run whose entry stop falls below zero cannot be written in v1. A receiving home with no lock cannot contradict the sender's holdout. That holdout stays evidence and grants no local permission.

## Sharing safely

`krellbot.application.experiment_transfer` turns a sealed experiment into a draft and back. Research calls it through the workstation steps below. No run or command does. The draft format is `krellbot.experiment-transfer.v1`.

`export` writes the draft as canonical bytes. A draft is the experiment without its pack, its provider and market names and its input data. Only their SHA-256 digests link the draft to them. The pack's id, label, author, notes, forecast source and any other text stay behind. So do the candles or the recording, with its source label. One exception travels whole: the built-in rehearsal pack and its 50 synthetic hourly bars, when both match the digests pinned in the module. These are simulated data, not market data.

A recipient still sees the rest: the engine version, Python version and dependency lock digest, the spot timeframe, the step count and first and last times, the costs, the starting cash, any holdout bounds and lock digest, and each step's time, codes, stop, limit and requested amounts, fills, cash, fees, quantity and payout. It also sees the pack, input, sequence, ledger and manifest digests. An event's fee model names its provider's fee schedule. A draft is not anonymous. A digest can identify a public pack or dataset, and prices with their times can identify the market. Review all of this before sharing. A draft accepts only recognized step codes. A prediction draft preserves a missing recorded book and a resting limit refused under a later price grid without renaming the reason. The recipient still needs the original pack and recording to verify the sequence.

`inspect` reads an untrusted draft. It returns the kind, the step count, both digests and whether the draft carries the rehearsal. It measures the bytes before it parses them: at most 24 MiB, the manifest's limit on objects and arrays, and six levels of nesting outside strings. It then reads UTF-8 JSON with unique keys. A draft holds no fractions, exponents or non-finite numbers. The parser refuses an integer longer than 15 digits before it converts it, whatever the interpreter's own integer limit. A large draft still takes time and memory to parse and check. Check a draft from someone you do not trust where you can stop the check. An unknown field, a step out of order or a changed digest is refused. Any malformed draft raises `ValueError` with fixed words. Reading a draft never runs a strategy, reads a path, writes to a home, uses the network or arms anything.

`attach` rebuilds the original experiment from the original pack and input data. A draft that carries the rehearsal takes neither. Both digests must match. The result must then pass every check of the manifest reader, including the manifest's own digest, so a changed setting is refused. The importer never searches the disk or downloads anything. Attaching lints the pack, as the reader does, and that lint is not bounded.

Verify separately with `verify`. It meets the receiving home's holdout lock and locked forecast split, as above. An author can fabricate a draft and recompute its digests. A match shows only that these local inputs reproduce these steps.

## Checking for future reads

`krellbot.application.experiment_causality.diagnose` checks whether a spot experiment's steps read later bars (ADR 0955). It is a library: no route, screen or command calls it yet.

It runs `verify` first. When the experiment does not verify, or the receiving home's holdout lock refuses it, it returns that answer unchanged and runs nothing else. An event experiment is refused before anything runs, so a forecast the home withholds is never read. A spot pack reads no forecast.

Then it reruns the research loop on changed copies of the attachment and compares each step with the original run. Each copy is an attachment the verifier accepts, with the same times and valid candles, so the lock the verification met covers it.

* **Future.** For each boundary, the later bars move above every price in the input, then below every price, then they are removed. Above, the later bars alternate between a hair over the input's highest price and twice that price, rounded up to a whole price and at most 9999999999999999: a rising bar from the lower price to the higher, then a falling bar, and so on, so every bar is wide. Below, they alternate between half the input's lowest price and a hair under it, falling first, so every bar is narrow. A hair is the price's 13th significant digit, at least the 16th decimal, or less where there is less room: floats, which conditions compare, still tell two prices a hair apart. A comparison of a later price with any level inside the input's range flips in one of the two copies. So does whether a later bar rises or falls, whether it closes above or below the bar before it, and a comparison of its range or body with any size between the narrow bars' and the wide bars'. The volume above is above every volume in the input, up to 9999999999999999, the largest whole volume an attachment holds: it is not above an input volume that large. The volume below is zero. When no price lies between the input and a copy's outer price, that copy's bars are flat at that price, and it flips none of these. A step before the boundary must not change.
* **Correction.** One candle is replaced and keeps its time. By default the middle candle becomes a flat bar at the higher price above the input, with the volume above, or at the higher price below the input, with no volume, when no price lies above. A Python caller can pass a corrected candle instead. A step before it must not change. Changes from that candle on are reported separately, as the reach of one correction.
* **Warm-up.** The earliest bars are removed: a tenth of the input by default, at least one. Only bars where both runs are ready, on that bar and the bar before, are compared, since a cross reads the bar before. The comparison covers the reason, the stop and the indicators. Recursive indicators can need more history to settle. An empty ready window is unknown.

A decision is what the verifier compares for a step: status, reason, stop, fills, quantity and cash. It also includes the side of the order the step's close queues for the next bar, and the stop it leaves resting. The queued price is the next open by design, so it is not compared. In a run without the later bars, the last kept bar has no next bar to queue for, so its order is not compared.

A causal violation is an earlier decision that changed. An earlier indicator that changed while every decision held read a later bar without changing a decision: the future and correction checks report `indicator_read_later_bar`, not a violation. Changes at or after a corrected candle are the reach of that correction, and the warm-up check reports changes after removing history as `sensitive`. Neither is a future read. The result names the earliest changed step, the group that changed first, and the boundary and change that showed it. Groups are checked in this order: decision, fill, quantity, cash, order.

A rerun that stops before the changed bar is a violation too, because an honest copy runs exactly as the original until then. It stops when main's engine stops on its own check, at the step the engine was on, or when the copy's fills do not reconcile with its ledger, at the first step whose fills do not reproduce it. The group then names the check: `engine_check` or `ledger`. A rerun that stops at or after the changed bar could not run.

The verdict, `causality`, is one of:

* `violation`: a rerun changed an earlier decision. It stays a violation whatever else could not run.
* `no_violation_found`: every planned rerun ran, and none changed an earlier decision.
* `incomplete`: no rerun changed an earlier decision, but at least one planned rerun could not run, or the correction had nothing earlier to compare. Missing reruns are never agreement. The future check's `unknown` counts them, and the correction's state is `unknown`.
* `unknown`: no rerun gave evidence, as in a one-bar experiment.

A planned rerun cannot run when the attachment holds no price beyond the input on that side (`no_price_beyond_input`), when the verifier's numeric range refuses the changed copy (`numbers_refused`), or when it stops at or after the changed bar on main's engine check (`engine_check`), as main's engine can when it rounds a changed copy's cash below zero, or on fills that do not reconcile (`ledger`). The future check counts each cause in `could_not_run`, and the correction names its cause and step in `stopped`. Any other error is raised, and so is a stop whose step cannot be found. The warm-up check never changes the verdict.

`coverage`, beside the verdict, is `every_step` when every boundary was checked, `sampled` when only some were, and `none` when there is no boundary. With `sampled`, a verdict covers only the boundaries the result lists.

The reruns stay within 12 times the verifier's work limit. Each rerun counts its bars times the pack's work per bar twice: once for the loop and once for the indicator comparison. Every boundary is checked only when the experiment has at most 65 bars and its reruns fit that budget. A pack heavy enough to come near the verifier's limit is sampled even on a short experiment: 65 bars with 400 averages of 599 bars get 32 boundaries. Otherwise at most 64 boundaries are checked: the last bar, then the bars right after steps that signal, fill or hold an entry back, then evenly spaced others. A read at a step between them can go unseen. The largest experiment v1 accepts gets one boundary, the last bar. A diagnosis reruns the strategy at most 195 times. On a shared four-CPU Linux machine, a diagnosis of 100,000 hourly bars took about 4 minutes with one two-bar average, and about 7 minutes with four 599-bar averages, near the verifier's work limit. Both times include the verification. They were measured before the changed bars took their present shape; the number of reruns and their bars have not changed since.

A `no_violation_found` result means only that these changes moved no earlier decision. It does not prove that a strategy never reads the future. These checks cannot see:

* a read that only changes for later prices or volumes inside the input's range, such as a band between two input prices, since every changed value lies outside it (a corrected candle can test one such value);
* a read of a later bar's wicks, of a later bar at one price (its open equals its close, or its high its low), or of two later bars in a row that both rise or both fall, since every changed bar is a plain rising or falling bar and the copies alternate;
* a read of a later bar's size (range, body, or high to low ratio) that only changes beyond what the wide and narrow bars reach;
* a step that reads its own bar's later prices, such as the high before the low. That is intrabar order, not a later bar.

Everything runs in the manifest's fixed Decimal settings, so the caller's settings cannot change a result. Nothing is written to the home, the experiment and its attachment do not change, and no network is used. The result carries the original input's digest and the corrected attachment's digest. The boundaries, the prices and volume of each copy (`above` and `below`) and the corrected candle it names define every copy.

## Workstation steps

Open **Research** and expand **Share or verify an experiment**. Nothing there is saved on the workstation.

To make a draft, choose the experiment:

* **Synthetic rehearsal**: the built-in pack and its 50 made-up hourly bars, with 10,000 starting cash, a fee of 40 basis points per side and 5 basis points of slippage at 1x, research's defaults for Kraken. The draft carries both, so it verifies without files.
* **Spot pack and candles**: a pack file, a candles file in the shape above, the starting cash, the fee and slippage in whole basis points, and the slippage multiplier. Write amounts as plain decimals without thousands separators, such as `10000` or `1.5`. The panel drops spaces and trailing zeros, and names any setting `record` would refuse and what to type there. When the pack lists one market, the candles file can also be the CSV Research saved for it at the pack's timeframe. Krellbot can't tell which market or timeframe a CSV holds. It uses the pack's, so choose the CSV saved for that market and timeframe.
* **Prediction pack and recording**: an event pack and its prediction recording. The contract runs without a queue assumption.

**Make draft** records the experiment on this workstation, as `record` does. A spot draft under the locked pack's id meets this home's holdout lock, and data that overlaps the holdout is refused. A copy of the pack under another id is not checked. A prediction draft meets this home's locked forecast split, so a market it withholds is refused. **Download draft** saves it. Review what a draft discloses, above, before you share it.

To check a draft, choose its file and press **Read draft**. Reading runs nothing. It shows the kind, the step count, the SHA-256 of the file, the pack and the data, and whether the draft carries the rehearsal. Any other draft needs its original pack and data, matched by digest. Krellbot never searches the disk for them. A spot draft's data can be its candles file. It can also be the CSV Research saved with the same bars, if the pack lists one market and the draft was made at the pack's timeframe. **Verify draft** reruns the experiment here, as `verify` does, and shows a match, the first mismatch or a refusal:

* A step mismatch names the step, counted from zero as above, the group that differs and both values.
* An engine, input, costs, starting state or ledger mismatch names no step.
* A refusal by this home's holdout lock, its locked forecast split or the numeric range is not a verification. Nothing is compared.

A draft that was read and a verification each name the SHA-256 of the bytes the workstation read, and the panel shows them only when that matches the file you chose. A refusal names no digest. Changing a file or a setting clears the answers, and an answer that arrives after a change is dropped. This screen does not run the future-read checks above.

One experiment command runs at a time on a workstation. A draft or data file holds at most 24 MiB and a pack at most 1 MiB. Larger ones are refused before they are parsed. A verification cannot be stopped once it starts, and a large draft can take minutes. Changing a file or a setting, or closing the panel, does not stop a command either: the panel drops its answer and says that an earlier command may still be finishing, until the workstation answers a new one. If the workstation stops, the request ends at once, and the next command can start when the work ends. A read-only Tailscale session cannot use these commands.

The routes are `POST /api/v1/experiments/export`, `/inspect` and `/verify`, behind the workstation's host, origin, session and CSRF checks. Each takes one JSON object of text fields and answers in fixed words that are never cached. A spot pack's `data` field can hold a CSV's text instead of JSON: the route reads it as a CSV when it starts with `ts_ms`.
