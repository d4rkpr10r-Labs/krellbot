# C-11 · Native history preflight

This check stages two public synthetic Polymarket A order books locally. The counterpart comparison remains unqualified pending native ingestion and history verification.

## Optional offline check

Run at the checkout root with Python 3.12, PyArrow 23.0.1 and the [public fixture from #1129](https://github.com/d4rkpr10r-Labs/krellbot/blob/c1eabaa6fd728c909e27fef17dcbcddc2a9973f8/tests/fixtures/study-case-inputs.json) available locally. Use a new private directory outside all repositories and data roots. Never stage directly into a service.

```bash
set -euo pipefail
umask 077
work=$(mktemp -d)
source_ref=c1eabaa6fd728c909e27fef17dcbcddc2a9973f8:tests/fixtures/study-case-inputs.json
adapter=docs/n1/measurements/homerun_input.py
git show "$source_ref" | python "$adapter" prepare "$work/books"
git show "$source_ref" | python "$adapter" check "$work/books"
```

The [adapter](homerun_input.py) checks the fixture digest before parsing and reads back only locally generated Parquet. It preserves both outcomes, two observations per token two seconds apart, UTC microseconds, prices and sizes. Unobserved fields stay null. The check confirmed two files of two rows and 13 columns each. Changed source, wrong input, existing destination, linked file, extra file and swapped token bytes all failed. Discard incomplete staging directories.

## Evidence still required

**Homerun** at `6cb8ea56` documents [local Parquet inputs](https://github.com/braedonsaunders/homerun/blob/6cb8ea5614e7a1b6f4c692a5b17436e888904092/backend/services/external_data/parquet_schema.py#L1-L73), [rescan](https://github.com/braedonsaunders/homerun/blob/6cb8ea5614e7a1b6f4c692a5b17436e888904092/backend/api/routes_providers.py#L1107-L1132) and a [dataset-backed run](https://github.com/braedonsaunders/homerun/blob/6cb8ea5614e7a1b6f4c692a5b17436e888904092/backend/api/routes_backtest.py#L107-L155). Native ingestion and a saved run still need verification. The [runner](https://github.com/braedonsaunders/homerun/blob/6cb8ea5614e7a1b6f4c692a5b17436e888904092/backend/services/strategy_backtester.py#L5827-L5830) leaves [gas at 0.005 USD per fill](https://github.com/braedonsaunders/homerun/blob/6cb8ea5614e7a1b6f4c692a5b17436e888904092/backend/services/backtest/matching_engine.py#L200-L214) and [uses the default taker curve](https://github.com/braedonsaunders/homerun/blob/6cb8ea5614e7a1b6f4c692a5b17436e888904092/backend/services/backtest/matching_engine.py#L259-L271) with [rate 0.07](https://github.com/braedonsaunders/homerun/blob/6cb8ea5614e7a1b6f4c692a5b17436e888904092/backend/utils/kelly.py#L79-L129). The synthetic input uses 0.05 and pUSD. Require a lawful native run matching fees and denomination, then reopen ordinary history and verify contract, limit, side, quantity, later ask and depth, fill, fee, cash and open settlement. Withhold Form B until Form A qualifies.

**Freqtrade 2026.11** uses a [restricted trade projection](https://github.com/freqtrade/freqtrade/blob/5defb92b6064de80c19c197f7d7668015118f4ba/freqtrade/data/btanalysis/bt_fileutils.py#L587-L596). Its [columns](https://github.com/freqtrade/freqtrade/blob/5defb92b6064de80c19c197f7d7668015118f4ba/freqtrade/data/btanalysis/bt_fileutils.py#L29-L58) preserve rates but omit entry fee amount and currency. [FreqUI history](https://github.com/freqtrade/frequi/blob/d643e054a815bc329bb5167ba00bbe1a2ab4ff0f/src/stores/ftbot.ts#L1280-L1300) adds trading mode without restoring [those detail fields](https://github.com/freqtrade/frequi/blob/d643e054a815bc329bb5167ba00bbe1a2ab4ff0f/src/components/ftbot/TradeDetail.vue#L87-L97). Verify the exact amount and unit in normal history before proceeding. A fee percentage alone is insufficient.

**Bot for Kalshi** still needs a native open-position history with displayed size, quantity, execution costs and cash. The [public example](https://www.botforkalshi.com/blog/backtest-kalshi-strategy) cannot establish that capability. Keep all pairings unqualified until independent review of both forms in each product.
