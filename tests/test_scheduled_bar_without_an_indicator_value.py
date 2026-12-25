"""A scheduled plan's exit rule is read only on bars where every indicator in its rules has a value.

``pack/evaluate`` calls any other bar warm-up and never reads the exit rule there, even mid-run: an
efficiency ratio over flat closes has no value. The scheduled review
(``frontend/src/features/paper/scheduledSummary.ts``) says so in one sentence, which this test finds in
that source and proves with the real offline tick, journal, stop and paper wallet.
"""

import re
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot.data.cache import cache_path, write_cache
from krellbot.pack.model import Candle
from tests import test_entry_size_preview_matches_tick_sizing as fixture
from tests import test_recurring_spot_orders as recurring

pytestmark = pytest.mark.usefixtures("fresh_keyring")
SUMMARY = Path(__file__).resolve().parents[1] / "frontend" / "src" / "features" / "paper" / "scheduledSummary.ts"
SENTENCE = (
    "On a closed bar where an indicator in the rules has no value, no buy is placed and the exit rule cannot sell; "
    "the stop still can."
)


def trend_plan():
    """Buys while the close is over 9. Its exit holds on a low under 9, and names a ratio that never exceeds 1."""
    pack = recurring.plan()
    pack["indicators"] = {"trend": {"fn": "efficiency_ratio", "src": "close", "len": 2}}
    pack["entry"] = ["close", ">", 9]
    pack["exit"] = {"any": [["low", "<", 9], ["trend", ">", 2]]}
    pack["risk"]["stop"] = {"type": "pct", "pct": 50}
    return pack


def step(home, monkeypatch, *bars):
    """Tick over (low, close) bars whose open and high are the close; return the paper wallet after it."""
    candles = [
        Candle(fixture.T0_MS + i * fixture.HOUR_MS, Decimal(close), Decimal(close), Decimal(low), Decimal(close), 100)
        for i, (low, close) in enumerate(bars)
    ]
    write_cache(home, "kraken", "SUIUSD", "1h", candles)
    path = cache_path(home, "kraken", "SUIUSD", "1h")
    fixture._real_tick(home, "kraken", path, monkeypatch, now=fixture.NOW_S + (len(bars) - 1) * 3600)
    return fixture._wallet(home, "kraken")


def held(wallet):
    return Decimal(wallet["balances"].get("SUI", "0"))


RISING = [("10", "10"), ("10.5", "10.5"), ("11", "11")]  # Bar 2 has a ratio and buys.


def test_the_scheduled_review_says_what_a_bar_without_an_indicator_value_does():
    source = SUMMARY.read_text(encoding="utf-8")
    blocks = source[source.index("const blocks = ") :]
    # Adjacent string literals joined, as TypeScript joins them.
    assert SENTENCE in re.sub(r'"\s*\+\s*"', "", blocks[: blocks.index("return {")])


def test_a_bar_without_an_indicator_value_places_no_buy_and_its_exit_rule_cannot_sell(home, monkeypatch):
    recurring.arm(home, trend_plan())
    for count in range(1, 4):
        wallet = step(home, monkeypatch, *RISING[:count])
    bought = held(wallet)
    assert bought > 0 and [fill["side"] for fill in wallet["recent_fills"]] == ["buy"]
    (stop,) = wallet["open_orders"]
    assert Decimal(stop["stop_price"]) == Decimal("5.50")
    # Closes 11, 11, 11: no ratio. Bar 4 is due and closes over 9; its low of 8.5 meets the exit rule.
    step(home, monkeypatch, *RISING, ("11", "11"))
    wallet = step(home, monkeypatch, *RISING, ("11", "11"), ("8.5", "11"))
    assert held(wallet) == bought  # Neither bought nor sold.
    assert [fill["side"] for fill in wallet["recent_fills"]] == ["buy"]
    detail = fixture._tick_records(home)[-1]["detail"]
    assert detail["reason"] == "warmup"  # The exit rule went unread.
    assert (detail["installment"]["outcome"], detail["installment"]["reason"]) == ("skipped", "warmup")  # A due buy.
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
