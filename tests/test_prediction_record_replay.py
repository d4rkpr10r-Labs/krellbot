"""Replay recorded provider observations through the workstation and real paper ledger."""

import copy
import json

import pytest

from krellbot.predictions.kalshi import KalshiPublic
from krellbot.predictions.replay import FORMAT, replay
from tests.fakes.fake_kalshi import FakeKalshi, binary_market
from tests.test_markets_read_api import BASE, HOST, call, session
from tests.test_ns06_api import _build_app
from tests.test_polymarket_public_binary_markets import NOW, Transport

TICKER = "KXTEST-26DEC-T42"
PATH = "/api/v1/prediction-replay"


def observation(at, *, finalized=False):
    row = binary_market(status="finalized", result="yes") if finalized else binary_market()
    market = KalshiPublic(FakeKalshi({"market": row}), clock_ms=lambda: at).get_paper_market(TICKER)

    def level(price):
        return [{"price": price, "quantity": "10"}]

    return {
        "captured_at_ms": at,
        "market": market.to_dict(),
        "fees": None if finalized else {"fee_type": "quadratic", "multiplier": "1"},
        "book": None
        if finalized
        else {
            "observed_at_ms": at,
            "yes_bids": level("0.40"),
            "yes_asks": level("0.50"),
            "no_bids": level("0.50"),
            "no_asks": level("0.60"),
        },
    }


def recording(*frames):
    return {
        "format": FORMAT,
        "provider": "kalshi",
        "market_id": TICKER,
        "source": "Fixture",
        "observations": list(frames),
    }


def strategy(**extra):
    return {
        "source": "Synthetic dated forecast",
        "capital": "100",
        "quantity": "2",
        "minimum_edge": "0.02",
        "probability_yes": "0.90",
        "as_of_ms": NOW - 1000,
        "expires_at_ms": NOW + 120000,
        **extra,
    }


def test_replay_auth_isolation_and_identical_decisions_for_identical_recordings(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    hdr = session(app)
    payload = json.dumps(
        {
            "recording": recording(observation(NOW), observation(NOW + 1000), observation(NOW + 2000, finalized=True)),
            "strategy": strategy(),
        }
    ).encode()
    monkeypatch.setattr("urllib.request.build_opener", lambda *a, **k: pytest.fail("network during replay"))
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert call(app, PATH, [HOST], "POST", payload)[0] == 403
    assert call(app, PATH, hdr[:-1], "POST", payload)[0] == 403
    assert call(app, PATH, hdr, "POST", b"x" * (2 * 1024**2 + 1))[0] == 413
    status, _, body = call(app, PATH, hdr, "POST", payload)
    assert status == 200, body
    assert body["label"] == "Replay of recorded data" and body["source"] == "Fixture"
    assert [e["status"] for e in body["events"]] == ["waiting", "filled", "settled"]
    assert body["events"][1]["order"]["filled"] == "2"
    assert body["account"]["cash"] == "100.965" and body["account"]["fees"] == "0.035"
    assert body["sha256"] and body["strategy_sha256"] and not body["pending_at_end"]
    assert call(app, PATH, hdr, "POST", payload)[2] == body
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before


def test_missing_fees_and_gaps_do_not_create_fills():
    a, b = observation(NOW), observation(NOW + 61000)
    result = replay(recording(a, b), strategy())
    assert [e["status"] for e in result["events"]] == ["waiting", "waiting"]
    assert result["gaps_over_60s"] == 1 and result["pending_at_end"] and not result["account"]["orders"]
    a["fees"] = b["fees"] = None
    result = replay(recording(a, b), strategy())
    assert {e["reason"] for e in result["events"]} == {"fee_schedule_unavailable"}
    assert result["account"]["cash"] == "100" and not result["account"]["orders"]


def test_replay_rejects_future_data_mixed_markets_and_invalid_kalshi_ladders():
    a, b = observation(NOW), observation(NOW + 1000)
    with pytest.raises(ValueError, match="strictly increasing"):
        replay(recording(b, a), strategy())
    with pytest.raises(ValueError, match="forecast"):
        replay(recording(a, b), strategy(as_of_ms=NOW + 10))
    for key, value in (
        ("market", {"observed_at_ms": NOW + 1}),
        ("book", {"observed_at_ms": NOW + 1}),
        ("book", {"no_bids": []}),
    ):
        altered = copy.deepcopy(a)
        altered[key].update(value)
        with pytest.raises(ValueError):
            replay(recording(altered, b), strategy())
    with pytest.raises(ValueError, match="identity"):
        replay({**recording(a, b), "market_id": "DIFFERENT"}, strategy())


def test_capture_real_polymarket_books_and_replay_native_no_depth(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    hdr = session(app)
    transport = Transport()
    app.state.krellbot.prediction_transport = transport
    monkeypatch.setattr("time.time_ns", lambda: NOW * 1000000)
    path = BASE + "/123/observation?provider=polymarket"
    assert call(app, path, [HOST])[0] == 403 and not transport.urls
    status, _, data = call(app, path, hdr)
    assert status == 200, data
    frame = data["observations"][0]
    assert data["market_id"] == "123" and data["source"] == "Polymarket public data"
    assert frame["fees"] == {"rate": "0.05"}
    assert frame["book"]["no_asks"] == [] and frame["book"]["yes_bids"]
    assert data["observations"][0]["captured_at_ms"] == NOW
    next_frame = copy.deepcopy(frame)
    next_frame["captured_at_ms"] = next_frame["market"]["observed_at_ms"] = NOW + 1000
    next_frame["book"]["observed_at_ms"] = NOW + 1000
    data["observations"].append(next_frame)
    result = replay(data, strategy(probability_yes="0.05", quantity="5"))
    assert [e["status"] for e in result["events"]] == ["no_trade", "no_trade"]
    assert result["provider"] == "polymarket" and result["account"]["cash"] == "100" and not result["account"]["orders"]
