"""Each starter's example run is today's engine answer on the synthetic starter tape.

``examples()`` runs every starter the shipped catalogue lists (``list_examples``), changed only in its
buy size, over one synthetic tape through the backtest engine and the trade list Research shows
(``Backtester`` and ``round_trips``): at 5% and 10% of the balance and at the pack's own size. It keeps
only what the example shows or checks. The shipped file must equal it, so a changed engine answer, a changed
starter pack or a starter added without an example fails here before the screen can show it. After an
intended change, rewrite the file, then review the diff and the sentences in docs/offline-examples.md:

    uv run python -m tests.test_starter_run_examples_match_the_engine

Every candle is synthetic and every figure a local simulation, never market performance.
"""

import json
from copy import deepcopy
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

from krellbot.application.paper import _PAPER_TAKER_BPS, base_quote
from krellbot.backtest.engine import Backtester
from krellbot.backtest.receipt import pack_sha256
from krellbot.backtest.trades import round_trips, trade_list_to_json
from krellbot.domain.spot_fill_models import declaration
from krellbot.pack import check
from krellbot.pack.model import Candle
from krellbot.packs import catalogue
from krellbot.venues.paper import SLIPPAGE_BPS

EXAMPLE = Path(__file__).resolve().parents[1] / "frontend" / "src" / "features" / "onboarding" / "starterRuns.json"
# Every shipped starter trades Kraken SUI/USD hourly; each example keeps that market whatever the user picks.
VENUE, PAIR, TIMEFRAME = "kraken", "SUIUSD", "1h"
# The first-run wizard's simulated balance.
CASH = Decimal(1000)
# The buy sizes offered beside each pack's own, in percent of the balance.
SMALLER = (5, 10)

CENT = Decimal("0.01")
WICK = Decimal("0.05")
START_MS, HOUR_MS = 1_700_000_000_000, 3_600_000


def _steps(start: str, step: str, bars: int) -> list[Decimal]:
    return [(Decimal(start) + Decimal(step) * k).quantize(CENT) for k in range(1, bars + 1)]


def _flat(price: str, bars: int) -> list[Decimal]:
    return [Decimal(price).quantize(CENT)] * bars


# The synthetic closes, bar 0 first. Bars count from 0, as the example counts them.
CLOSES = (
    _flat("20", 32)  # 0-31: flat, long enough for every indicator to start
    + _steps("20", "0.5", 10)  # 32-41: a rise to 25
    + _flat("25", 16)  # 42-57: flat
    + _steps("25", "-0.2", 8)  # 58-65: a slow fall to 23.40
    + _flat("23.4", 4)  # 66-69: flat
    + _flat("21.4", 1)  # 70: a sharp drop
    + _steps("21.4", "0.6", 5)  # 71-75: back up to 24.40
    + _steps("24.4", "0.8", 3)  # 76-78: a spike to 26.80
    + [Decimal("25.60"), Decimal("23.40"), Decimal("23.00")]  # 79-81: a crash
    + _flat("20", 2)  # 82-83: bar 82 gaps down
)
# Volume is 100 on every bar but these, where it is 200.
LOUD = frozenset((*range(34, 41), 77, 78))
# Every bar opens at the close before it, but bar 82.
OPENS = {82: Decimal("20.20")}


def tape() -> list[Candle]:
    """The synthetic hourly candles: high and low sit 0.05 beyond the open and the close."""
    candles, previous = [], CLOSES[0]
    for index, close in enumerate(CLOSES):
        opened = OPENS.get(index, previous)
        candles.append(
            Candle(
                ts_ms=START_MS + HOUR_MS * index,
                open=opened,
                high=max(opened, close) + WICK,
                low=min(opened, close) - WICK,
                close=close,
                volume=Decimal(200 if index in LOUD else 100),
            )
        )
        previous = close
    return candles


def _run(pack: dict, candles: list[Candle], fee_bps: int) -> tuple[list[dict], str]:
    """One backtest: its round trips as exact text, and the run's final value."""
    engine = Backtester(pack, candles, starting_cash=CASH, fee_bps=fee_bps, slippage_bps=SLIPPAGE_BPS)
    records = engine.run()
    trades = round_trips(
        records,
        stop_prices=[target.stop_price for target in engine.targets],
        starting_cash=CASH,
        fee_bps=fee_bps,
        slippage_bps=SLIPPAGE_BPS,
        slippage_mult=1.0,
    )
    # The example says every buy filled and the run ends with nothing held.
    assert trades is not None and trades.open_trade is None and not trades.missed_entries
    assert records[-1].qty_after == 0
    return trade_list_to_json(trades)["trades"], format(records[-1].equity, "f")


