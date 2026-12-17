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

Version 1 records, validates and verifies experiments with the same decimal
settings on every workstation. The initial context uses 28 significant
digits and rounds ties to even. A caller's rounding or error settings
cannot change the result. Older documents keep their stored values. If a
previous calculation used different settings and the amounts differ,
verification still identifies the first difference. See [ADR 1165](adr/1165-experiment-decimal-context.md).

## A sealed event on the receiving workstation

A prediction experiment uses the receiving workstation's forecast holdout.
This includes withheld sibling markets and family links from both the
original and current risk policies. Inspecting a draft remains possible.
Creating or verifying it, replaying a previously saved recording and
rerunning a selected decision all require eligible local evidence.
If a new split covers a result while the simulation is running, the
workstation withholds the result. A damaged seal also blocks release.
Check the local forecast split and family policy before retrying.
Revealing the test sample is a separate permanent decision.

See [ADR 0822](adr/0822-event-replay-holdouts.md).

## Reusing a Research CSV

In **Portable experiments**, choose **Spot strategy** and set **Spot data format** to **Research CSV**. Attach the original JSON strategy and candle file. Enter the exact venue and pair from the pack, for example `kraken` and `SUIUSD`. Check them against your data source. The file contains prices and times only. The interval comes from the pack.

Use the exact header `ts_ms,open,high,low,close,volume`, integer millisecond timestamps and unsigned decimal amounts. Use consistent LF or CRLF line endings and no byte order mark. Blank rows, reordered or missing bars, quoted values, extra columns and formulas invalidate the file. The verifier also accepts small values written by the cache as `1E-8` and converts them to `0.00000001`.

Creating a new experiment uses the whole file, next-open fills, your chosen starting cash, fees and slippage, and a slippage multiplier of one. A previous job's window and settings are never inferred. To verify an imported draft, choose the same format after **Inspect draft** and attach the matching local inputs. Verification applies the draft's settings and the receiving workstation's holdout.

The input hash identifies the equivalent v1 JSON candles, market and interval. Changing line endings leaves it unchanged. Changing decimal precision can change it. The cache's raw CSV digest remains separate. Keep the original files for verification and the check for future reads.

## Sharing safely

The portable file format is `krellbot.experiment-transfer.v1`. Import opens a draft. Opening it reads only the document, checks its format and displays the expected hashes. Importing cannot start a run, install a strategy or change an account.

* The built-in rehearsal includes the published strategy and 50 synthetic hourly bars. The importer checks both against pinned hashes. It needs no extra files. These are simulated data.
* For other experiments, select the original local JSON pack and matching data. Both digests must match. The transfer omits the pack's free text, source, IDs, instrument names, local paths, private notes and market data. The importer never searches the disk or downloads referenced files.
* The recipient can still see timestamps, simulated balances, actions, fees, fills, model settings and hashes. Review those before sharing. A credential, executable command or extra metadata field in an unsupported document causes rejection.

Choose verification separately to reproduce actions against local inputs. An author can fabricate a draft and recompute the hashes. A successful comparison confirms local reproducibility only.

## Checking for future reads

For a verified spot experiment, compare a historical prefix with two versions of the future. One replaces all later bars with flat synthetic prices and changed volumes. Another removes those bars. A third comparison revises just one candle. Any earlier indicator or decision change is a causal violation, even if the final cash stayed the same. A clean result means only that the selected tests found no earlier changes.

By default the boundary and corrected candle are halfway through the input, and the warm-up test removes the first tenth of the history, at least one bar. The Python diagnostic accepts a different boundary, number of removed bars or a replacement candle with the original timestamp. It requires at least three bars. Each comparison uses the original zero-based bar indices.

* **Warm-up sensitivity** compares only overlapping timestamps with ready indicators. Recursive indicators may need more history to stabilize. An empty ready window is unknown.
* **Correction effects** at the changed candle or later show historical sensitivity. The original and corrected inputs have separate hashes. No source file changes.

## Workstation steps

Open **Research** and expand **Portable experiments**. The default source is a synthetic rehearsal with 10,000 simulated starting cash, a 40 basis point fee and 5 basis points of slippage at the next open.

1. Choose **Create experiment**. To use local data, select Spot strategy or Prediction pack first and attach your files. Spot takes the candle JSON above or a complete Research CSV. Prediction uses a recorded book and the pack's own risk caps. The default contract execution uses observed liquidity without an additional queue.
2. Check the disclosures and both hashes. **Download experiment** saves the portable draft. The two original attachments stay local unless this is the pinned synthetic pair.
3. On the receiving workstation select **Experiment file** and **Inspect draft**. Inspection does not run a strategy. Supply the original JSON pack and input if requested.
4. Choose **Verify experiment**. The first difference uses one-based step numbers in the panel. Inspect the draft and local projections side by side. A version, data or ledger mismatch may have no particular step. A holdout refusal or incomplete evidence leaves the experiment unverifiable.
5. For spot, **Check for future reads** verifies the experiment before running the default suffix, correction and warm-up checks.

These local commands require a workstation session and CSRF token. One experiment command can run at a time. File limits are 256 KiB for a pack and 64 MiB each for market data and a transfer, with a 144 MiB total request bound. Larger recorded books can use the separate streaming replay view.

### Refusals in a prediction experiment

The draft preserves the exact decision when a recorded observation lacks
a book or a resting limit is invalid under a later price grid. A missing
book may occur before or after the first decision. The receiving workstation
needs the original pack and recording to verify the sequence. A reader
that predates these refusal codes can reject the draft. Keep the original
inputs and use a reader that recognizes the codes.
