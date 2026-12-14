# Frozen experiments

The v1 manifest is a local research document for a spot pack or a single prediction contract pack. It contains the exact canonical JSON pack and an ordered decision for every input step, including waits, refusals and settlement. It records the engine version, Python major and minor version, release dependency lock digest, fee and fill assumptions, starting cash and any disjoint spot holdout. Every experiment starts flat with no pending order.

The document identifies the original data by SHA-256. Keep that data separately. The source ledger, data files and workspace paths are unnecessary to the format. Matching hashes show consistency only. The author can also change a result and recompute every hash. Verify against local inputs before relying on a result.

## Format for developers

Use `krellbot.research.experiment_manifest.SCHEMA` for JSON Schema draft 2020-12. The Python reader also checks bounded UTF-8, unique keys, integer timestamp types, pack lint, identity, compatible models, strictly increasing time, disjoint lock boundaries and digest consistency. The reader never starts a strategy. The v1 limits are 64 MiB per document, 256 KiB per canonical pack, 100,000 spot steps and 10,000 contract observations. Individual replay engines may have tighter input limits.

Canonical bytes use Python JSON with sorted keys, compact separators, ASCII escapes and no non-finite numbers. Hash the pack and ordered sequence separately. Compute the manifest hash over the whole object excluding only `manifest_sha256`. This internal format includes the original pack content. Do not publish it directly. Use a reviewed transfer to avoid disclosing sensitive pack metadata.

## Reproducing a result

The local verifier accepts a validated manifest and the corresponding data. A spot attachment uses this exact JSON shape. Add one row per bar with complete intervals, nonnegative volume and valid OHLC bounds. Amounts use unsigned decimal strings and timestamps are integer milliseconds.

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

Use the same venue, pair and timeframe as the strategy. A spot record takes initial cash plus fee basis points, slippage basis points and a decimal slippage multiplier. This model queues the signal at the close for the next open. A contract record takes a prediction recording and the event pack's capital and risk settings. The fee model comes from the recording. Optional latency and queue assumptions are part of the scenario.

The verifier checks engine and data identities before reproducing a run. Spot uses the actual research bar loop and checks the receiving workstation's holdout lock. Contract replay uses a new temporary ledger. Each local comparison starts from the recorded initial state. A mismatch identifies the first differing zero-based step and includes the two projections. Input, version and final ledger differences are reported separately without a step index. A match means these inputs reproduced these actions. It says nothing about whether the inputs are genuine or the forecast profitable.

## Sharing safely

The portable file format is `krellbot.experiment-transfer.v1`. Import opens a draft. Opening it reads only the document, checks its format and displays the expected hashes. Importing cannot start a run, install a strategy or change an account.

* The built-in rehearsal includes the published strategy and 50 synthetic hourly bars. The importer checks both against pinned hashes. It needs no extra files. These are simulated data.
* For other experiments, select the original local JSON pack and data. Both digests must match. The transfer omits the pack's free text, source, IDs, instrument names, local paths, private notes and market data. The importer never searches the disk or downloads referenced files.
* The recipient can still see timestamps, simulated balances, actions, fees, fills, model settings and hashes. Review those before sharing. A credential, executable command or extra metadata field in an unsupported document causes rejection.

Choose verification separately to reproduce actions against local inputs. An author can fabricate a draft and recompute the hashes. A successful comparison confirms local reproducibility only.

## Checking for future reads

For a verified spot experiment, compare a historical prefix with two versions of the future. One replaces all later bars with flat synthetic prices and changed volumes. Another removes those bars. A third comparison revises just one candle. Any earlier indicator or decision change is a causal violation, even if the final cash stayed the same. A clean result means only that the selected tests found no earlier changes.

By default the boundary and corrected candle are halfway through the input, and the warm-up test removes the first tenth of the history, at least one bar. The Python diagnostic accepts a different boundary, number of removed bars or a replacement candle with the original timestamp. It requires at least three bars. Each comparison uses the original zero-based bar indices.

* **Warm-up sensitivity** compares only overlapping timestamps with ready indicators. Recursive indicators may need more history to stabilize. An empty ready window is unknown.
* **Correction effects** at the changed candle or later show historical sensitivity. The original and corrected inputs have separate hashes. No source file changes.
