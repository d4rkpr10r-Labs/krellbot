"""An isolated browser may subscribe to whitelisted workstation health facts."""

from tests.test_markets_read_api import HOST, _build_app, call, session

BASE = "/api/v1/operations/status"


def test_operations_summary_and_stream_require_a_session_and_matching_origin(tmp_path):
    app = _build_app(tmp_path)
    for path in (BASE, BASE + "/events"):
        assert call(app, path, [HOST])[0] == 403
    headers = session(app)
    for path in (BASE, BASE + "/events"):
        assert call(app, path + "?extra=true", headers)[0] == 400
    assert call(app, BASE + "/events", headers)[0] == 406


def test_last_checks_and_two_slot_rotation_match_scheduler_without_remote_reads(tmp_path, monkeypatch):
    import json
    import sqlite3
    from contextlib import closing

    from krellbot.application import prediction_runs
    from krellbot.service import supervise
    from tests import test_prediction_market_workflow as events

    app = _build_app(tmp_path)
    app.state.krellbot.clock = lambda: 3610
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    monkeypatch.setattr(
        supervise,
        "effective_scheduler_status",
        lambda *args, **kwargs: {"enabled": True, "installed": True, "last_error": None, "kind": "container"},
    )
    client = prediction_runs.PredictionRuns(tmp_path, {}, clock_ms=lambda: events.NOW)
    for n in range(4):
        run = events.config("kalshi", run_id=f"private-{n}", market_id=f"EVENT-{n}")
        client.command("arm", run)
    client.command("pause", {"run_id": "private-3"})
    headers = session(app)
    code, response, data = call(app, BASE, headers)
    assert code == 200 and "no-store" in str(response)
    assert data["schedule"]["next_tick_ms"] == 3660000
    assert data["schedule"]["capacity"] == 2
    assert [r["next_ms"] for r in data["events"]] == [3660000, 3660000, 7260000, None]
    assert all(r["last_ms"] is None for r in data["events"])
    assert data["events"][-1]["health"] == "paused"
    app.state.krellbot.clock = lambda: 3610.456
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db:
        db.execute("UPDATE prediction_runs SET payload=json_set(payload, '$.last_check_ms', 3610123)")
        db.commit()
    fresh = call(app, BASE, headers)[2]
    assert fresh["events"][0]["last_ms"] == 3610123
    assert fresh["events"][0]["next_ms"] == 3660000
    (tmp_path / "run" / "prediction-runs.enabled").unlink()
    assert call(app, BASE, headers)[2]["events"] is None
    text = json.dumps(data)
    for secret in ("private", "deterministic fixture forecast", "capital", str(tmp_path)):
        assert secret not in text


def test_spot_health_and_faults_do_not_expose_provider_or_local_details(tmp_path, monkeypatch):
    import json

    from krellbot import journal
    from krellbot.service import supervise
    from tests import test_live_kill_switch_keeps_exits_and_stops as spot

    app = _build_app(tmp_path)
    app.state.krellbot.clock = lambda: 3_700
    headers = session(app)

    def broken(*args, **kwargs):
        raise OSError("private scheduler data")

    monkeypatch.setattr(supervise, "effective_scheduler_status", broken)
    spot._arm(tmp_path, mode="paper")
    tick = {
        "kind": "tick",
        "venue": spot.VENUE,
        "pack": spot.PACK,
        "bar_ts": 3600000,
        "ts": 3605,
        "detail": {"pair": spot.PAIR, "mode": "paper", "reason": "fetch_error", "raw": "private provider data"},
    }
    monkeypatch.setattr(journal, "read_records_lenient", lambda _: [tick])
    result = call(app, BASE, headers)[2]
    assert result["schedule"]["enabled"] is None
    assert result["spot"][0]["health"] == "feed_error"
    assert result["spot"][0]["last_ms"] == 3_605_000
    assert "private" not in json.dumps(result)
    (tmp_path / "run").mkdir(exist_ok=True)
    (tmp_path / "run" / "prediction-runs.enabled").touch()
    assert call(app, BASE, headers)[2]["events"] is None


def test_stream_stops_immediately_when_access_is_revoked(tmp_path):
    import asyncio

    from krellbot.api.operations_status import stream

    def snapshot():
        return {"schema_version": 1, "frozen": False}

    async def consume():
        allowed = True
        iterator = stream(snapshot, lambda: allowed, interval=0)
        assert '"frozen":false' in await anext(iterator)
        allowed = False
        assert await anext(iterator, None) is None

    asyncio.run(consume())
