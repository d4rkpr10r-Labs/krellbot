"""Workspace's ETH stop example is today's engine answer for the synthetic J10 ETH day.

``example()`` steps both versioned stop rules over the 24 synthetic J10 ETH-USD candles and the
breakout pack at each offered ATR distance, through ``stop_variant``, the call behind Run → Rerun the
other rule. It keeps only what the example shows. The shipped file must equal it, so a changed engine
answer fails here before the screen can show it. After an intended engine change, rewrite the file:

    uv run python -m tests.test_eth_stop_example_matches_the_engine

Every candle is synthetic fixture data and every figure a local simulation, never market performance.
"""

import json
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

from krellbot.application.paper import _PAPER_TAKER_BPS
from krellbot.application.paper_replay_compare import ReplayInputs
from krellbot.application.spot_variants import stop_variant
from krellbot.backtest.engine import STOP_MODELS
from krellbot.backtest.receipt import pack_sha256
from krellbot.pack import check
from tests.test_paper_vs_replay_attribution import ETH_BREAKOUT, J10_BARS, J10_ROWS, _candles, _store_dataset, _tree

EXAMPLE = Path(__file__).resolve().parents[1] / "frontend" / "src" / "features" / "onboarding" / "ethStopExample.json"
# The ATR multiples the example offers. The pack's own is the original.
DISTANCES = (1, 2, 4, 7)
# The comparison's first different decision on the J10 ETH day, counted from 0 as Why different? counts.
BAR = 10
# The J10 paper fixture's cash, at Coinbase's paper taker fee.
CASH = Decimal(1000)


def _shown(answer: dict) -> dict:
    """One rule at one distance: its stop at the bar's open, the bar's close, and its first stop sale."""
    selected, first = answer["selected"], answer["first_stop"]
    return {
        "stop": selected["stop_before"],
        "position": selected["position_after"],
        "queued": selected["queued"],
        "first_stop": {"index": first["index"], "trigger": first["trigger"], "price": first["price"]},
    }


def example(scratch: Path) -> dict:
    """Both stop rules at every distance, on a dataset stored under ``scratch``: what the example shows."""
    candles = _candles(J10_ROWS)
    digest = _store_dataset(scratch, J10_ROWS)
    runs = {}
    for atr in DISTANCES:
        pack = deepcopy(ETH_BREAKOUT)
        pack["risk"]["stop"]["mult"] = atr
        assert not check(pack)
        replay = ReplayInputs(
            "coinbase", "ETH-USD", pack, pack_sha256(pack), digest, candles, 0, CASH, _PAPER_TAKER_BPS["coinbase"]
        )
        runs[atr] = {rule: stop_variant(replay, rule, selected_ms=J10_BARS[BAR]) for rule in STOP_MODELS}
    answers = [answer for rules in runs.values() for answer in rules.values()]
    first = answers[0]
    # Shown once, so the same in all eight answers.
    shared = ("venue", "pair", "bar_count", "starting_cash", "fee_bps", "slippage_bps", "fill_model")
    assert all({key: a[key] for key in shared} == {key: first[key] for key in shared} for a in answers)
    # The example's note says a candle cannot show executable size.
    assert first["fill_model"]["size"] == "unknown"
    assert all(rules[r]["stop_model"] == runs[DISTANCES[0]][r]["stop_model"] for rules in runs.values() for r in rules)
    # The example says both rules hold ETH at the bar's open and its close meets the exit rule.
    assert all(a["selected"]["index"] == BAR for a in answers)
    assert all(a["selected"]["position_before"] == "long" and a["selected"]["signal"] == "exit" for a in answers)
    return {
        "schema": 1,
        "venue": first["venue"],
        "pair": first["pair"],
        "timeframe": first["fill_model"]["timeframe"],
        "bar_count": first["bar_count"],
        "starting_cash": first["starting_cash"],
        "fee_bps": first["fee_bps"],
        "slippage_bps": first["slippage_bps"],
        "fill_model": first["fill_model"]["assumptions"],
        "stop_models": {rule: answer["stop_model"]["assumptions"] for rule, answer in runs[DISTANCES[0]].items()},
        "bar": BAR,
        # The synthetic inputs the example names: the close before the bar, the bar's open and low, the next open.
        "candles": {
            str(BAR - 1): {"close": str(candles[BAR - 1].close)},
            str(BAR): {"open": str(candles[BAR].open), "low": str(candles[BAR].low)},
            str(BAR + 1): {"open": str(candles[BAR + 1].open)},
        },
        "original_atr": ETH_BREAKOUT["risk"]["stop"]["mult"],
        "distances": [{"atr": atr, **{rule: _shown(a) for rule, a in rules.items()}} for atr, rules in runs.items()],
    }


def test_the_shipped_eth_stop_example_is_todays_engine_answer_and_leaves_the_home_alone(home, tmp_path_factory):
    before = _tree(home)
    shipped = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    assert shipped == example(tmp_path_factory.mktemp("eth-stop-example"))
    assert _tree(home) == before


def test_the_example_keeps_the_comparisons_divergence_and_a_wide_stop_that_holds_through_bar_10():
    shipped = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    assert shipped["original_atr"] == 2 and [d["atr"] for d in shipped["distances"]] == list(DISTANCES)
    by_atr = {d["atr"]: d for d in shipped["distances"]}
    # As docs/paper-comparison.md tells it: the ratcheted stop sells at bar 10's gap open, the static one on bar 11.
    assert by_atr[2]["ratcheted_v1"] == {
        "stop": "3403.11301269531268",
        "position": "flat",
        "queued": None,
        "first_stop": {"index": 10, "trigger": "3403.11301269531268", "price": "3059.9892400"},
    }
    assert by_atr[2]["static_v1"]["position"] == "long" and by_atr[2]["static_v1"]["queued"] == "exit"
    assert by_atr[2]["static_v1"]["first_stop"] == {
        "index": 11,
        "trigger": "2963.885000000000210",
        "price": "2652.4031350",
    }
    # Seven ATR holds the ratcheted stop through bar 10's low; both rules then sell at bar 11's open.
    assert [by_atr[7][rule]["first_stop"]["index"] for rule in ("static_v1", "ratcheted_v1")] == [11, 11]
    assert by_atr[7]["ratcheted_v1"]["position"] == "long"


if __name__ == "__main__":
    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as isolated:
        EXAMPLE.write_text(json.dumps(example(Path(isolated)), indent=2) + "\n", encoding="utf-8", newline="\n")