def _trade(trip: dict, bar: dict[int, int], candles: list[Candle]) -> dict:
    """One round trip as the example tells it. A stop sale keeps its bar's open, which the screen checks."""
    sold = bar[trip["exit_ts_ms"]]
    stopped = trip["exit_kind"] == "stop"
    sell = {
        "index": sold,
        "price": trip["exit_price"],
        "stop": trip["planned_stop"] if stopped else None,
        "open": format(candles[sold].open, "f") if stopped else None,
    }
    if stopped:
        # As the example says: a stop sells at the lower of its price and the bar's open, less slippage.
        kept = 1 - Decimal(SLIPPAGE_BPS) / 10_000
        assert Decimal(sell["price"]) == min(Decimal(sell["stop"]), candles[sold].open) * kept
    return {"buy": {"index": bar[trip["entry_ts_ms"]], "price": trip["entry_price"]}, "sell": sell}


def examples() -> dict:
    """Every shipped starter at each buy size, on the synthetic tape: what the example shows."""
    candles = tape()
    bar = {candle.ts_ms: index for index, candle in enumerate(candles)}
    fee_bps = _PAPER_TAKER_BPS[VENUE]
    fills = declaration("next_open", TIMEFRAME)
    # The example's note says a candle cannot show executable size.
    assert fills["size"] == "unknown"
    base, quote = base_quote(PAIR)
    starters = []
    for entry in catalogue.list_examples():
        original = entry["pack"]
        assert original["markets"] == [{"venue": VENUE, "pair": PAIR}] and original["timeframe"] == TIMEFRAME
        own = original["risk"]["max_account_pct"]
        percents = sorted({*SMALLER, own})
        assert len(percents) == 3
        shared, sizes = None, []
        for percent in percents:
            pack = deepcopy(original)
            pack["risk"]["max_account_pct"] = percent
            assert not check(pack)
            trips, final = _run(pack, candles, fee_bps)
            trades = [_trade(trip, bar, candles) for trip in trips]
            # The example says buy size changes only the amounts: the same bars, prices and stops.
            assert shared is None or trades == shared
            shared = trades
            sizes.append(
                {
                    "percent": percent,
                    "qty": [trip["qty"] for trip in trips],
                    "net": [trip["net_pnl"] for trip in trips],
                    "final": final,
                }
            )
        # The example says each run gains once and loses once, after fees, and ends with what they leave.
        for size in sizes:
            nets = [Decimal(net) for net in size["net"]]
            assert len(nets) == 2 and min(nets) < 0 < max(nets)
            assert Decimal(size["final"]) == CASH + sum(nets)
        # A bigger share buys more, so it gains more and loses more.
        for smaller, bigger in pairwise(sizes):
            for low, high in zip(smaller["qty"], bigger["qty"]):
                assert Decimal(low) < Decimal(high)
            for low, high in zip(smaller["net"], bigger["net"]):
                assert abs(Decimal(low)) < abs(Decimal(high))
        starters.append(
            {
                "id": entry["id"],
                "pack_sha256": pack_sha256(original),
                "original_percent": own,
                "trades": shared,
                "sizes": sizes,
            }
        )
    return {
        "schema": 1,
        "venue": VENUE,
        "pair": PAIR,
        "base": base,
        "quote": quote,
        "timeframe": TIMEFRAME,
        "bar_count": len(candles),
        "starting_cash": str(CASH),
        "fee_bps": fee_bps,
        "slippage_bps": SLIPPAGE_BPS,
        "fill_model": fills["assumptions"],
        "starters": starters,
    }


def test_the_shipped_starter_examples_are_todays_engine_answers_for_every_shipped_starter():
    shipped = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    assert shipped == examples()
    assert [starter["id"] for starter in shipped["starters"]] == [entry["id"] for entry in catalogue.list_examples()]


