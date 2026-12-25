"""M46.F15 exercises only the injected Kraken transport, including after cancellation."""

from decimal import Decimal

import pytest
import test_kraken_stop_fill_attribution_uses_asset_pair_key as market
from fakes.live_grant import write_grant

from krellbot import run


@pytest.fixture(params=["XBTUSD", "XXBTZUSD"])
def funded(home, monkeypatch, live_capable_release, request):
    monkeypatch.setattr(market, "PAIR", request.param)
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    write_grant(home, venue="kraken", pair=request.param)
    market._arm(home)
    arm = market._Arm(home)
    arm.transport.balances = {"ZUSD": "100"}
    arm.tick(market.ENTRY_BARS)
    [buy] = arm.adds()
    assert buy.form["type"] == "buy"
    assert buy.form["pair"] == request.param
    arm.qty = Decimal(buy.form["volume"])
    assert 0 < arm.qty <= Decimal(100) / 12
    entry = arm._entry_row()
    stop = arm._stop_row(executed=False)
    arm.transport.orders.update({market.ENTRY_TXID: entry, market.STOP_TXID: stop})
    arm.transport.set_order_books(open_rows={market.STOP_TXID: stop}, closed_rows={market.ENTRY_TXID: entry})
    arm.transport.balances["XXBT"] = str(arm.qty + market.EXTERNAL)
    arm.tick(market.ENTRY_BARS)
    arm.transport.on_cancel = lambda: stop.update(status="canceled")
    arm.transport._responses.append({"error": [], "result": {"count": 1}})
    arm.transport._responses.append({"error": [], "result": {"txid": ["OSELL0-11111-222222"]}})
    return arm


def test_close_sells_only_the_arms_share_of_the_coded_balance(funded):
    market._close(funded)
    assert funded.sells() == [funded.qty]


def test_exit_uses_the_coded_base(funded):
    funded.tick(market._bars("8"))
    assert funded.sells() == [funded.qty]


@pytest.mark.parametrize("pair", ["XBTUSD", "XXBTZUSD", "SUIUSD", "AI16ZUSD"])
@pytest.mark.parametrize("balances,want", [({"ZUSD": "17"}, 17), ({"USD": "18"}, 18), ({"ZUSD": "0", "USD": "20"}, 0)])
def test_cash_prefers_the_exact_code_even_at_zero(pair, balances, want):
    venue = market._venue(market.DocumentedKraken(balances=balances))
    assert run._cash_for(venue, pair) == want


@pytest.mark.parametrize(
    "pair,base,quote",
    [
        ("XBTUSD", "XXBT", "ZUSD"),
        ("XXBTZUSD", "XXBT", "ZUSD"),
        ("XETHXXBT", "XETH", "XXBT"),
        ("ETHUSD", "XETH", "ZUSD"),
        ("AI16ZUSD", "AI16Z", "ZUSD"),
        ("XTZUSD", "XTZ", "ZUSD"),
        ("SUIUSD", "SUI", "ZUSD"),
    ],
)
def test_pair_names_select_only_the_expected_balance_keys(pair, base, quote):
    from krellbot.venues.kraken import balance_assets

    keys = {"XXBT", "XETH", "ZUSD", "XBT", "USD", "AI16", "AI16Z", "XTZ", "TZ", "SUI", "XXBTZ"}
    assert balance_assets(pair, run._base_quote(pair), keys) == (base, quote)


def test_no_sell_if_coded_balance_disappears_at_cancellation(funded):
    cancel = funded.transport.on_cancel

    def lose_base():
        cancel()
        funded.transport.balances.pop("XXBT")
        funded.transport.balances["XBT"] = "1000"

    funded.transport.on_cancel = lose_base
    result = market._close(funded)
    assert not result.ok
    assert funded.sells() == []


def test_zero_coded_base_does_not_grant_access_to_alias_inventory(funded):
    funded.transport.balances.update({"XXBT": "0", "XBT": "1000"})
    market._close(funded)
    assert funded.sells() == []
    assert not any(c.url.endswith("/CancelOrder") for c in funded.transport.calls)


def test_other_adapters_keep_their_own_quote():
    class Paper:
        def snapshot(self):
            return {"balances": {"USD": "7", "ZUSD": "900"}}

    assert run._cash_for(Paper(), "XBTUSD") == 7
