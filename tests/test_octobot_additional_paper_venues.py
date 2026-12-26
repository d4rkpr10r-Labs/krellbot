"""Native BTC/USDT fixtures at the normal pack, arm, tick and holdings entry points."""

import json
import time
from decimal import ROUND_DOWN, Decimal
from urllib.parse import urlsplit

import pytest

from krellbot import cli, cli_keys, run, secrets
from krellbot.data.candles import TF_MS
from krellbot.data.instruments import InstrumentMetadataClient, InstrumentMetadataError
from tests.test_krell_load_candles import FakeGetTransport
from tests.test_paper_venue_acceptance import _arm, _read_position_and_run, _validate_pack, workstation  # noqa: F401
from tests.test_public_spot_feeds import ROUTES, envelope, row

MARKETS = {
    "bingx": ("BTC-USDT", "https://open-api.bingx.com/openApi/spot/v1/common/symbols?symbol=BTC-USDT", 10),
    "coinex": ("BTCUSDT", "https://api.coinex.com/v2/spot/market?market=BTCUSDT", 20),
    "bitmart": ("BTC-USDT", "https://api-cloud.bitmart.com/spot/v1/symbols/details", 10),
    "weex": ("BTCUSDT", "https://api-spot.weex.com/api/v3/exchangeInfo?symbol=BTCUSDT", 10),
}


def metadata(venue, **updates):
    if venue == "bingx":
        symbol = {
            "symbol": "BTC-USDT",
            "status": 1,
            "minQty": "0.0001",
            "minNotional": 5,
            "stepSize": "0.00001",
            "tickSize": Decimal("0.01"),
            "apiStateBuy": True,
            "apiStateSell": True,
            **updates,
        }
        return {"code": 0, "data": {"symbols": [symbol]}}
    if venue == "coinex":
        symbol = {
            "market": "BTCUSDT",
            "status": "online",
            "base_ccy": "BTC",
            "quote_ccy": "USDT",
            "min_amount": "0.0001",
            "base_ccy_precision": 5,
            "quote_ccy_precision": 2,
            "taker_fee_rate": "0.002",
            "is_api_trading_available": True,
            **updates,
        }
        return {"code": 0, "data": [symbol]}
    if venue == "bitmart":
        symbol = {
            "symbol": "BTC_USDT",
            "base_currency": "BTC",
            "quote_currency": "USDT",
            "trade_status": "trading",
            "quote_increment": "0.0000100",
            "base_min_size": "0.0001",
            "price_max_precision": 2,
            "price_min_precision": 0,
            "min_buy_amount": "5.00",
            "min_sell_amount": "6.00",
            **updates,
        }
        return {"code": 1000, "data": {"symbols": [{"symbol": "ETH_USDT"}, symbol]}}
    symbol = {
        "symbol": "BTCUSDT",
        "baseAsset": "BTC",
        "quoteAsset": "USDT",
        "status": "TRADING",
        "enableTrade": True,
        "takerFeeRate": "0.001",
        "minTradeAmount": "0.0001",
        "stepSize": "0.00001",
        "tickSize": "0.01",
        **updates,
    }
    return {"symbols": [symbol]}


@pytest.mark.parametrize("venue", MARKETS)
def test_rules_bind_correct_symbol_active_status_and_native_units(venue):
    pair, url, _ = MARKETS[venue]
    transport = FakeGetTransport(metadata(venue))
    client = InstrumentMetadataClient(transport)
    with pytest.raises(InstrumentMetadataError):
        client.fetch_rules(venue, "ETH-USDT")
    record = client.fetch_rules(venue, pair)
    assert transport.urls == [url] and record.source["endpoint"] == url.split("?")[0]
    assert (record.base_asset, record.quote_asset) == ("BTC", "USDT")
    assert (Decimal(record.price_increment), Decimal(record.quantity_increment)) == (
        Decimal("0.01"),
        Decimal("0.00001"),
    )
    assert Decimal(record.min_quantity) == Decimal("0.0001")
    assert Decimal(record.min_notional) == {"bingx": 5, "coinex": 1, "bitmart": 6, "weex": 1}[venue]
    assert record.venue_symbol == ("BTC_USDT" if venue == "bitmart" else pair)