def test_a_starter_added_or_changed_without_a_new_example_fails(monkeypatch):
    shipped = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    starters = catalogue.list_examples()

    added = deepcopy(starters[0])
    added["id"] = added["pack"]["id"] = "starter-added-later"
    monkeypatch.setattr(catalogue, "list_examples", lambda: [*deepcopy(starters), added])
    assert [starter["id"] for starter in examples()["starters"]] != [starter["id"] for starter in shipped["starters"]]

    changed = deepcopy(starters)
    changed[0]["pack"]["risk"]["stop"]["pct"] = 6
    monkeypatch.setattr(catalogue, "list_examples", lambda: deepcopy(changed))
    assert examples()["starters"][0]["pack_sha256"] != shipped["starters"][0]["pack_sha256"]


def _spelled_alike(value: object) -> bool:
    """True when a browser's JSON spells every number in ``value`` as ``json.dumps`` does."""
    if value is None or isinstance(value, (bool, str)):
        return True
    if isinstance(value, int):
        return abs(value) <= 2**53 - 1
    if isinstance(value, float):
        return not value.is_integer() and 1e-4 <= abs(value) < 1e16
    if isinstance(value, dict):
        return all(_spelled_alike(item) for item in value.values())
    if isinstance(value, list):
        return all(_spelled_alike(item) for item in value)
    return False


def test_the_chooser_can_match_every_shipped_starter_to_the_pack_its_run_used():
    # The chooser shows a run only for the pack it used, digested in the browser as pack_sha256 digests
    # it. A browser reads 6.0 as 6 and spells 1e-05 as 0.00001, so such a number in a starter would leave
    # its example unavailable there while this file still matched.
    assert not _spelled_alike({"risk": {"stop": {"pct": 6.0}}})
    assert not _spelled_alike([0.00001])
    for entry in catalogue.list_examples():
        assert _spelled_alike(entry["pack"]), entry["id"]


def test_each_example_shows_a_rule_exit_and_a_stop_and_the_figures_the_docs_quote():
    shipped = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    assert (shipped["bar_count"], shipped["fee_bps"], shipped["slippage_bps"]) == (84, 40, 5)
    by_id = {starter["id"]: starter for starter in shipped["starters"]}
    assert {key: value["original_percent"] for key, value in by_id.items()} == {
        "starter-dual-ma-crossover": 25,
        "starter-mean-reversion-band": 20,
        "starter-range-breakout": 20,
    }
    for starter in shipped["starters"]:
        assert [size["percent"] for size in starter["sizes"]] == [5, 10, starter["original_percent"]]
        exit_sale, stop_sale = (trade["sell"] for trade in starter["trades"])
        assert exit_sale["stop"] is None and stop_sale["stop"] is not None
    # Bar 82 opens at 20.20, below both stops, so each sells at that open less slippage, not at its stop.
    for key in ("starter-dual-ma-crossover", "starter-mean-reversion-band"):
        assert by_id[key]["trades"][1]["sell"]["index"] == 82
        assert Decimal(by_id[key]["trades"][1]["sell"]["price"]) == Decimal("20.20") * Decimal("0.9995")
        assert Decimal(by_id[key]["trades"][1]["sell"]["stop"]) > Decimal("20.20")
    # The breakout's stop sells on bar 80 at its own price less slippage.
    breakout = by_id["starter-range-breakout"]["trades"][1]["sell"]
    assert (breakout["index"], breakout["stop"]) == (80, "24.72411698893721075")
    assert Decimal(breakout["price"]) == Decimal(breakout["stop"]) * Decimal("0.9995")
    # As docs/offline-examples.md tells it, in USD to the cent: the same trades, bigger amounts.
    finals = {
        key: [str(Decimal(size["final"]).quantize(CENT)) for size in value["sizes"]] for key, value in by_id.items()
    }
    assert finals == {
        "starter-dual-ma-crossover": ["999.77", "999.44", "997.83"],
        "starter-mean-reversion-band": ["997.85", "995.62", "990.95"],
        "starter-range-breakout": ["1004.72", "1009.39", "1018.60"],
    }
    # The candles were made for one gain and one loss each, so the docs say the totals rank nothing.
    docs = " ".join((Path(__file__).resolve().parents[1] / "docs" / "offline-examples.md").read_text("utf-8").split())
    assert "They were made up so that each starter makes one gain and one loss" in docs
    assert "The totals do not show which starter is better." in docs


if __name__ == "__main__":
    EXAMPLE.write_text(json.dumps(examples(), indent=2) + "\n", encoding="utf-8", newline="\n")
