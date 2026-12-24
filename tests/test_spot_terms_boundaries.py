"""Local public terms retain their paper arithmetic and bounded file contract."""

from decimal import ROUND_DOWN, Decimal, DefaultContext, Subnormal, localcontext

import pytest

from krellbot.data import expanded_spot as spot
from tests.test_expanded_spot_rules import MARKETS, NOW, mocked, qualify


@pytest.mark.parametrize("venue", MARKETS)
def test_host_decimal_settings_do_not_change_public_terms(home, monkeypatch, venue):
    mocked(monkeypatch)
    rules = qualify(home, venue)

    def amounts(rule):
        price = rule.price(Decimal("1234.567"))
        quantity = rule.size(Decimal("0.1234789"))
        rule.check(quantity, price)
        return price, quantity, rule.spendable(quantity)

    expected = amounts(rules)
    monkeypatch.setattr(DefaultContext, "Emin", 0)
    monkeypatch.setitem(DefaultContext.traps, Subnormal, True)
    with localcontext() as caller:
        caller.prec = 2
        caller.rounding = ROUND_DOWN
        caller.Emin = 0
        caller.traps[Subnormal] = True
        assert amounts(rules) == expected
        assert spot.load(home, venue, MARKETS[venue], now=NOW) == rules
        assert qualify(home, venue) == rules
        assert caller.prec == 2 and caller.traps[Subnormal]


def test_oversize_terms_refused_before_decode(home, monkeypatch):
    mocked(monkeypatch)
    qualify(home, "hyperliquid")
    path = home / "run" / "public-spot-v2-hyperliquid.json"
    path.write_bytes(path.read_bytes().ljust(65537))

    def unexpected(*args, **kwargs):
        pytest.fail("oversized terms reached JSON decoding")

    monkeypatch.setattr(spot.json, "loads", unexpected)
    with pytest.raises(ValueError, match="too large"):
        spot.load(home, "hyperliquid", MARKETS["hyperliquid"], now=NOW)
