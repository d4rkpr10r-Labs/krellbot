"""Reproduce every guided ETH stop from the same simulated inputs as the comparison."""

import json
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

from krellbot.application.paper import _PAPER_TAKER_BPS
from krellbot.application.paper_replay_compare import ReplayInputs
from krellbot.application.spot_variants import stop_variant
from krellbot.backtest.receipt import pack_sha256
from krellbot.pack import check
from tests.test_paper_vs_replay_attribution import ETH_BREAKOUT, J10_BARS, J10_ROWS, _candles, _store_dataset, _tree

EXAMPLE = Path(__file__).resolve().parents[1] / "frontend/src/features/onboarding/ethStopExample.json"


def example(scratch):
    candles = _candles(J10_ROWS)
    source_hash = _store_dataset(scratch, J10_ROWS)
    scenarios = []
    for width in (1, 2, 4, 7):
        pack = deepcopy(ETH_BREAKOUT)
        pack["risk"]["stop"]["mult"] = width
        assert not check(pack)
        replay = ReplayInputs(
            "coinbase",
            "ETH-USD",
            pack,
            pack_sha256(pack),
            source_hash,
            candles,
            0,
            Decimal(1000),
            _PAPER_TAKER_BPS["coinbase"],
        )
        scenarios.append(
            {
                "pack": pack,
                "fixed": stop_variant(replay, "static_v1", selected_ms=J10_BARS[10]),
                "ratchet": stop_variant(replay, "ratcheted_v1", selected_ms=J10_BARS[10]),
            }
        )
    return {
        "schema": 1,
        "bars": [{"barTs": c.ts_ms, "close": str(c.close), "low": str(c.low), "open": str(c.open)} for c in candles],
        "scenarios": scenarios,
    }


def test_guided_spot_matches_all_stop_variants_and_does_not_touch_the_user_home(home, tmp_path_factory):
    before = _tree(home)
    pinned = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    assert pinned == example(tmp_path_factory.mktemp("guided-spot"))
    default = pinned["scenarios"][1]
    assert default["pack"] == ETH_BREAKOUT
    assert default["fixed"]["selected"]["position_after"] == "long"
    assert default["ratchet"]["selected"]["position_after"] == "flat"
    assert [default[k]["first_stop"]["index"] for k in ("fixed", "ratchet")] == [11, 10]
    for scenario in pinned["scenarios"]:
        assert scenario["fixed"]["scenario_sha256"] != scenario["ratchet"]["scenario_sha256"]
    assert _tree(home) == before


if __name__ == "__main__":
    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as isolated:
        EXAMPLE.write_text(json.dumps(example(Path(isolated)), indent=2) + "\n", encoding="utf-8")
