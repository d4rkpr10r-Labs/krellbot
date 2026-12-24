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

An event run takes a prediction recording and the event pack. It runs main's exact replay in a new temporary ledger. An optional queue assumption is part of the scenario. The fee model comes from the recording. Each step records the decision, the fills it made, cash, fees, and the position's quantity and payout.

Both run in the reader's fixed Decimal settings, so the caller's settings cannot change a result. Nothing is written to the home. No run, arm, order or receipt is restored. No network is used.

`verify` checks the document first. A tampered document raises `ValueError`. Then it compares the engine and the attachment's SHA-256. Either difference is a mismatch with no step. For a spot run it then checks the receiving home's holdout lock as a research run would, keyed by the pack's id, the venue, the pair and the pack's timeframe. A copy of a pack under another id is a different key, so a lock on the original does not refuse it. A run that overlaps the lock is refused before anything runs. The document's holdout counts as declared bounds, so a different local lock for the same key also refuses. A refusal gives the code and no step or result.

Otherwise `verify` reruns the experiment. It compares the rerun's input identity first: provider, market, timeframe and SHA-256. Then it compares the costs, then the starting state. Each of these differences is a mismatch with no step. Then it reports the first step that differs: its zero-based index, the group that differs and both steps. Groups are checked in this order: time, decision, fill, fees, settlement, quantity, cash. A step that only one side has is group `count`, with `None` for the side that lacks it. The input's step count and first and last times are not compared before the steps. The reader already ties them to the document's steps, so an added, removed or retimed step is reported at its own index. A final ledger difference comes last, with no step. A match means these inputs reproduced these steps. It does not show that the inputs are genuine or that the strategy profits.

A spot attachment holds at most 100,000 bars. Before a strategy runs, the verifier also bounds its work: the bars times a weight for each bar, indicator window and condition leaf. The limit admits 100,000 hourly bars with four indicators at lint's longest window. An event recording holds at most 2 MiB, as the replay route allows. Pack lint is not bounded. It runs before these bounds and checks the pack and every variant of a declared sweep, up to 64 variants. `record` and `verify` each lint a spot pack twice: once on the way in, and once when they seal the run's own document. A pack near the 256 KiB limit that declares a 64-variant sweep can take minutes to check. Check a document from someone you do not trust where you can stop the check. A spot run whose entry stop falls below zero cannot be written in v1. A receiving home with no lock cannot contradict the sender's holdout. That holdout stays evidence and grants no local permission.

## Sharing safely

`krellbot.application.experiment_transfer` turns a sealed experiment into a draft and back. It is a library: no route, screen or command calls it yet. The draft format is `krellbot.experiment-transfer.v1`.

`export` writes the draft as canonical bytes. A draft is the experiment without its pack, its provider and market names and its input data. Only their SHA-256 digests link the draft to them. The pack's id, label, author, notes, forecast source and any other text stay behind. So do the candles or the recording, with its source label. One exception travels whole: the built-in rehearsal pack and its 50 synthetic hourly bars, when both match the digests pinned in the module. These are simulated data, not market data.

A recipient still sees the rest: the engine version, Python version and dependency lock digest, the spot timeframe, the step count and first and last times, the costs, the starting cash, any holdout bounds and lock digest, and each step's time, codes, stop, limit and requested amounts, fills, cash, fees, quantity and payout. It also sees the pack, input, sequence, ledger and manifest digests. An event's fee model names its provider's fee schedule. A draft is not anonymous. A digest can identify a public pack or dataset, and prices with their times can identify the market. Review all of this before sharing. Step codes follow the manifest: lowercase letters, digits and underscores, starting with a letter. A code cannot hold a space, a capital letter, a slash or a dot.

`inspect` reads an untrusted draft. It returns the kind, the step count, both digests and whether the draft carries the rehearsal. It measures the bytes before it parses them: at most 24 MiB, the manifest's limit on objects and arrays, and six levels of nesting outside strings. It then reads UTF-8 JSON with unique keys. A draft holds no fractions, exponents or non-finite numbers. The parser refuses an integer longer than 15 digits before it converts it, whatever the interpreter's own integer limit. A large draft still takes time and memory to parse and check. Check a draft from someone you do not trust where you can stop the check. An unknown field, a step out of order or a changed digest is refused. Any malformed draft raises `ValueError` with fixed words. Reading a draft never runs a strategy, reads a path, writes to a home, uses the network or arms anything.

`attach` rebuilds the original experiment from the original pack and input data. A draft that carries the rehearsal takes neither. Both digests must match. The result must then pass every check of the manifest reader, including the manifest's own digest, so a changed setting is refused. The importer never searches the disk or downloads anything. Attaching lints the pack, as the reader does, and that lint is not bounded.

Verify separately with `verify`. It meets the receiving home's holdout lock, as above. An author can fabricate a draft and recompute its digests. A match shows only that these local inputs reproduce these steps.