@pytest.mark.parametrize(
    ("venue", "updates"),
    [
        ("bingx", {"symbol": "ETH-USDT"}),
        ("bingx", {"apiStateSell": False}),
        ("bingx", {"status": True}),
        ("bingx", {"tickSize": "NaN"}),
        ("coinex", {"base_ccy": "ETH"}),
        ("coinex", {"is_api_trading_available": False}),
        ("coinex", {"base_ccy_precision": -1}),
        ("coinex", {"taker_fee_rate": "0.50"}),
        ("bitmart", {"quote_currency": "USDC"}),
        ("bitmart", {"trade_status": "pre-trade"}),
        ("bitmart", {"min_sell_amount": None}),
        ("bitmart", {"planned_down_time": 800}),
        ("weex", {"status": "HALT"}),
        ("weex", {"takerFeeRate": "0.01"}),
        ("weex", {"tickSize": None}),
    ],
)
def test_inactive_mismatched_or_incomplete_native_rules_refuse(venue, updates):
    client = InstrumentMetadataClient(FakeGetTransport(metadata(venue, **updates)))
    with pytest.raises(InstrumentMetadataError):
        client.fetch_rules(venue, MARKETS[venue][0])


@pytest.mark.parametrize("venue", ["binanceus", *MARKETS])
def test_public_only_venues_have_no_credential_path(venue, tmp_path, monkeypatch):
    assert venue in secrets.VENUES and venue not in secrets.CREDENTIAL_VENUES
    for suffix in ("KEY", "SECRET"):
        monkeypatch.setenv(f"KRELLBOT_{venue.upper()}_{suffix}", "sentinel")
    with pytest.raises(ValueError):
        secrets.get(venue)
    with pytest.raises(ValueError):
        secrets.store(venue, "test", "test")
    assert cli.cmd_keys_add([venue, "--file", str(tmp_path / "missing")]) == 2
    assert cli_keys.cmd_keys_check([venue]) == 2


@pytest.mark.parametrize("venue", MARKETS)
@pytest.mark.parametrize("failure", [None, "stale", "wrong_market"])
def test_scheduled_btc_paper_uses_only_public_rules_and_prices(home, workstation, monkeypatch, venue, failure):  # noqa: F811
    pair, metadata_url, fee_bps = MARKETS[venue]
    revision = _validate_pack(workstation, venue, pair)
    _arm(workstation, venue, pair, revision)
    monkeypatch.setattr(secrets, "get", lambda *_: pytest.fail("unexpected credential read during public paper tick"))
    period = TF_MS["1h"]
    # Keep the fixture and the tick on the same side of the hour boundary.
    # The public feed uses time_ns, while signal and fill pricing use the tick clock.
    now = time.time_ns() // 1_000_000_000
    monkeypatch.setattr(time, "time_ns", lambda: now * 1_000_000_000)
    monkeypatch.setattr(run, "_now_seconds", lambda: now)
    current = now * 1000 // period * period
    if failure == "stale":
        current -= 3 * period
    rows = [row(venue, current + (i - 3) * period, close=c) for i, c in enumerate(["11", "10", "13", "12"])]
    if venue == "coinex":
        rows[-1].update(open="13", high="14", low="12.90", close="13.25")
    else:
        rows[-1][1:5] = ["13", "14", "12.90", "13.25"]
    wrong = {"market" if venue == "coinex" else "symbol": "ETHUSDT"} if failure == "wrong_market" else {}

    class Transport:
        def __init__(self):
            self.urls = []

        def get(self, url, headers):
            assert headers == {}
            self.urls.append(url)
            if url == metadata_url:
                return metadata(venue, **wrong)
            path = urlsplit(url)
            route, _, _, intervals = ROUTES[venue]
            assert path.scheme == "https" and path.netloc + path.path == route
            return envelope(venue, rows, intervals[0])

    transport = Transport()
    cli.cmd_tick(["--venue", venue], transport=transport)
    assert metadata_url in transport.urls
    pos, history = _read_position_and_run(workstation)
    assert (history["venue"], history["pair"], history["mode"]) == (venue, pair, "paper")
    if failure:
        assert pos["holdings"] == [] and history["recent_fills"] == [] and Decimal(pos["free_cash"]) == 1000
    else:
        [fill] = json.loads((home / "run" / f"paper-{venue}.json").read_text())["recent_fills"]
        assert (fill["pair"], fill["side"]) == (pair, "buy")
        assert run._fee_bps_for_venue(venue) == fee_bps
        notional = Decimal(fill["price"]) * Decimal(fill["qty"])
        fee = (notional * fee_bps / 10_000).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
        assert fee > 0 and Decimal(fill["fee"]) == fee and fill["fee_asset"] == "USDT"
        assert Decimal(pos["free_cash"]) == 1000 - notional - fee
        assert pos["holdings"] == [{"symbol": "BTC", "qty": fill["qty"]}]
        assert 0 < Decimal(pos["free_cash"]) < 1000
