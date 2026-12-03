"""Read actual Kalshi wire shapes with a deterministic, credential-free transport."""

from datetime import datetime, timezone

import pytest

from krellbot.data import kalshi_history as history
from krellbot.predictions.public_http import PredictionReadError
from tests.fakes.fake_kalshi import FakeKalshi
from tests.test_markets_read_api import BASE, HOST, call, session
from tests.test_ns06_api import _build_app

TICKER = "KXTEST-ARCHIVE"
START = 1_700_000_000
CUTOFF = START + 300


def iso(seconds, ms=0):
    return datetime.fromtimestamp(seconds, timezone.utc).replace(microsecond=ms * 1000).isoformat()


def cut():
    return {"market_settled_ts": iso(START - 86400), "trades_created_ts": iso(CUTOFF, 500)}


def trade(ident, ts, **changes):
    return {
        "ticker": TICKER,
        "trade_id": ident,
        "created_time": iso(ts),
        "yes_price_dollars": "0.3400",
        "no_price_dollars": "0.6600",
        "count_fp": "1.75",
        **changes,
    }


def candle(at, historical=False, **changes):
    values = {"close": "0.600", "open": "0.33", "high": "0.600", "low": "0.33"}
    if historical:
        return {"end_period_ts": at, "volume": "1.00", "price": values, **changes}
    return {
        "end_period_ts": at,
        "volume_fp": "1.00",
        "price": {k + "_dollars": v for k, v in values.items()},
        **changes,
    }


def candles(*rows):
    return {"ticker": TICKER, "candlesticks": list(rows)}


def page(*rows, cursor=""):
    return {"trades": list(rows), "cursor": cursor}


def read(fake, resource="trades", **options):
    params = {"resource": resource, "start_ts": str(START), "end_ts": str(START + 600), **options}
    return history.read_history(None, TICKER, params, offline=False, transport=fake)


def test_trade_cutoff_precision_cursor_overlap_and_bounded_filtering():
    overlap = trade("both", CUTOFF)
    fake = FakeKalshi(
        cut(),
        page(trade("extra", START + 601), trade("new", START + 600), cursor="page/+"),
        page(overlap),
        page({**overlap, "yes_price_dollars": "0.34"}, trade("old", START), trade("out", START - 1)),
    )
    result = read(fake)
    assert result["sources"] == ["live", "historical"]
    assert result["first_ms"] == START * 1000 and result["last_ms"] == (START + 600) * 1000
    assert result["cutoffs"] == {"market_settled_ms": (START - 86400) * 1000, "trades_created_ms": CUTOFF * 1000 + 500}
    assert result["gaps"] == [] and result["complete"]
    assert [r["trade_id"] for r in result["rows"]] == ["old", "both", "new"]
    assert result["rows"][1]["quantity"] == "1.75"
    assert [p for p, _ in fake.calls] == [
        "/historical/cutoff",
        "/markets/trades",
        "/markets/trades",
        "/historical/trades",
    ]
    assert fake.calls[1][1]["min_ts"] == str(CUTOFF - 1) and fake.calls[2][1]["cursor"] == "page/+"
    assert fake.calls[3][1]["max_ts"] == str(CUTOFF + 1)


@pytest.mark.parametrize("loop", [True, False])
def test_trade_partial_pages_never_report_complete(loop):
    past = {**cut(), "trades_created_ts": iso(START - 1)}
    pages = [
        page(trade(str(i), START + i), cursor="cursor" if loop else f"c{i}") for i in range(history.TRADE_PAGE_CAP)
    ]
    fake = FakeKalshi(past, *pages)
    result = read(fake)
    assert not result["complete"] and result["gaps"][0]["start_ts"] == START
    assert len(result["rows"]) == (2 if loop else history.TRADE_PAGE_CAP)


def test_repeated_trade_id_with_different_observations_fails():
    first = trade("same", CUTOFF)
    fake = FakeKalshi(cut(), page(first), page({**first, "count_fp": "5.00"}))
    with pytest.raises(PredictionReadError) as error:
        read(fake)
    assert error.value.status == 502


def test_archive_candles_use_settlement_cutoff_not_bar_time_and_preserve_null():
    archived = {"ticker": TICKER, "settlement_ts": iso(START - 86401)}
    values = dict.fromkeys(("open", "high", "low", "close"), None)
    fake = FakeKalshi(cut(), {"market": archived}, candles(candle(START + 60, True, price=values, volume="0.00")))
    result = read(fake, "candles", period_minutes="1")
    assert result["rows"] == [
        {"at_ms": (START + 60) * 1000, "open": None, "high": None, "low": None, "close": None, "volume": "0"}
    ]
    assert result["sources"] == ["historical"] and result["complete"]
    assert result["gaps"]
    assert fake.calls[-1][0] == f"/historical/markets/{TICKER}/candlesticks"


