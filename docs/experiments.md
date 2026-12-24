# Frozen experiments

The v1 manifest is a local research document for a spot pack or a single prediction contract pack. It contains the exact canonical JSON pack and an ordered decision for every input step, including waits, refusals and settlement. It records the engine version, Python major and minor version, release dependency lock digest, fee and fill assumptions, starting cash and any disjoint spot holdout. A spot experiment also records its timeframe, because a research run can use a timeframe other than the pack's. Every experiment starts flat with no pending order. It covers spot research runs with the next-open fill model and exact replays of a saved prediction pack. These are outside v1: confirmation runs, variant replays, manual replays without a pack, spot plan 1.1 packs, and paper runs with their managed exits and recurring buys.

The holdout is the lock the run was checked against. A confirmation run scores inside its lock, so the builder refuses it when the caller passes that lock. Neither the builder nor the reader can detect a confirmation run if the lock is left out. They also cannot tell a variant replay from an exact one. Do not record either.

The document identifies the original data by SHA-256. Keep that data separately. The source ledger, data files and workspace paths are unnecessary to the format. Matching hashes show consistency only. The author can also change a result and recompute every hash. Verify against local inputs before relying on a result.

## Format for developers

Use `krellbot.research.experiment_manifest.SCHEMA` for JSON Schema draft 2020-12. The Python reader also checks bounded UTF-8 with no lone surrogates, unique keys, integer timestamp types, pack lint, identity, compatible models, strictly increasing time, disjoint lock boundaries and digest consistency. It checks in fixed Decimal settings, so the caller's Decimal context cannot change a verdict. Any malformed input raises `ValueError`. The reader never starts a strategy.

The v1 limits are 24 MiB per document, 256 KiB per canonical pack, 100,000 spot steps and 100 prediction observations. 100,000 steps is about 11 years of hourly bars. 100 observations is the prediction replay's own limit. A spot step holds at most 4 fills, a signal and its stop. A prediction step holds at most 20 fills, one for each book level the order takes, which is the replay's own book depth. Most bars have no fill. A run with fills on nearly every bar can reach the byte limit before the step limit. The reader also counts objects and arrays before it parses a document.

Each amount has one text: plain digits, no exponent and no trailing zeros, such as `0`, `4.2` or `0.00000075`. Write a `Decimal` with `amount()`. The reader refuses any other text, such as `4.20` or `7.5E-7`. The queue assumption keeps the text the replay recorded, such as `12.50`, because the replay's scenario digest covers that text.

Canonical bytes use Python JSON with sorted keys, compact separators, ASCII escapes and no non-finite numbers. Hash the pack and ordered sequence separately. Compute the manifest hash over the whole object excluding only `manifest_sha256`. This internal format includes the original pack content. Do not publish it directly. Use a reviewed transfer to avoid disclosing sensitive pack metadata.
