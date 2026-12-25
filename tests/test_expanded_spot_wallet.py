"""Paper buys protect net spendable base and retain the fee coin on every fill."""

import json
from decimal import Decimal as D

import pytest

from krellbot.pack import Candle
from krellbot.run import _fundable_entry_qty
from krellbot.venues.paper import InsufficientQuoteCash, PaperVenue
from tests.test_expanded_spot_rules import MARKETS, mocked, qualify


def wallet(home, rules, cash="5000"):
    price = D("1234.567")
    data = [Candle(1, price, price, price, price, D(10))]
    return PaperVenue(
        rules.venue,
        home=home,
        candle_reader=lambda *_: data,
        rules_provider=lambda _: rules,
        starting_cash=D(cash),
    )


def state(home, venue):
    return json.loads((home / "run" / f"paper-{venue}.json").read_bytes())


@pytest.mark.parametrize("venue", MARKETS)
@pytest.mark.parametrize("exit_kind", ["signal", "stop"])
def test_explicit_fee_units_and_holdings_survive_resumption(home, monkeypatch, venue, exit_kind):
    mocked(monkeypatch)
    rules = qualify(home, venue)
    market = rules.pair
    paper = wallet(home, rules)
    gross = D("0.12345")
    price = D("1235.15") if venue == "hollaex" else D("1235.1")
    cost = price * gross
    base_fee = gross * rules.fee_rate if venue == "hollaex" else D(0)
    quote_fee = D(0) if venue == "hollaex" else cost * rules.fee_rate
    expected = rules.spendable(gross)
    cash = D(5000) - cost - quote_fee
    paper.place_entry_with_stop("bid", gross, D("1100.098"), pair=market)
    assert paper.balances() == {rules.base: gross - base_fee, rules.quote: cash}
    bought = state(home, venue)
    fill = bought["recent_fills"][0]
    assert D(fill["qty"]) == gross and D(fill["price"]) == price
    assert D(fill["fee"]) == base_fee + quote_fee
    assert fill["fee_asset"] == ("BTC" if venue == "hollaex" else "USDC")
    assert fill["rules_sha256"] == rules.source_sha256
    sell = bought["open_orders"][0]
    assert D(sell["qty"]) == expected
    assert D(sell["stop_price"]) == rules.price(D("1100.098"))
    paper = wallet(home, rules)
    assert paper.snapshot().recent_fills[0].managed_qty == expected
    paper.place_entry_with_stop("bid", gross, D("1100.098"), pair=market)
    assert state(home, venue) == bought
    paper.raise_stop(market, D("1200.094"))
    assert paper.resting_stop(market) == rules.price(D("1200.094"))
    if exit_kind == "signal":
        paper.place_exit("sale", expected, pair=market)
        sold_for = rules.price(D("1234.567") * D("0.9995"))
    else:
        paper.record_stop_fill("sale", expected, D("1199.97899"), pair=market, order_coid="bid")
        sold_for = rules.price(D("1199.97899"))
    assert not paper.snapshot().open_orders
    proceeds = expected * sold_for
    assert paper.balances() == {
        rules.base: gross - base_fee - expected,
        rules.quote: cash + proceeds * (1 - rules.fee_rate),
    }
    sale = state(home, venue)["recent_fills"][1]
    assert D(sale["fee"]) == proceeds * rules.fee_rate and sale["fee_asset"] == rules.quote


@pytest.mark.parametrize("venue", MARKETS)
def test_cap_applies_actual_fee_and_order_step(home, monkeypatch, venue):
    mocked(monkeypatch)
    rules = qualify(home, venue)
    budget = D("222.10")
    paper = wallet(home, rules, cash=str(budget))
    close = D("1234.567")
    qty = _fundable_entry_qty(budget, close_price=close, rules=rules, fee_bps=0)
    with pytest.raises(InsufficientQuoteCash):
        paper.place_entry_with_stop("too-much", qty + rules.size_increment, D(1000), pair=rules.pair)
    paper.place_entry_with_stop("ok", qty, D(1000), pair=rules.pair)
    assert paper.balances()[rules.quote] >= 0


@pytest.mark.parametrize(
    ("quantity", "stop"), [("0.0001", "500"), ("1", "100"), ("0.12341", "500"), ("13", "500"), ("1", "1600")]
)
def test_bad_stop_or_size_cannot_mutate_wallet(home, monkeypatch, quantity, stop):
    mocked(monkeypatch)
    rules = qualify(home, "hollaex")
    paper = wallet(home, rules)
    original = state(home, rules.venue)
    with pytest.raises(ValueError):
        paper.place_entry_with_stop("bad", D(quantity), D(stop), pair=rules.pair)
    with pytest.raises(ValueError):
        paper.place_exit("unowned", D(1), pair=rules.pair)
    assert state(home, rules.venue) == original


@pytest.mark.parametrize("venue", MARKETS)
def test_daily_loss_counts_exact_cash_debit_and_credit(home, monkeypatch, venue):
    from krellbot.run.daily_loss import _cash

    mocked(monkeypatch)
    rules = qualify(home, venue)
    paper = wallet(home, rules)
    gross = D("0.12345")
    paper.place_entry_with_stop("bid", gross, D("1100.098"), pair=rules.pair)
    managed = rules.spendable(gross)
    after_buy = paper.balances()[rules.quote]
    paper.place_exit("sale", managed, pair=rules.pair)
    after_sale = paper.balances()[rules.quote]
    fills = wallet(home, rules).snapshot().recent_fills
    assert _cash(rules.pair, "buy", managed, fills, {"bid"}, set(), str, D(0), whole=True) == after_buy - D(5000)
    assert _cash(rules.pair, "sell", managed, fills, {"sale"}, set(), str, D(0)) == after_sale - after_buy


@pytest.mark.parametrize("opening", [1000, 800])
def test_minimum_resting_stop_still_fills_after_slippage_or_gap(home, monkeypatch, opening):
    mocked(monkeypatch)
    rules = qualify(home, "hyperliquid")
    price = D("1234.567")
    data = [Candle(1, price, price, price, price, D(1))]
    paper = PaperVenue(
        rules.venue, home=home, candle_reader=lambda *_: data, rules_provider=lambda _: rules, starting_cash=D(5000)
    )
    paper.place_entry_with_stop("bid", D("0.01"), D(1000), pair=rules.pair)
    data.append(Candle(2, D(opening), D(opening), D(790), D(800), D(1)))
    evidence = paper.snapshot()
    assert not evidence.open_orders
    [_, stop_fill] = evidence.recent_fills
    assert stop_fill.price == rules.price(D(opening) * D("0.9995"))
    assert stop_fill.order_coid == "bid"
    assert paper.balances()[rules.base] == 0
    assert wallet(home, rules).snapshot().recent_fills == evidence.recent_fills
