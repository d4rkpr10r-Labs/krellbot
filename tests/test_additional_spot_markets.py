"""Pin the exchange's wire symbol, price source and wallet asset for ETH and SOL."""

from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

import pytest

from krellbot import cli
from krellbot.data.cache import read_cache
from krellbot.data.candles import TF_MS
from krellbot.data.instruments import InstrumentMetadataClient, InstrumentMetadataError
from tests.test_krell_load_candles import FakeGetTransport, _load, _use_transport
from tests.test_paper_venue_acceptance import _arm, _read_position_and_run, _validate_pack, workstation  # noqa: F401
from tests.test_public_spot_feeds import NOW, ROUTES, envelope, row

VENUES = ["okx", "bybit", "gate", "kucoin"]


def instrument(venue, base):
    if venue == "okx":
        return {
            "code": "0",
            "data": [
                {
                    "instType": "SPOT",
                    "state": "live",
                    "instId": f"{base}-USDT",
                    "baseCcy": base,
                    "quoteCcy": "USDT",
                    "lotSz": "0.001",
                    "minSz": "0.001",
                    "tickSz": "0.01",
                }
            ],
        }
    if venue == "bybit":
        return {
            "retCode": 0,
            "result": {
                "category": "spot",
                "list": [
                    {
                        "symbol": f"{base}USDT",
                        "baseCoin": base,
                        "quoteCoin": "USDT",
                        "status": "Trading",
                        "priceFilter": {"tickSize": "0.01"},
                        "lotSizeFilter": {"basePrecision": "0.001", "minOrderQty": "0.001", "minOrderAmt": "1"},
                    }
                ],
            },
        }
    if venue == "kucoin":
        return {
            "code": "200000",
            "data": {
                "symbol": f"{base}-USDT",
                "baseCurrency": base,
                "quoteCurrency": "USDT",
                "baseMinSize": "0.001",
                "minFunds": "1",
                "priceIncrement": "0.01",
                "baseIncrement": "0.001",
                "enableTrading": True,
            },
        }
    return {
        "id": f"{base}_USDT",
        "base": base,
        "quote": "USDT",
        "min_base_amount": "0.001",
        "min_quote_amount": "1",
        "precision": 2,
        "amount_precision": 3,
        "trade_status": "tradable",
    }


def wire_book(venue, base, rows):
    body = envelope(venue, rows)
    if venue == "bybit":
        body["result"]["symbol"] = f"{base}USDT"
    return body


@pytest.mark.parametrize("venue", VENUES)
@pytest.mark.parametrize("base", ["ETH", "SOL"])
def test_native_spot_cache_and_scheduled_paper_wallet(home, workstation, monkeypatch, fresh_keyring, venue, base):  # noqa: F811
    pack_pair = f"{base}USDT" if venue == "bybit" else f"{base}-USDT"
    search_bars = [NOW - n * TF_MS["4h"] for n in range(50, 0, -1)]
    candle_transport = FakeGetTransport(wire_book(venue, base, [row(venue, ts) for ts in search_bars]))
    _use_transport(monkeypatch, candle_transport)
    result = _load(home, venue=venue, pair=f"{base}/USDT", bars=50)
    assert result["ok"], result
    assert [c.ts_ms for c in read_cache(home, venue, pack_pair, "4h")[0]] == search_bars
    wire_key, btc_symbol = ROUTES[venue][1].split("=")
    wire_symbol = btc_symbol.replace("BTC", base)
    assert parse_qs(urlsplit(candle_transport.urls[0]).query)[wire_key] == [wire_symbol]

    _arm(workstation, venue, pack_pair, _validate_pack(workstation, venue, pack_pair))
    import time

    # One fixed instant: the bars below and the scheduled tick's clock (its
    # stale-candle check and its decision time) all read it, so a run that
    # crosses the top of an hour still ticks on the bars it was built for.
    instant_ns = time.time_ns()
    monkeypatch.setattr(time, "time_ns", lambda: instant_ns)
    monkeypatch.setattr(time, "time", lambda: instant_ns / 1_000_000_000)
    current = instant_ns // 1_000_000 // TF_MS["1h"] * TF_MS["1h"]
    rows = [
        row(venue, current - (3 - i) * TF_MS["1h"], close=c, forming=i == 3)
        for i, c in enumerate(["11", "10", "13", "13"])
    ]
    if venue == "gate":
        rows[-1][4:6] = ["12.90", "13"]
    elif venue == "kucoin":
        rows[-1][1], rows[-1][4] = "13", "12.90"
    else:
        rows[-1][1], rows[-1][3] = "13", "12.90"

    class PublicGet:
        def get(self, url, headers):
            assert headers == {}
            parsed = urlsplit(url)
            if parsed.netloc + parsed.path == ROUTES[venue][0]:
                assert parse_qs(parsed.query)[wire_key] == [wire_symbol]
                return wire_book(venue, base, rows)
            expected = {
                "okx": f"www.okx.com/api/v5/public/instruments?instType=SPOT&instId={base}-USDT",
                "bybit": f"api.bybit.com/v5/market/instruments-info?category=spot&symbol={base}USDT",
                "gate": f"api.gateio.ws/api/v4/spot/currency_pairs/{base}_USDT",
                "kucoin": f"api.kucoin.com/api/v2/symbols/{base}-USDT",
            }[venue]
            assert url == f"https://{expected}"
            return instrument(venue, base)

    assert cli.cmd_tick(["--venue", venue], transport=PublicGet()) == 0
    position, run = _read_position_and_run(workstation)
    assert (run["venue"], run["pair"], run["recent_fills"][0]["side"]) == (venue, pack_pair, "buy")
    assert 0 < Decimal(position["free_cash"]) < 1000
    assert [h["symbol"] for h in position["holdings"]] == [base]


@pytest.mark.parametrize("venue", VENUES)
def test_inactive_or_mislabeled_spot_instrument_refused(venue):
    pair = "ETHUSDT" if venue == "bybit" else "ETH-USDT"
    for scenario in ["quote", "inactive"]:
        data = instrument(venue, "ETH")
        if venue == "bybit":
            data["result"]["list"][0].update({"quoteCoin": "BTC"} if scenario == "quote" else {"status": "PreLaunch"})
        elif venue == "okx":
            data["data"][0].update({"quoteCcy": "BTC"} if scenario == "quote" else {"state": "suspend"})
        elif venue == "kucoin":
            data["data"].update({"quoteCurrency": "BTC"} if scenario == "quote" else {"enableTrading": False})
        else:
            data.update({"quote": "BTC"} if scenario == "quote" else {"trade_status": "sellable"})
        with pytest.raises(InstrumentMetadataError):
            InstrumentMetadataClient(FakeGetTransport(data)).fetch_rules(venue, pair)
