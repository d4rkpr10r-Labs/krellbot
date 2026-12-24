"""Versioned public spot rules preserve increments, fee units and market identity."""

import io
import json
from copy import deepcopy
from decimal import Decimal as D

import pytest

from krellbot import tls
from tests.test_hyperliquid_spot_candles import META

MARKETS = {"hyperliquid": "UBTC-USDC", "hollaex": "BTC-USDT"}
NOW = 1750000000
CONSTANTS = {
    "pairs": {
        "btc-usdt": {
            "name": "btc-usdt",
            "pair_base": "btc",
            "pair_2": "usdt",
            "active": True,
            "min_size": "0.0001",
            "max_size": "12",
            "min_price": "200",
            "max_price": "200000",
            "increment_price": "0.05",
            "increment_size": "0.00005",
            "taker_fees": {"1": "0.3"},
        }
    }
}
TIERS = {"1": {"id": "1", "fees": {"taker": {"btc-usdt": "0.125"}}}}


def mocked(monkeypatch, **changes):
    meta = deepcopy(META)
    meta["tokens"][1]["szDecimals"] = 5
    calls = []

    def response(req, timeout):
        assert req.get_header("Authorization") is None
        assert timeout <= 20
        calls.append(req.full_url)
        if req.full_url == "https://api.hyperliquid.xyz/info":
            assert json.loads(req.data) == {"type": "spotMeta"}
            value = changes.get("metadata", meta)
        elif req.full_url == "https://api.hollaex.com/v2/constants":
            value = changes.get("constants", CONSTANTS)
        elif req.full_url == "https://api.hollaex.com/v2/tiers":
            value = changes.get("tiers", TIERS)
        else:
            pytest.fail(f"unexpected endpoint {req.full_url}")
        return io.BytesIO(json.dumps(value).encode())

    monkeypatch.setattr(tls, "urlopen", response)
    return calls


def qualify(home, venue):
    from krellbot.data.expanded_spot import refresh

    return refresh(home, venue, MARKETS[venue], now=NOW)


def test_hyperliquid_uses_spot_metadata_and_price_dependent_precision(home, monkeypatch):
    calls = mocked(monkeypatch)
    rule = qualify(home, "hyperliquid")
    assert calls == ["https://api.hyperliquid.xyz/info"]
    assert rule.price(D("123456.78")) == 123456
    assert rule.price(D("12345.67")) == 12345
    assert rule.price(D("1234.567")) == D("1234.5")
    assert rule.price(D("123.4567")) == D("123.45")
    assert rule.price(D("1.23456")) == D("1.234")
    assert rule.size(D("0.1234567")) == D("0.12345")
    assert rule.costmin == 10 and rule.fee_rate == D("0.0007")
    assert rule.quote == "USDC" and rule.base == "UBTC"
    with pytest.raises(ValueError):
        rule.check(D("0.00001"), D(10000))


def test_hollaex_uses_hosted_tier_and_exact_base_and_price_multiples(home, monkeypatch):
    calls = mocked(monkeypatch)
    rule = qualify(home, "hollaex")
    assert calls == ["https://api.hollaex.com/v2/constants", "https://api.hollaex.com/v2/tiers"]
    assert rule.price(D("1234.567")) == D("1234.55")
    assert rule.size(D("0.1234789")) == D("0.12345")
    assert rule.base == "BTC" and rule.quote == "USDT"
    assert rule.fee_rate == D("0.00125")
    assert rule.spendable(D(1)) == D("0.99875")
    assert rule.spendable(D("0.12345")) == D("0.12325")
    rule.check(D("0.1"), D("1234.55"))
    for size, price in [
        ("0.00005", "100000"),
        ("0.12341", "1000"),
        ("13", "1000"),
        ("1", "199"),
        ("1", "200001"),
        ("1", "200.01"),
    ]:
        with pytest.raises(ValueError):
            rule.check(D(size), D(price))


@pytest.mark.parametrize("venue", MARKETS)
def test_offline_rules_bind_identity_freshness_and_source_digest(home, monkeypatch, venue):
    from krellbot.data.expanded_spot import load, refresh

    calls = mocked(monkeypatch)
    with pytest.raises(ValueError):
        refresh(home, venue, "wrong", now=NOW)
    assert not calls
    rules = qualify(home, venue)
    assert load(home, venue, MARKETS[venue], now=NOW + 60) == rules
    for at in (NOW - 1, NOW + 86401):
        with pytest.raises(ValueError):
            load(home, venue, MARKETS[venue], now=at)
    with pytest.raises(ValueError):
        load(home, venue, "wrong", now=NOW)
    path = home / "run" / f"public-spot-v2-{venue}.json"
    doc = json.loads(path.read_bytes())
    doc["retrieved_at"] += 1
    path.write_text(json.dumps(doc))
    with pytest.raises(ValueError):
        load(home, venue, MARKETS[venue], now=NOW + 2)


@pytest.mark.parametrize(
    "bad", ["tier", "rate", "increment", "inactive", "symbol", "ambiguous", "no_precision", "bad_precision"]
)
def test_bad_economics_do_not_create_a_usable_snapshot(home, monkeypatch, bad):
    constants, tiers, meta = deepcopy(CONSTANTS), deepcopy(TIERS), deepcopy(META)
    row = constants["pairs"]["btc-usdt"]
    venue = "hollaex"
    if bad == "tier":
        tiers.clear()
    if bad == "rate":
        tiers["1"]["fees"]["taker"]["btc-usdt"] = "NaN"
    if bad == "increment":
        row["increment_size"] = "0"
    if bad == "inactive":
        row["active"] = False
    if bad == "symbol":
        row["name"] = "eth-usdt"
    if bad in {"ambiguous", "no_precision", "bad_precision"}:
        venue = "hyperliquid"
        if bad == "ambiguous":
            meta["tokens"][1]["szDecimals"] = 4
            meta["tokens"].append(meta["tokens"][1])
        if bad == "bad_precision":
            meta["tokens"][1]["szDecimals"] = True
    mocked(monkeypatch, metadata=meta, constants=constants, tiers=tiers)
    with pytest.raises(ValueError):
        qualify(home, venue)
    assert not (home / "run" / f"public-spot-v2-{venue}.json").exists()


def test_lot_and_fee_arithmetic_ignore_ambient_precision(home, monkeypatch):
    from decimal import localcontext

    mocked(monkeypatch)
    expected = qualify(home, "hollaex")
    with localcontext() as context:
        context.prec = 3
        actual = qualify(home, "hollaex")
        assert actual == expected
        assert actual.spendable(D(1)) == D("0.99875")


def test_integral_float_cannot_select_registry(home, monkeypatch):
    from krellbot.data.expanded_spot import _digest, load

    mocked(monkeypatch)
    qualify(home, "hollaex")
    path = home / "run/public-spot-v2-hollaex.json"
    doc = json.loads(path.read_bytes())
    doc.pop("sha256")
    doc["version"] = 2.0
    path.write_text(json.dumps({**doc, "sha256": _digest(doc)}))
    with pytest.raises(ValueError):
        load(home, "hollaex", MARKETS["hollaex"], now=NOW)
