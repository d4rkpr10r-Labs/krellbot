# Frozen experiments

The v1 manifest is a local research document for a spot pack or a single prediction contract pack. It contains the exact canonical JSON pack and an ordered decision for every input step, including waits, refusals and settlement. It records the engine version, Python major and minor version, release dependency lock digest, fee and fill assumptions, starting cash and any disjoint spot holdout. A spot experiment also records its timeframe, because a research run can use a timeframe other than the pack's. Every experiment starts flat with no pending order. It covers spot research runs with the next-open fill model and prediction replays. Spot plan 1.1 packs and paper runs, with their managed exits and recurring buys, are outside v1.

The document identifies the original data by SHA-256. Keep that data separately. The source ledger, data files and workspace paths are unnecessary to the format. Matching hashes show consistency only. The author can also change a result and recompute every hash. Verify against local inputs before relying on a result.

## Format for developers

Use `krellbot.research.experiment_manifest.SCHEMA` for JSON Schema draft 2020-12. The Python reader also checks bounded UTF-8 with no lone surrogates, unique keys, integer timestamp types, pack lint, identity, compatible models, strictly increasing time, disjoint lock boundaries and digest consistency. Its Decimal checks do not depend on the caller's Decimal context. Any malformed input raises `ValueError`. The reader never starts a strategy. The v1 limits are 64 MiB per document, 256 KiB per canonical pack, 100,000 spot steps and 10,000 contract observations. Individual replay engines may have tighter input limits.

Canonical bytes use Python JSON with sorted keys, compact separators, ASCII escapes and no non-finite numbers. Hash the pack and ordered sequence separately. Compute the manifest hash over the whole object excluding only `manifest_sha256`. This internal format includes the original pack content. Do not publish it directly. Use a reviewed transfer to avoid disclosing sensitive pack metadata.
