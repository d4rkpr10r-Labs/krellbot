"""Phemex sBTCUSDT scales, product metadata and public paper route."""

import json
from decimal import Decimal
from urllib.parse import urlsplit

import pytest

from krellbot import cli, run
from krellbot.data import spot_public
from krellbot.data.cache import read_cache
from krellbot.data.candles import TF_MS
from krellbot.data.instruments import InstrumentMetadataClient, InstrumentMetadataError, pairrules_from_instrument
from tests.fakes.paper_time import pin_observation
from tests.test_krell_load_candles import FakeGetTransport, _load, _use_transport
from tests.test_paper_venue_acceptance import _arm, _read_position_and_run, _validate_pack, workstation  # noqa: F401
from tests.test_public_spot_feeds import NOW, envelope, row


def products(**overrides):
    return {
        "code": 0,
        "msg": "OK",
        "data": {
            "currencies": [{"currency": c, "status": "Listed", "valueScale": 8} for c in ("BTC", "USDT")],
            "products": [
                {"symbol": "BTCUSDT", "type": "PerpetualV2"},
                {
                    "symbol": "sBTCUSDT",
                    "type": "Spot",
                    "status": "Listed",
                    "baseCurrency": "BTC",
                    "quoteCurrency": "USDT",
                    "priceScale": 8,
                    "baseTickSizeEv": 100,
                    "pricePrecision": 2,
                    "minOrderValueEv": 1000000000,
                    **overrides,
                },
            ],
        },
    }


def test_spot_metadata_and_independent_price_base_quote_units():
    payload = products(pricePrecision=4, quoteTickSizeEv=1_000_000)
    payload["data"]["currencies"][1]["valueScale"] = 6
    transport = FakeGetTransport(payload)
    record = InstrumentMetadataClient(transport).fetch_rules("phemex", "BTCUSDT")
    rules = pairrules_from_instrument(record)
    assert (record.canonical_pair, record.venue_symbol, record.base_asset, record.quote_asset) == (
        "BTCUSDT",
        "sBTCUSDT",
        "BTC",
        "USDT",
    )
    assert (rules.price_decimals, rules.lot_decimals) == (4, 6)
    assert (rules.ordermin, rules.costmin) == (Decimal("0.000001"), Decimal(1000))
    assert transport.urls == ["https://api.phemex.com/public/products"]


@pytest.mark.parametrize(
    "updates",
    [
        {"symbol": "BTCUSDT"},
        {"status": "Delisted"},
        {"type": "PerpetualV2"},
        {"quoteCurrency": "USD"},
        {"baseCurrency": "ETH"},
        {"priceScale": 4},
        {"pricePrecision": 9},
        {"baseTickSizeEv": True},
        {"minOrderValueEv": 0},
    ],
)
def test_malformed_or_non_spot_market_refuses_rules(updates):
    with pytest.raises(InstrumentMetadataError):
        InstrumentMetadataClient(FakeGetTransport(products(**updates))).fetch_rules("phemex", "BTCUSDT")


@pytest.mark.parametrize(
    "currency",
    [
        {"currency": "BTC", "valueScale": 6, "status": "Listed"},
        {"currency": "USDT", "valueScale": 8, "status": "Listed"},
        {"currency": "BTC", "valueScale": 8, "status": "Delisted"},
    ],
)
def test_changed_or_missing_btc_currency_definition_refuses_rules(currency):
    payload = products()
    payload["data"]["currencies"][0] = currency
    with pytest.raises(InstrumentMetadataError):
        InstrumentMetadataClient(FakeGetTransport(payload)).fetch_rules("phemex", "BTCUSDT")


@pytest.mark.parametrize("index,replacement", [(0, 1590019200000000000), (1, 60), (3, 10.1), (7, True), (6, -1)])
def test_wrong_scale_type_interval_or_timestamp_rejects_kline(index, replacement):
    bar = row("phemex", NOW)
    bar[index] = replacement
    with pytest.raises(ValueError):
        spot_public.fetch_spot_candles("phemex", "BTCUSDT", "1h", FakeGetTransport(envelope("phemex", [bar])))


def test_research_loads_four_hour_spot_bars_and_preserves_one_satoshi(home, monkeypatch):
    step = TF_MS["4h"]
    timestamps = [NOW - offset * step for offset in range(50, 0, -1)]
    bars = [row("phemex", t, step=step) for t in timestamps]
    bars[-1][7] = 1
    transport = FakeGetTransport(envelope("phemex", bars))
    _use_transport(monkeypatch, transport)
    result = _load(home, venue="phemex", pair="BTC/USDT", bars=50)
    assert result["ok"] and result["bars_loaded"] == 50, result
    candles, _ = read_cache(home, "phemex", "BTCUSDT", "4h")
    assert [c.ts_ms for c in candles] == timestamps
    assert candles[-1].volume == Decimal("0.00000001")


def test_scheduled_tick_fills_from_spot_and_debits_usdt(home, workstation, fresh_keyring, monkeypatch):  # noqa: F811
    revision = _validate_pack(workstation, "phemex", "BTCUSDT")
    _arm(workstation, "phemex", "BTCUSDT", revision)
    step = TF_MS["1h"]
    pin_observation(monkeypatch, spot_public.time.time_ns())
    current = spot_public.time.time_ns() // 1_000_000 // step * step
    rows = [row("phemex", current + (i - 3) * step, close=c) for i, c in enumerate(["11", "10", "13", "12"])]
    rows[-1][3:7] = [1300000000, 1400000000, 1290000000, 1325000000]
    paths = set()

    class PublicGet:
        def get(self, url, headers):
            parts = urlsplit(url)
            assert parts.scheme == "https" and parts.netloc == "api.phemex.com" and headers == {}
            paths.add(parts.path)
            if parts.path == "/public/products":
                return products()
            assert parts.path == "/exchange/public/md/v2/kline" and "symbol=sBTCUSDT" in parts.query
            return envelope("phemex", rows)

    assert cli.cmd_tick(["--venue", "phemex"], transport=PublicGet()) == 0
    position, paper_run = _read_position_and_run(workstation)
    assert paths == {"/public/products", "/exchange/public/md/v2/kline"}
    assert paper_run["venue"] == "phemex" and paper_run["recent_fills"][0]["side"] == "buy"
    balances = json.loads((home / "run" / "paper-phemex.json").read_text())["balances"]
    assert "USD" not in balances and Decimal(position["free_cash"]) == Decimal(balances["USDT"])
    assert 0 < Decimal(balances["USDT"]) < 1000 and Decimal(balances["BTC"]) > 0
    assert run._fee_bps_for_venue("phemex") == 10
