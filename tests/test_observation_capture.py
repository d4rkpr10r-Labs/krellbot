"""Deterministic, restartable watchlist capture with no network or execution."""

import pytest

from krellbot.application.capture import CaptureService
from krellbot.application.observation_store import ObservationStore
from krellbot.application.watchlist import change_watchlist
from tests.test_prediction_record_replay import NOW, observation, recording


def watch(home, count=1):
    for n in range(count):
        change_watchlist(
            home, {"action": "save", "provider": "kalshi", "market_id": f"KX-{n}", "title": f"Question {n}"}
        )


def sample(key, at, *, close=3600_000, rules="rules v1"):
    frame = observation(at)
    frame["market"]["id"]["market_ticker"] = key
    frame["market"]["rules_primary"] = rules
    frame["market"]["close_ts_ms"] = NOW + close
    return {**recording(frame), "market_id": key}


def test_ten_watched_markets_stay_in_budget_across_restart_and_freeze(tmp_path):
    from krellbot.application import live_gate

    watch(tmp_path, 10)
    live_gate.engage_kill(tmp_path, reason="offline", now=1)
    calls = []

    def read(home, provider, market):
        calls.append((provider, market))
        return sample(market, NOW)

    for expected in (4, 4, 2, 0):
        svc = CaptureService(tmp_path, reader=read, clock_ms=lambda: NOW)
        result = svc.run_once({"kalshi": 4, "polymarket": 1})
        assert result["captured"] == expected
        assert result["attempts"]["kalshi"] <= 4
    assert len(calls) == len(set(calls)) == 10
    assert not (tmp_path / "ops.sqlite").exists()
    for _, key in calls:
        (row,) = ObservationStore(tmp_path).history("kalshi", key)
        assert row["sequence"] == 1 and row["gap"] is None and row["sample"] == sample(key, NOW)


def test_priority_expiry_and_revisions(tmp_path):
    watch(tmp_path, 2)
    clock = NOW

    def read(home, provider, key):
        return sample(
            key, clock, close=90_000 if key == "KX-1" else 3600_000, rules="old" if clock == NOW else "revision"
        )

    service = CaptureService(tmp_path, reader=read, clock_ms=lambda: clock)
    assert service.run_once({"kalshi": 2})["captured"] == 2
    clock += 15_000
    result = service.run_once({"kalshi": 1})
    assert result["captured"] == 1 and result["backlog"]["kalshi"] == 1
    store = ObservationStore(tmp_path)
    rows = store.history("kalshi", "KX-1")
    assert len(rows) == 2 and rows[0]["rules_digest"] != rows[1]["rules_digest"]
    assert rows[1]["sequence"] == 2 and rows[1]["observed_ms"] == clock
    assert len(store.history("kalshi", "KX-0")) == 1
    assert service.recording("kalshi", "KX-1")["observations"] == [r["sample"]["observations"][0] for r in rows]


def test_error_and_missed_periods_record_gaps_without_replaying_stale_depth(tmp_path):
    watch(tmp_path)
    clock = NOW

    def read(home, provider, key):
        if clock == NOW:
            raise TimeoutError("private account path")
        return sample(key, clock)

    svc = CaptureService(tmp_path, reader=read, clock_ms=lambda: clock)
    assert svc.run_once({"kalshi": 1})["gaps"] == 1
    clock += 90_000
    assert svc.run_once({"kalshi": 1})["captured"] == 1
    a, b = ObservationStore(tmp_path).history("kalshi", "KX-0")
    assert a["gap"] == "read_failed" and a["sample"] is None
    assert b["sequence"] == 2 and b["gap"] == "missed_interval"
    assert len(svc.recording("kalshi", "KX-0")["observations"]) == 1
    assert "private" not in str(a)


def test_store_deduplicates_and_rejects_backdated_sequence(tmp_path):
    store = ObservationStore(tmp_path)

    def append(at):
        return store.append(
            "spot-kraken",
            "BTCUSD",
            sample={"bids": []},
            observed_ms=at,
            rules_digest=None,
            next_due_ms=at + 10_000,
            expires_ms=None,
        )

    assert append(NOW)
    assert not append(NOW)
    assert not append(NOW - 1)
    assert len(store.history("spot-kraken", "BTCUSD")) == 1


@pytest.mark.parametrize("budget", [{"kalshi": True}, {"polymarket": -1}, {"other": 1}])
def test_limits_fail_closed(tmp_path, budget):
    with pytest.raises(ValueError):
        CaptureService(tmp_path).run_once(budget)


