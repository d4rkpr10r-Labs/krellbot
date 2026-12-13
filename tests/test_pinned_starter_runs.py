"""Rebuild the local teaching runs from the complete educational catalogue."""

import json
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

from krellbot.application.paper import _PAPER_TAKER_BPS
from krellbot.application.paper_replay_compare import ReplayInputs
from krellbot.application.spot_variants import stop_variant
from krellbot.backtest.engine import Backtester
from krellbot.backtest.receipt import pack_sha256
from krellbot.data.cache import parse_csv_with_counts, sha256_bytes
from krellbot.pack import check
from krellbot.packs.catalogue import list_examples

TESTS = Path(__file__).resolve().parent
EXAMPLE = TESTS.parent / "frontend/src/features/onboarding/starterRuns.json"


def tape():
    # Preserve the J11 crossover and add a high-volume rise and reversal for the breakout starter.
    source = TESTS / "fixtures/candles/kraken_SUIUSD_1h_ma_cross_synthetic.csv"
    rows = source.read_text(encoding="utf-8").strip().splitlines()
    last = int(rows[-1].split(",")[0])
    for n, (price, volume) in enumerate(((31, 230), (32, 230), (34, 230), (29, 120), (28, 120)), start=1):
        rows.append(f"{last + 3600000 * n},{price},{price}.01,{price - 1}.99,{price},{volume}")
    return ("\n".join(rows) + "\n").encode()


def simulations():
    raw = tape()
    source = parse_csv_with_counts(raw)
    assert not source.dropped_at
    candles = list(source.candles)
    reports = []
    for entry in list_examples():
        original = entry["pack"]
        assert not check(original) and original["markets"] == [{"pair": "SUIUSD", "venue": "kraken"}]
        assert original["timeframe"] == "1h"
        versions = []
        for pct in (5, 10, original["risk"]["max_account_pct"]):
            pack = deepcopy(original)
            pack["risk"]["max_account_pct"] = pct
            assert not check(pack)
            targets = Backtester(pack, candles).prepare_targets()
            first = next(i for i, t in enumerate(targets) if t.reason == "entry")
            replay = ReplayInputs(
                "kraken",
                "SUIUSD",
                pack,
                pack_sha256(pack),
                sha256_bytes(raw),
                candles,
                0,
                Decimal(1000),
                _PAPER_TAKER_BPS["kraken"],
            )
            trial = stop_variant(replay, "static_v1", selected_ms=candles[first + 1].ts_ms)
            assert trial["selected"]["fills"][0]["kind"] == "buy"
            versions.append({"allocation": pct, "entry": first, "trial": trial})
        reports.append({"pack": original, "versions": versions})
    return reports


def test_all_starters_have_an_original_and_two_independently_reproduced_smaller_orders():
    stored = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    assert stored == simulations()
    assert [r["pack"]["id"] for r in stored] == [e["id"] for e in list_examples()]
    for row in stored:
        versions = row["versions"]
        assert len({v["trial"]["scenario_sha256"] for v in versions}) == 3
        assert len({v["trial"]["data_manifest_sha256"] for v in versions}) == 1
        assert versions[-1]["trial"]["pack_sha256"] == pack_sha256(row["pack"])
        quantities = [Decimal(v["trial"]["selected"]["fills"][0]["qty"]) for v in versions]
        assert 0 < quantities[0] < quantities[1] < quantities[2]


if __name__ == "__main__":
    EXAMPLE.write_text(json.dumps(simulations(), indent=2) + "\n", encoding="utf-8")