def test_historical_only_market_falls_back_from_live_metadata_404():
    missing = PredictionReadError(404, "prediction_not_found", "Not found.")
    fake = FakeKalshi(cut(), missing, {"market": {"ticker": TICKER}}, candles())
    result = read(fake, "candles")
    assert result["rows"] == [] and result["first_ms"] is result["last_ms"] is None
    assert result["sources"] == ["historical"] and result["gaps"]
    assert [call[0] for call in fake.calls[1:3]] == ["/markets/" + TICKER, "/historical/markets/" + TICKER]


def test_unsettled_market_reads_live_candles_even_for_old_bars(monkeypatch):
    monkeypatch.setattr(history, "CANDLE_PAGE_PERIODS", 2)
    fake = FakeKalshi(
        {"market_settled_ts": iso(START + 90000), "trades_created_ts": iso(START + 5000)},
        {"market": {"ticker": TICKER, "event_ticker": "EVENT", "settlement_ts": None}},
        {"event": {"event_ticker": "EVENT", "series_ticker": "SERIES"}},
        candles(candle(START + 60), candle(START + 120)),
        candles(candle(START + 120), candle(START + 180)),
    )
    result = read(fake, "candles", period_minutes="1", end_ts=str(START + 240))
    assert result["sources"] == ["live"]
    assert [(g["start_ts"], g["end_ts"]) for g in result["gaps"]] == [(START, START + 59), (START + 181, START + 240)]
    assert [r["at_ms"] for r in result["rows"]] == [(START + i * 60) * 1000 for i in (1, 2, 3)]
    assert result["rows"][0]["close"] == "0.6"
    assert fake.calls[-1][0] == f"/series/SERIES/markets/{TICKER}/candlesticks"
    assert fake.calls[-1][1]["start_ts"] == fake.calls[-2][1]["end_ts"]


@pytest.mark.parametrize(
    "options",
    [
        {"end_ts": str(START + history.MAX_SECONDS + 1)},
        {"start_ts": "-3"},
        {"start_ts": "17e6"},
        {"resource": "fills"},
        {"provider": "polymarket"},
        {"resource": "trades", "period_minutes": "1"},
        {"resource": "candles", "period_minutes": "30"},
        {"resource": "candles", "period_minutes": "1", "end_ts": str(START + 6 * 86400)},
        {"url": "https://invalid.invalid"},
        {"end_ts": str(START)},
    ],
)
def test_invalid_range_and_query_never_contacts_provider(options):
    fake = FakeKalshi()
    with pytest.raises(PredictionReadError) as exc:
        read(fake, **options)
    assert exc.value.status == 400 and not fake.calls


def test_authenticated_history_export_and_fixture_mode(tmp_path, monkeypatch):
    import json

    from krellbot.data.kalshi_public import BASE_URL

    app = _build_app(tmp_path)
    headers = session(app)
    fake = FakeKalshi(cut(), page(), page())
    app.state.krellbot.prediction_transport = fake
    path = f"{BASE}/{TICKER}/history?provider=kalshi&resource=trades&start_ts={START}&end_ts={START + 600}"
    assert call(app, path, [HOST])[0] == 403
    assert call(app, path + "&provider=kalshi", headers)[0] == 400
    assert fake.calls == []
    status, response_headers, data = call(app, path, headers)
    assert status == 200 and response_headers["cache-control"] == "no-store"
    assert data["complete"] and data["origin"] == "Public" and data["rows"] == [] and data["gaps"]
    assert "depth" in data["limitations"][0]
    assert not (tmp_path / "ops.sqlite").exists()
    responses = {}
    from urllib.parse import urlencode

    for (subpath, params), payload in zip(fake.calls, [cut(), page(), page()]):
        responses[BASE_URL + subpath + ("?" + urlencode(params) if params else "")] = payload
    dest = tmp_path / "markets" / "kalshi"
    dest.mkdir(parents=True)
    (dest / "fixture.json").write_text(
        json.dumps({"observed_at_ms": START * 1000, "responses": responses}), encoding="utf-8"
    )
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    assert call(app, path, headers)[2]["origin"] == "Fixture"
    assert len(fake.calls) == 3


def test_history_export_cannot_drive_book_replay():
    from krellbot.predictions.replay import replay

    fake = FakeKalshi(
        cut(), {"market": {"ticker": TICKER, "settlement_ts": iso(START - 86401)}}, candles(candle(START + 60, True))
    )
    exported = read(fake, "candles", period_minutes="1")
    assert exported["format"] == "kalshi-public-history-v1" and exported["rows"]
    with pytest.raises(ValueError, match="Invalid recording format"):
        replay(exported, {})


@pytest.mark.parametrize(
    "response",
    [
        candles(candle(START - 1, True)),
        {"ticker": "OTHER", "candlesticks": []},
        candles(candle(START, True, volume=1.3)),
    ],
)
def test_wrong_market_range_or_floating_provider_volume_refused(response):
    fake = FakeKalshi(cut(), {"market": {"ticker": TICKER, "settlement_ts": iso(START - 86401)}}, response)
    with pytest.raises(PredictionReadError) as exc:
        read(fake, "candles")
    assert exc.value.status == 502
