"""Provider data timing stays separate from simulated cadence gates."""

import json

import pytest

from tests.test_ns06_jobs import _bootstrap_session, _build_app
from tests.test_pack_evidence_binding import _get, _read_headers
from tests.test_polymarket_public_binary_markets import NOW
from tests.test_stream_snapshots import frames


def _books(home, mode, clock, *, drop=False):
    from krellbot.application.observation_measurements import MeasuredBooks
    from krellbot.data.stream_snapshots import StreamBooks

    def receive(*args):
        if drop:
            raise OSError
        return json.dumps(frames()[2][3]).encode(), clock[0] - 10

    return MeasuredBooks(home, mode, StreamBooks(receive, mode="stream", clock_ms=lambda: clock[0]), fixture=True)


def _read(worker, clock, key="BTC-USD", age=100):
    clock[0] += 15_000

    def rest():
        return {
            "venue": "coinbase",
            "pair": key,
            "observed_ms": clock[0] - age,
            "status": "observed",
            "schema_version": "1",
        }

    return worker.read("coinbase", key, rest)


def test_matching_thirty_complete_pairs_only_and_failed_auto_stream_falls_back_once(home):
    from krellbot.application.observation_measurements import report

    clock = [NOW]
    for i in range(29):
        assert _read(_books(home, "compare", clock), clock)["schema_version"] == "1"
    auto = _books(home, "auto", clock)
    assert _read(auto, clock)["schema_version"] == "1"
    _read(_books(home, "compare", clock), clock)
    assert _read(auto, clock)["schema_version"] == "stream/1"
    assert _read(auto, clock, "ETH-USD")["schema_version"] == "1"
    assert report(home, clock[0])["items"] == []
    btc, eth = report(home, clock[0], fixture=True)["items"]
    assert btc["mode"] == "stream" and btc["pairs"] == 30
    assert btc["scope"] == "local_receipt" and btc["rest"]["p95_ms"] == 100 and btc["stream"]["p95_ms"] == 10
    assert eth["mode"] == "rest" and eth["stream"]["p95_ms"] is None
    failed = _books(home, "auto", clock, drop=True)
    assert _read(failed, clock)["schema_version"] == "1"
    assert _read(auto, clock)["schema_version"] == "1"
    btc = report(home, clock[0], fixture=True)["items"][0]
    assert btc["fallbacks"] == 1 and btc["stream"]["unknown"] == 1 and btc["stream"]["p95_ms"] is None


@pytest.mark.parametrize("reason", ["dropped", "old", "future", "tie", "stale_rest"])
def test_missing_expired_or_unmatched_data_never_select_stream(home, reason):
    clock = [NOW]
    working = _books(home, "compare", clock)
    for i in range(30):
        worker = _books(home, "compare", clock, drop=True) if reason == "dropped" and i == 15 else working
        _read(worker, clock, age={"tie": 10, "stale_rest": 20_000}.get(reason, 100))
    if reason == "old":
        clock[0] += 86_400_001
    if reason == "future":
        clock[0] -= 60_000
    assert _read(_books(home, "auto", clock), clock)["schema_version"] == "1"


def test_provider_report_session_gate_fixture_separation_and_no_private_error_echo(home):
    app = _build_app(home)
    _read(_books(home, "compare", [NOW]), [NOW])
    url = "/api/v1/observation-age"
    assert _get(app, url, [])[0] == 403
    auth = _read_headers(*_bootstrap_session(app))
    status, body = _get(app, url, auth)
    assert status == 200 and body["items"] == [] and body["source"] == "public_worker_v1"
    assert _get(app, url + "?fixture=1", auth)[0] == 400
    (home / "run" / "public-book-age-v1.json").write_text("secret!", encoding="utf8")
    status, body = _get(app, url, auth)
    assert status == 503 and "secret" not in json.dumps(body)


def test_kalshi_matches_local_receipt_to_local_receipt_not_http_date(home):
    from krellbot.application.observation_measurements import MeasuredBooks, report
    from krellbot.data.stream_snapshots import StreamBooks

    stream = StreamBooks(
        lambda *_: (json.dumps(frames()[0][3]).encode(), NOW - 10), clock_ms=lambda: NOW, mode="stream"
    )
    measured = MeasuredBooks(home, "compare", stream, fixture=True)
    measured.read(
        "kalshi",
        "KXBTC",
        lambda: {"provider": "kalshi", "market_id": "KXBTC", "observed_at_ms": NOW - 999, "received_at_ms": NOW - 5},
    )
    row = report(home, NOW, fixture=True)["items"][0]
    assert row["scope"] == "local_receipt" and row["rest"]["p95_ms"] == 5 and row["stream"]["p95_ms"] == 10


def test_damaged_report_keeps_auto_in_rest_and_preserves_evidence(home):
    clock = [NOW]
    auto = _books(home, "auto", clock)
    path = home / "run" / "fixture-book-age-v1.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text("unreadable", encoding="utf8")
    assert _read(auto, clock)["schema_version"] == "1"
    assert path.read_text(encoding="utf8") == "unreadable"
