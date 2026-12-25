"""What a scheduled plan does on a closed bar where an indicator in its rules has no value.

``pack/evaluate`` calls such a bar warm-up and never reads the exit rule there, even mid-run: an efficiency
ratio over flat closes, or a volume-weighted average over bars without volume, has no value. The scheduled
review says what the tick then does in one sentence per kind of plan, listed once in
``frontend/src/features/paper/scheduledNoValueExamples.json``; its frontend test pins each sentence to the
review. Here each part of each sentence is proven with that plan's execution, the real offline tick, journal,
stop and paper wallet.
"""

import json
import re
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot.data.cache import cache_path, write_cache
from krellbot.pack.lint import check_document
from krellbot.pack.model import Candle
from tests import test_entry_size_preview_matches_tick_sizing as fixture
from tests import test_recurring_spot_orders as recurring

pytestmark = pytest.mark.usefixtures("fresh_keyring")
EXAMPLES = Path(__file__).resolve().parents[1] / "frontend" / "src" / "features" / "paper"
PLANS = {row["id"]: row for row in json.loads((EXAMPLES / "scheduledNoValueExamples.json").read_text("utf-8"))["plans"]}
SENTENCE = re.compile(
    r"On a closed bar where an indicator in the rules has no value, (.+) and the exit rule cannot sell; "
    r"(.+) can still sell\."
)


def trend_plan():
    """The market example: buys while the close is over 9; its exit holds on a low under 9 or a ratio over 2."""
    pack = recurring.plan()
    pack["indicators"] = {"trend": {"fn": "efficiency_ratio", "src": "close", "len": 2}}
    pack["entry"] = ["close", ">", 9]
    pack["exit"] = {"any": [["low", "<", 9], ["trend", ">", 2]]}
    pack["risk"]["stop"] = {"type": "pct", "pct": 50}
    pack["execution"] = PLANS["market"]["execution"]
    assert check_document(pack) == []
    return pack


def volume_plan(name, stop=50):
    """The example's execution, on rules whose average has no value over two bars without volume."""
    pack = recurring.plan()
    pack["indicators"] = {"v": {"fn": "vwma", "src": "close", "len": 2}}
    pack["entry"] = ["close", ">", 9]
    pack["exit"] = {"any": [["low", "<", 9], ["v", ">", 1000]]}
    pack["risk"]["stop"] = {"type": "pct", "pct": stop}
    pack["execution"] = PLANS[name]["execution"]
    assert check_document(pack) == []
    return pack


def step(home, monkeypatch, *bars):
    """Tick over (low, close[, volume]) bars whose open and high are the close; return the paper wallet after it."""
    candles = [
        Candle(
            fixture.T0_MS + i * fixture.HOUR_MS,
            Decimal(bar[1]),
            Decimal(bar[1]),
            Decimal(bar[0]),
            Decimal(bar[1]),
            bar[2] if len(bar) > 2 else 100,
        )
        for i, bar in enumerate(bars)
    ]
    write_cache(home, "kraken", "SUIUSD", "1h", candles)
    path = cache_path(home, "kraken", "SUIUSD", "1h")
    fixture._real_tick(home, "kraken", path, monkeypatch, now=fixture.NOW_S + (len(bars) - 1) * 3600)
    return fixture._wallet(home, "kraken")


def walk(home, monkeypatch, pack, bars):
    """Arm the plan, then tick once per closed bar. Returns the wallet and installment receipt after each."""
    recurring.arm(home, pack)
    seen = []
    for count in range(1, len(bars) + 1):
        wallet = step(home, monkeypatch, *bars[:count])
        seen.append((wallet, fixture._tick_records(home)[-1]["detail"]))
    return seen


def held(wallet):
    return Decimal(wallet["balances"].get("SUI", "0"))


def stop_price(wallet):
    (stop,) = wallet["open_orders"]
    return Decimal(stop["stop_price"])


RISING = [("10", "10"), ("10.5", "10.5"), ("11", "11")]  # Bar 2 has a ratio and buys.
# Bar 1 has an average and buys at 11 (or places a limit at 10); bar 2 has none of its own volume but still an
# average. A third bar without volume has none.
QUIET = [("11", "11"), ("11", "11"), ("11", "11", 0)]


def test_each_sentence_names_exactly_what_its_plan_has():
    for name, row in PLANS.items():
        execution = row["execution"]
        holds, sellers = SENTENCE.fullmatch(row["sentence"]).groups()
        resting = any(entry["time_in_force"] != "ioc" for entry in execution["entries"])
        trail = "trailing_stop_bps" in execution
        assert holds.split(", ") == [
            "no buy is placed",
            *(["a waiting limit is cancelled"] if resting else []),
            "the stop rises only by its trail" if trail else "the stop is not raised",
        ], name
        assert re.split(r", | and ", sellers) == [
            "the stop",
            *(["profit sales"] if "take_profits" in execution else []),
            *(["the time exit"] if "time_exit_bars" in execution else []),
        ], name


