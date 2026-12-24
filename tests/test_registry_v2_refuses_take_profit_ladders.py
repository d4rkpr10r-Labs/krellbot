"""A registry v2 paper wallet refuses a take-profit ladder or a scaled entry before anything changes.

Version 1.1 plans never reach these markets: lint refuses them with registry v2,
and the tick holds a plan it cannot run. The wallet refuses one anyway. It models
no ladder sale, remainder stop or scaled buy on the v2 fee lot and price
increments (ADR 1009), so it raises before its file, the plan's progress or its
receipt change.
"""

from decimal import Decimal as D

import pytest

from krellbot.execution.ladder import PROFIT_PENDING, Ladder
from krellbot.execution.recurring import Installment
from krellbot.pack import Candle
from krellbot.venues.paper import PaperVenue
from tests.test_expanded_spot_rules import MARKETS, mocked, qualify


def wallet(home, rules):
    price = D("1234.567")
    data = [Candle(1, price, price, price, price, D(10))]
    return PaperVenue(
        rules.venue, home=home, candle_reader=lambda *_: data, rules_provider=lambda _: rules, starting_cash=D(5000)
    )


def saved(home, venue):
    return (home / "run" / f"paper-{venue}.json").read_bytes()


@pytest.mark.parametrize("venue", MARKETS)
def test_registry_v2_wallet_refuses_a_take_profit_sale_before_anything_changes(home, monkeypatch, venue):
    mocked(monkeypatch)
    rules = qualify(home, venue)
    paper = wallet(home, rules)
    paper.place_entry_with_stop("bid", D("0.12345"), D("1100.098"), pair=rules.pair)
    lot = rules.spendable(D("0.12345"))
    before = saved(home, venue)
    # The ladder decided to sell part of the lot, the price is above its target, and
    # the arm's own stop covers exactly the lot: an ordinary paper wallet would sell
    # and rest a stop for the rest.
    ladder = Ladder(
        level=1,
        count=2,
        average=D(1000),
        completed=0,
        peak=D("1234.567"),
        stop=D("1150.123"),
        sell=D("0.05"),
        minimum=D(1100),
        targets=[1],
    )
    order = Installment(
        arm_id="arm-1",
        pair=rules.pair,
        owned=lot,
        anchor=1,
        bar_ts=1,
        step_ms=60_000,
        missed=0,
        cap=D(1000),
        allocated=D(200),
        budget=D(0),
        reason=PROFIT_PENDING,
        ladder=ladder,
        stop_coid="bid",
        coid="sale",
    )
    with pytest.raises(ValueError, match="take-profit ladders"):
        paper.place_exit("sale", D("0.05"), pair=rules.pair, order=order)
    assert saved(home, venue) == before
    assert (order.reason, ladder.completed, ladder.filled) == (PROFIT_PENDING, 0, [])
    evidence = wallet(home, rules).snapshot()
    assert [fill.side for fill in evidence.recent_fills] == ["buy"]
    assert [(stop.coid, stop.qty) for stop in evidence.open_orders] == [("bid", lot)]
    assert not evidence.installments


@pytest.mark.parametrize("venue", MARKETS)
def test_registry_v2_wallet_refuses_a_scaled_entry_before_anything_changes(home, monkeypatch, venue):
    mocked(monkeypatch)
    rules = qualify(home, venue)
    paper = wallet(home, rules)
    before = saved(home, venue)
    ladder = Ladder(level=0, count=2, average=D(0), completed=0, peak=D(0))
    order = Installment(
        arm_id="arm-1",
        pair=rules.pair,
        owned=D(0),
        anchor=1,
        bar_ts=1,
        step_ms=60_000,
        missed=0,
        cap=D(1000),
        allocated=D(0),
        budget=D(500),
        reason="due",
        ladder=ladder,
        coid="bid",
    )
    with pytest.raises(ValueError, match="scheduled installments"):
        paper.place_entry_with_stop("bid", D("0.12345"), D("1100.098"), pair=rules.pair, order=order)
    assert saved(home, venue) == before
    assert (ladder.level, ladder.average, ladder.bought_at_level) == (0, D(0), None)
    assert (order.reason, order.stop_coid, order.allocated, order.debit) == ("due", "", D(0), D(0))
    evidence = wallet(home, rules).snapshot()
    assert not evidence.recent_fills and not evidence.open_orders and not evidence.installments
