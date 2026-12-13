"""Cross-check the original schedule lifecycle alongside exact public-market rules."""

from decimal import Decimal

import pytest

from krellbot.application.strategy import StrategyDraftService
from krellbot.execution.recurring import Installment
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