def test_a_bar_without_an_indicator_value_places_no_buy_and_its_exit_rule_cannot_sell(home, monkeypatch):
    """No buy is placed and the exit rule cannot sell; the stop can still sell."""
    recurring.arm(home, trend_plan())
    for count in range(1, 4):
        wallet = step(home, monkeypatch, *RISING[:count])
    bought = held(wallet)
    assert bought > 0 and [fill["side"] for fill in wallet["recent_fills"]] == ["buy"]
    assert stop_price(wallet) == Decimal("5.50")
    # Closes 11, 11, 11: no ratio. Bar 4 closes over 9; its low of 8.5 meets the exit rule.
    step(home, monkeypatch, *RISING, ("11", "11"))
    wallet = step(home, monkeypatch, *RISING, ("11", "11"), ("8.5", "11"))
    assert held(wallet) == bought  # Neither bought nor sold.
    assert [fill["side"] for fill in wallet["recent_fills"]] == ["buy"]
    detail = fixture._tick_records(home)[-1]["detail"]
    assert detail["reason"] == "warmup"  # The exit rule went unread.
    assert (detail["installment"]["outcome"], detail["installment"]["reason"]) == ("skipped", "warmup")
    # The stop still sells on such a bar.
    wallet = step(home, monkeypatch, *RISING, ("11", "11"), ("8.5", "11"), ("5", "11"))
    assert held(wallet) == 0 and [fill["side"] for fill in wallet["recent_fills"]] == ["buy", "sell"]
    assert not wallet["open_orders"]


def test_the_same_low_sells_by_the_exit_rule_once_the_ratio_has_a_value(home, monkeypatch):
    recurring.arm(home, trend_plan())
    for count in range(1, 4):
        step(home, monkeypatch, *RISING[:count])
    step(home, monkeypatch, *RISING, ("11.2", "11.2"))
    # Closes 11, 11.2, 11: a ratio of 0. The 8.5 low meets the exit rule, which sells everything.
    wallet = step(home, monkeypatch, *RISING, ("11.2", "11.2"), ("8.5", "11"))
    assert held(wallet) == 0 and [fill["side"] for fill in wallet["recent_fills"]] == ["buy", "sell"]


@pytest.mark.parametrize(("volume", "stop"), [(100, "7.00"), (0, "5.50")])
def test_a_bar_without_an_indicator_value_does_not_raise_the_stop(home, monkeypatch, volume, stop):
    """The stop is not raised: 50% under the close of 14 with an average, still 50% under the 11 buy without."""
    seen = walk(home, monkeypatch, volume_plan("market"), QUIET + [("14", "14", volume)])
    assert stop_price(seen[1][0]) == Decimal("5.50")
    assert seen[-1][1]["reason"] == ("entry" if volume else "warmup")
    assert stop_price(seen[-1][0]) == Decimal(stop)


@pytest.mark.parametrize(("volume", "stop"), [(100, "13.30"), (0, "11.20")])
def test_a_bar_without_an_indicator_value_raises_the_stop_only_by_its_trail(home, monkeypatch, volume, stop):
    """The stop rises only by its trail: 20% under the high of 14, not 5% under the close of 14."""
    seen = walk(home, monkeypatch, volume_plan("trail", stop=5), QUIET + [("14", "14", volume)])
    assert stop_price(seen[1][0]) == Decimal("10.45")
    assert stop_price(seen[-1][0]) == Decimal(stop)


@pytest.mark.parametrize("name", ["gtc", "gtd"])
@pytest.mark.parametrize("volume", [100, 0])
def test_a_bar_without_an_indicator_value_cancels_a_waiting_limit(home, monkeypatch, name, volume):
    """A waiting limit is cancelled; with an average on that bar it keeps waiting."""
    seen = walk(home, monkeypatch, volume_plan(name), QUIET + [("11", "11", volume)])
    assert [detail["installment"]["limit"]["state"] for _wallet, detail in seen[1:3]] == ["waiting", "waiting"]
    last = seen[-1][1]["installment"]
    assert (last["reason"], last["limit"]["state"]) == (
        ("limit_waiting", "waiting") if volume else ("warmup", "cancelled")
    )
    assert not seen[-1][0]["recent_fills"]


def test_profit_sales_still_sell_on_a_bar_without_an_indicator_value(home, monkeypatch):
    seen = walk(home, monkeypatch, volume_plan("profit"), QUIET + [("11.6", "11.6", 0)])
    wallet, detail = seen[-1]
    assert detail["installment"]["reason"] == "take_profit" and held(wallet) == 0
    assert [(fill["side"], fill["price"]) for fill in wallet["recent_fills"]] == [("buy", "11.00"), ("sell", "11.59")]


def test_the_time_exit_still_sells_on_a_bar_without_an_indicator_value(home, monkeypatch):
    seen = walk(home, monkeypatch, volume_plan("time"), QUIET + [("11", "11", 0)])
    wallet, detail = seen[-1]
    assert (detail["reason"], detail["installment"]["reason"]) == ("warmup", "time_exit")
    assert held(wallet) == 0 and [fill["side"] for fill in wallet["recent_fills"]] == ["buy", "sell"]
