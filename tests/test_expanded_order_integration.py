"""Cross-check the original schedule lifecycle alongside exact public-market rules."""

from decimal import Decimal

import pytest

from krellbot.application.strategy import StrategyDraftService
from krellbot.execution.recurring import Installment
from krellbot.pack import Candle
from krellbot.venues.paper import PaperVenue
from tests.test_expanded_registry import pack
from tests.test_expanded_spot_rules import MARKETS, mocked, qualify
from tests.test_expanded_spot_wallet import state, wallet
from tests.test_recurring_spot_orders import plan


@pytest.mark.parametrize("venue", MARKETS)
@pytest.mark.parametrize("side", ["buy", "sell"])
def test_registry_plans_fail_closed_before_and_after_the_application_boundary(home, monkeypatch, venue, side):
    doc = {**plan(every=1), **pack(venue), "schema_version": 1.1}
    drafts = StrategyDraftService(home)
    saved = drafts.create(doc)
    checked = drafts.validate(saved["revision_id"])
    assert checked["state"] == "draft" and not checked["runnable"]
    assert any(issue["field"] == "venue_registry_version" for issue in checked["errors"])

    mocked(monkeypatch)
    rules = qualify(home, venue)
    paper = wallet(home, rules)
    order = Installment(
        "arm", rules.pair, Decimal(0), 1, 1, 1, 0, Decimal(500), Decimal(0), Decimal(500), "due", coid="bid"
    )
    qty = Decimal("0.12345")
    if side == "sell":
        paper.place_entry_with_stop("initial", qty, Decimal(1100), pair=rules.pair)
    before = state(home, venue)
    with pytest.raises(ValueError, match="single-entry"):
        if side == "buy":
            paper.place_entry_with_stop("bid", qty, Decimal(1100), pair=rules.pair, order=order)
        else:
            paper.place_exit("ask", rules.spendable(qty), pair=rules.pair, order=order)
    assert state(home, venue) == before
    assert order.ready


@pytest.mark.parametrize("venue", MARKETS)
def test_refused_installment_leaves_a_due_protective_stop_for_the_next_paper_snapshot(home, monkeypatch, venue):
    mocked(monkeypatch)
    rules = qualify(home, venue)
    start = Decimal("1234.567")
    candles = [Candle(1, start, start, start, start, Decimal(1))]
    paper = PaperVenue(
        venue, home=home, candle_reader=lambda *_: candles, rules_provider=lambda _: rules, starting_cash=Decimal(5000)
    )
    qty = Decimal("0.12345")
    paper.place_entry_with_stop("initial", qty, Decimal(1100), pair=rules.pair)
    before = state(home, venue)
    gap = Decimal(950)
    candles.append(Candle(2, gap, gap, gap, gap, Decimal(1)))
    order = Installment(
        "arm", rules.pair, Decimal(0), 2, 2, 2, 0, Decimal(500), Decimal(0), Decimal(500), "due", coid="bid"
    )

    with pytest.raises(ValueError, match="single-entry"):
        paper.place_entry_with_stop("bid", qty, Decimal(900), pair=rules.pair, order=order)
    assert state(home, venue) == before

    truth = paper.snapshot()
    assert not truth.open_orders
    assert [fill.side for fill in truth.recent_fills] == ["buy", "sell"]
    assert truth.recent_fills[-1].qty == rules.spendable(qty)
    net = qty * (1 - rules.fee_rate) if venue == "hollaex" else qty
    assert paper.owned_qty(rules.pair) == net - rules.spendable(qty)