def test_authenticated_capture_polymarket_and_zero_kalshi_budget(tmp_path, monkeypatch):
    from tests.test_markets_read_api import HOST, call, session
    from tests.test_ns06_api import _build_app
    from tests.test_polymarket_public_binary_markets import Transport

    watch(tmp_path)
    change_watchlist(tmp_path, {"action": "save", "provider": "polymarket", "market_id": "123", "title": "Question"})
    app = _build_app(tmp_path)
    headers = session(app)
    transport = Transport()
    app.state.krellbot.prediction_transport = transport
    monkeypatch.setattr("time.time_ns", lambda: NOW * 1_000_000)
    path = "/api/v1/prediction-watchlist/capture"

    def post(h, raw=b'{"polymarket":1}'):
        return call(
            app, path, [*h, ("Content-Type", "application/json"), ("Content-Length", str(len(raw)))], "POST", raw
        )

    assert post([HOST])[0] == 403 and not transport.urls
    assert post(headers[:-1])[0] == 403 and not transport.urls
    assert post(headers, b'{"polymarket":11}')[0] == 400 and not transport.urls
    status, _, result = post(headers)
    assert status == 200 and result["captured"] == 1
    assert result["backlog"] == {"kalshi": 1, "polymarket": 0}
    assert transport.urls
    (sample_row,) = ObservationStore(tmp_path).history("polymarket", "123")
    frame = sample_row["sample"]["observations"][0]
    assert frame["instrument"] and frame["instrument"] == frame["book"]["instrument"]
    assert call(app, path, [HOST])[0] == 403
    first, second = call(app, path, headers)[2]["items"]
    assert first["latest"] is None
    assert second["latest"]["observed_ms"] == NOW and second["latest"]["sequence"] == 1
    assert post(headers)[2]["attempts"]["polymarket"] == 0


def test_damaged_archive_never_becomes_an_empty_history_on_read_or_write(tmp_path):
    from tests.test_markets_read_api import call, session
    from tests.test_ns06_api import _build_app

    watch(tmp_path)
    app = _build_app(tmp_path)
    headers = session(app)
    path = "/api/v1/prediction-watchlist/capture"
    archive = tmp_path / "markets" / "observations-v1.sqlite3"
    archive.write_bytes(b"")
    assert call(app, path, headers)[0] == 503
    assert archive.read_bytes() == b""
    assert (
        call(
            app,
            path,
            [*headers, ("Content-Type", "application/json"), ("Content-Length", "12")],
            "POST",
            b'{"kalshi":0}',
        )[0]
        == 503
    )
    assert archive.read_bytes() == b""


def test_next_capture_rolls_back_a_crashed_write_and_resumes_the_sequence(tmp_path):
    import sqlite3
    from contextlib import closing

    from krellbot.application.capture import capture_coverage

    watch(tmp_path)
    clock = NOW

    def read(home, provider, key):
        return sample(key, clock)

    assert CaptureService(tmp_path, reader=read, clock_ms=lambda: clock).run_once({"kalshi": 1})["captured"] == 1
    crashed = tmp_path / "crashed"
    watch(crashed)
    archive = tmp_path / "markets" / "observations-v1.sqlite3"
    # A copy taken while a commit spills pages is what a crash leaves behind: partly
    # written pages and a hot journal that only a writable connection can roll back.
    with closing(sqlite3.connect(archive, isolation_level=None)) as writer:
        writer.execute("PRAGMA cache_size=1")
        writer.execute("BEGIN IMMEDIATE")
        writer.executemany(
            "INSERT INTO observation_v1 VALUES (?,?,?,?,?,?,?,?,?)",
            [
                ("kalshi", "KX-0", n, NOW + n, NOW + n, None, None, None, '{"pad":"%s"}' % ("x" * 4000))
                for n in range(2, 52)
            ],
        )
        for name in (archive.name, archive.name + "-journal"):
            (crashed / "markets" / name).write_bytes((archive.parent / name).read_bytes())
        writer.execute("ROLLBACK")
    journal = crashed / "markets" / (archive.name + "-journal")
    assert journal.read_bytes()[:1] not in (b"", b"\0")
    clock += 15_000
    assert CaptureService(crashed, reader=read, clock_ms=lambda: clock).run_once({"kalshi": 1})["captured"] == 1
    assert not journal.exists()
    rows = ObservationStore(crashed).history("kalshi", "KX-0")
    assert [(row["sequence"], row["observed_ms"]) for row in rows] == [(1, NOW), (2, clock)]
    (item,) = capture_coverage(crashed)["items"]
    assert item["latest"]["sequence"] == 2
