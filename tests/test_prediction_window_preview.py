"""Kalshi price windows retain original evidence and cannot authorize paper fills."""

import hashlib
import json

from tests.test_kalshi_market_history import (
    BASE,
    HOST,
    START,
    TICKER,
    FakeKalshi,
    _build_app,
    call,
    candle,
    candles,
    cut,
    iso,
    page,
    session,
    trade,
)
from tests.test_ns06_api import asgi_call

URL = f"{BASE}/{TICKER}/history-window"
PREVIEW = f"{URL}?start_ts={START}&end_ts={START + 240}&period_minutes=1"


def sourced(home):
    app = _build_app(home)
    headers = session(app) + [("Content-Type", "application/json")]
    app.state.krellbot.prediction_transport = FakeKalshi(
        cut(),
        {"market": {"ticker": TICKER, "settlement_ts": iso(START - 86401)}},
        candles(candle(START + 60, True), candle(START + 120, True), candle(START + 240, True)),
        cut(),
        page(
            trade("first", START),
            trade("boundary", START + 60),
            trade("gap", START + 150),
            trade("last", START + 239),
            trade("edge", START + 240),
        ),
    )
    return app, headers


def test_preview_matches_archive_exactly_including_missing_candles_and_boundaries(tmp_path):
    app, headers = sourced(tmp_path)
    fake = app.state.krellbot.prediction_transport
    assert call(app, PREVIEW, [HOST])[0] == 403
    assert call(app, PREVIEW + "&period_minutes=1", headers)[0] == 400
    assert fake.calls == []
    status, response, preview = call(app, PREVIEW, headers)
    assert status == 200 and response["cache-control"] == "no-store"
    assert preview["trade_count"] == 5 and preview["candle_count"] == 3
    assert preview["unmatched_trades"] == 2 and preview["gap_count"] == 1
    assert preview["realism"] == "prices_only"
    assert not (tmp_path / "prediction-windows").exists()
    digest = preview["sha256"]
    before = len(fake.calls)
    payload = json.dumps({"sha256": digest}).encode()
    assert call(app, URL, [HOST], "POST", payload)[0] == 403
    assert call(app, URL, headers, "POST", payload)[2] == preview
    assert call(app, URL, headers, "POST", payload)[2] == preview
    assert len(fake.calls) == before
    path = tmp_path / "prediction-windows" / f"{digest}.json"
    raw = path.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == digest and len(raw) == preview["bytes"]
    data = json.loads(raw)
    assert data["alignment"] == [
        {"end_ms": (START + 60) * 1000, "trade_ids": ["first"]},
        {"end_ms": (START + 120) * 1000, "trade_ids": ["boundary"]},
        {"end_ms": (START + 240) * 1000, "trade_ids": ["last"]},
    ]
    assert data["unmatched"] == ["gap", "edge"]
    restored = _build_app(tmp_path)
    auth = session(restored)
    assert asgi_call(restored, method="GET", path=f"{URL}/{digest}", headers=auth)[2] == raw
    path.write_text("corrupt")
    assert call(app, URL, headers, "POST", payload)[0] == 409
    assert call(restored, f"{URL}/{digest}", auth)[0] == 409
    assert path.read_text() == "corrupt"


def test_confirmation_cannot_substitute_a_ticker_digest_or_payload(tmp_path):
    app, headers = sourced(tmp_path)
    digest = call(app, PREVIEW, headers)[2]["sha256"]
    payload = json.dumps({"sha256": digest}).encode()
    assert call(app, URL.replace(TICKER, "OTHER"), headers, "POST", payload)[0] == 409
    assert call(app, URL, headers, "POST", json.dumps({"sha256": "f" * 64}).encode())[0] == 409
    assert call(app, URL, headers, "POST", b'{"sha256":"bad","rows":[]}')[0] == 400
    assert not (tmp_path / "prediction-windows").exists()


def test_import_requires_csrf_unique_keys_and_current_session(tmp_path):
    app, headers = sourced(tmp_path)
    digest = call(app, PREVIEW, headers)[2]["sha256"]
    payload = json.dumps({"sha256": digest}).encode()
    assert call(app, URL, [(k, v) for k, v in headers if k != "X-Krellbot-CSRF"], "POST", payload)[0] == 403
    assert call(app, URL, headers, "POST", payload[:-1] + b"," + payload[1:])[0] == 400
    other = _build_app(tmp_path)
    auth = session(other) + [("Content-Type", "application/json")]
    assert call(other, URL, auth, "POST", payload)[0] == 409
    assert not (tmp_path / "prediction-windows").exists()


def test_digest_matching_non_object_is_rejected(tmp_path):
    app, headers = sourced(tmp_path)
    raw = b"[]"
    digest = hashlib.sha256(raw).hexdigest()
    root = tmp_path / "prediction-windows"
    root.mkdir()
    (root / f"{digest}.json").write_bytes(raw)
    assert call(app, f"{URL}/{digest}", headers)[0] == 409


def test_eviction_size_bound_and_missing_data(tmp_path, monkeypatch):
    from krellbot.application import price_window

    app = _build_app(tmp_path)
    headers = session(app) + [("Content-Type", "application/json")]

    def empty():
        return FakeKalshi(
            cut(),
            {"market": {"ticker": TICKER, "settlement_ts": iso(START - 86401)}},
            candles(),
            cut(),
            page(),
        )

    for i in range(9):
        app.state.krellbot.prediction_transport = empty()
        preview = call(app, PREVIEW.replace(str(START + 240), str(START + 240 + i)), headers)[2]
        if i == 0:
            payload = json.dumps({"sha256": preview["sha256"]}).encode()
            assert preview["uncovered_ms"] == [[START * 1000, (START + 240) * 1000]]
            assert preview["trade_count"] == preview["candle_count"] == 0
    assert call(app, URL, headers, "POST", payload)[0] == 409
    assert not (tmp_path / "prediction-windows").exists()
    monkeypatch.setattr(price_window, "_LIMIT", 1024)
    app.state.krellbot.prediction_transport = empty()
    assert call(app, PREVIEW, headers)[0] == 413
