"""Registry v2 paper wallets keep the paper wallet's existing safeguards.

Version 1.1 execution plans are refused with registry v2, so a scheduled buy
has no modeled fee lot or campaign stop on these markets. A fill with no
usable time stays untimed and keeps its exact quote cash and managed lot.
"""

import json
from decimal import Decimal as D

import pytest

from krellbot.execution.recurring import Installment
from krellbot.pack import Candle
from krellbot.venues.paper import PaperVenue, UntimedFill
from tests.test_expanded_spot_rules import MARKETS, mocked, qualify


def wallet(home, rules):
    price = D("1234.567")
    data = [Candle(1, price, price, price, price, D(10))]
    return PaperVenue(
        rules.venue, home=home, candle_reader=lambda *_: data, rules_provider=lambda _: rules, starting_cash=D(5000)
    )


@pytest.mark.parametrize("venue", MARKETS)
def test_public_market_wallet_refuses_a_scheduled_installment_before_spending(home, monkeypatch, venue):
    mocked(monkeypatch)
    rules = qualify(home, venue)
    paper = wallet(home, rules)
    order = Installment(
        arm_id="arm-1",
        pair=rules.pair,
        owned=D(0),
        anchor=1,
        bar_ts=1,
        step_ms=60_000,
        missed=0,
        cap=D(100),
        allocated=D(0),
        budget=D(50),
        reason="due",
        coid="bid",
    )
    with pytest.raises(ValueError):
        paper.place_entry_with_stop("bid", D("0.02"), D(1000), pair=rules.pair, order=order)
    evidence = paper.snapshot()
    assert paper.balances() == {rules.quote: D(5000)}
    assert not evidence.open_orders and not evidence.recent_fills and not evidence.installments
    assert (order.allocated, order.debit) == (D(0), D(0))


@pytest.mark.parametrize("venue", MARKETS)
@pytest.mark.parametrize("recorded", [None, "soon", 0, -5, 1.5, True])
def test_untimed_public_market_fill_stays_untimed_with_exact_cash(home, monkeypatch, venue, recorded):
    mocked(monkeypatch)
    rules = qualify(home, venue)
    wallet(home, rules).place_entry_with_stop("bid", D("0.12345"), D("1100.098"), pair=rules.pair)
    [timed] = wallet(home, rules).snapshot().recent_fills
    path = home / "run" / f"paper-{venue}.json"
    saved = json.loads(path.read_bytes())
    saved["recent_fills"][0]["ts_ms"] = recorded
    path.write_text(json.dumps(saved))
    [untimed] = wallet(home, rules).snapshot().recent_fills
    assert isinstance(untimed, UntimedFill) and not isinstance(timed, UntimedFill)
    assert untimed.ts_ms == 0 and timed.ts_ms > 0
    assert (untimed.managed_qty, untimed.cash_delta) == (timed.managed_qty, timed.cash_delta)
    assert untimed.managed_qty == rules.spendable(D("0.12345")) and untimed.cash_delta < 0
