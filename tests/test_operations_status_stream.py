"""An isolated browser may subscribe to whitelisted workstation health facts."""

from tests import test_prediction_market_workflow as events
from tests.test_markets_read_api import HOST, _build_app, call, session

BASE = "/api/v1/operations/status"
workstation = events.workstation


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
    _journal(tmp_path, json.dumps(tick).encode())
    result = call(app, BASE, headers)[2]
    assert result["schedule"]["enabled"] is None
    assert result["spot"][0]["health"] == "feed_error"
    # Deployments already shows each spot run's last check; the schedule is unknown here.
    assert result["spot"][0] == {
        "venue": spot.VENUE,
        "market": spot.PAIR,
        "health": "feed_error",
        "file_only": False,
        "next_ms": None,
    }
    assert "private" not in json.dumps(result)
    (tmp_path / "run").mkdir(exist_ok=True)
    (tmp_path / "run" / "prediction-runs.enabled").touch()
    # No database yet: no event runs, as the scheduler reads them.
    assert call(app, BASE, headers)[2]["events"] == []


def test_spot_health_reads_the_same_state_as_paper_health_for_the_run(tmp_path, monkeypatch):
    import json

    from krellbot import config
    from krellbot.service import supervise
    from tests import test_live_kill_switch_keeps_exits_and_stops as spot

    app = _build_app(tmp_path)
    app.state.krellbot.clock = lambda: 3_700
    headers = session(app)
    monkeypatch.setattr(
        supervise,
        "effective_scheduler_status",
        lambda *args, **kwargs: {"enabled": True, "installed": True, "last_error": None},
    )
    spot._arm(tmp_path, mode="paper")
    quiet = {"pair": spot.PAIR, "mode": "paper", "reason": "hold", "entry_qty": "0", "exit_qty": "0", "stop_qty": "0"}
    cases = {
        "checked": {},
        "refused": {"code": "store_error"},
        "stale_rules": {"metadata_refusal": "metadata_stale"},
        "blocked": {"kill_switch": True},
        "held": {"intent_refused": "daily_loss_limit"},
        "filled": {"entry_qty": "1"},
    }
    journal = tmp_path / "journal" / "1970-01.jsonl"
    journal.parent.mkdir(exist_ok=True)
    for expected, extra in cases.items():
        tick = {"kind": "tick", "venue": spot.VENUE, "pack": spot.PACK, "bar_ts": 3_600_000, "ts": 3605}
        journal.write_text(json.dumps({**tick, "detail": {**quiet, **extra}}) + "\n", encoding="utf-8")
        assert call(app, "/api/v1/paper/health", headers)[2]["state"] == expected
        assert call(app, BASE, headers)[2]["spot"][0]["health"] == expected, expected
    paused = config.load_config(tmp_path)
    paused.armed[0].entries_paused = True
    config.save_config(tmp_path, paused)
    assert call(app, "/api/v1/paper/health", headers)[2]["state"] == "paused"
    assert call(app, BASE, headers)[2]["spot"][0]["health"] == "paused"


def test_a_spot_check_dated_after_the_clock_reads_clock_error_with_no_next_check(tmp_path, monkeypatch):
    import json

    from tests import test_live_kill_switch_keeps_exits_and_stops as spot

    _scheduled(monkeypatch)
    app = _build_app(tmp_path)
    app.state.krellbot.clock = lambda: 3_700.9
    headers = session(app)
    spot._arm(tmp_path, mode="paper")
    journal = tmp_path / "journal" / "1970-01.jsonl"
    journal.parent.mkdir(exist_ok=True)
    detail = {"pair": spot.PAIR, "mode": "paper", "reason": "hold"}
    for ts, expected in ((3_700, ("checked", 7_260_000)), (3_701, ("clock_error", None))):
        tick = {"kind": "tick", "venue": spot.VENUE, "pack": spot.PACK, "bar_ts": 3_600_000, "ts": ts}
        journal.write_text(json.dumps({**tick, "detail": detail}) + "\n", encoding="utf-8")
        row = call(app, BASE, headers)[2]["spot"][0]
        assert (row["health"], row["next_ms"]) == expected, ts


def test_stream_stops_immediately_when_access_is_revoked(tmp_path):
    import asyncio

    from krellbot.api.operations_status import stream

    def snapshot():
        return {"schema_version": 1, "frozen": False}

    async def consume():
        allowed = True
        iterator = stream(snapshot, lambda: allowed, interval=0)
        assert (await anext(iterator)).startswith(b"retry: ")
        frame = await anext(iterator)
        assert b"event: status\r\n" in frame and b'"frozen":false' in frame
        allowed = False
        assert await anext(iterator, None) is None

    asyncio.run(consume())


class _Stream:
    """One stream request driven by hand: read what it sends, then hang up."""

    def __init__(self, app, headers):
        import asyncio

        self.sent = asyncio.Queue()
        self.gone = asyncio.Event()
        path = BASE + "/events"
        raw = [*headers, ("Accept", "text/event-stream")]
        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "server": ("127.0.0.1", 0),
            "client": ("127.0.0.1", 12345),
            "headers": [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in raw],
            "root_path": "",
        }
        self.task = asyncio.ensure_future(app(scope, self._receive, self.sent.put))

    async def _receive(self):
        await self.gone.wait()
        return {"type": "http.disconnect"}

    async def status(self):
        return (await self.sent.get())["status"]

    async def frame(self):
        while True:
            message = await self.sent.get()
            if b"data: " in message.get("body", b""):
                return message["body"]

    async def hang_up(self):
        import asyncio

        self.gone.set()
        await asyncio.wait_for(self.task, 5)


def _scheduled(monkeypatch):
    from krellbot.service import supervise

    monkeypatch.setattr(
        supervise,
        "effective_scheduler_status",
        lambda *args, **kwargs: {"enabled": True, "installed": True, "last_error": None, "kind": "container"},
    )


def _journal(home, *lines):
    """Write these raw lines, each ended by a newline, as the January 1970 journal."""
    path = home / "journal" / "1970-01.jsonl"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(b"".join(line + b"\n" for line in lines))


def test_a_stream_past_the_open_limit_is_refused_until_one_closes(tmp_path, monkeypatch):
    import asyncio

    from krellbot.api import operations_status

    _scheduled(monkeypatch)
    app = _build_app(tmp_path)
    headers = session(app)

    async def scenario():
        streams = [_Stream(app, headers) for _ in range(operations_status.MAX_STREAMS)]
        for stream in streams:
            assert await stream.status() == 200
            await stream.frame()
        extra = _Stream(app, headers)
        assert await extra.status() == 429
        await asyncio.wait_for(extra.task, 5)
        await streams[0].hang_up()
        again = _Stream(app, headers)
        assert await again.status() == 200
        for stream in (*streams[1:], again):
            await stream.hang_up()

    asyncio.run(asyncio.wait_for(scenario(), 60))


def test_a_revoked_session_ends_the_stream_before_the_next_push(tmp_path, monkeypatch):
    import asyncio

    from krellbot.api import operations_status

    _scheduled(monkeypatch)
    monkeypatch.setattr(operations_status, "INTERVAL_S", 60)
    app = _build_app(tmp_path)
    headers = session(app)

    async def scenario():
        stream = _Stream(app, headers)
        assert await stream.status() == 200
        await stream.frame()
        app.state.krellbot.sessions.clear()
        await asyncio.wait_for(stream.task, 5)

    asyncio.run(scenario())


def test_stopping_the_workstation_ends_an_open_stream(tmp_path, monkeypatch):
    import http.client
    import json
    import time

    from krellbot.api.serve import WorkstationServer

    _scheduled(monkeypatch)
    server = WorkstationServer(tmp_path, port=0, dist_dir=tmp_path / "dist")
    server.start()
    try:
        port = server.bound_port
        boot = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        boot.request(
            "POST",
            "/api/v1/session/bootstrap",
            json.dumps({"token": server.bootstrap_token}),
            {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"},
        )
        reply = boot.getresponse()
        cookie = reply.getheader("set-cookie").split(";")[0]
        reply.read()
        boot.close()
        live = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        live.request("GET", BASE + "/events", headers={"Accept": "text/event-stream", "Cookie": cookie})
        events = live.getresponse()
        assert events.status == 200
        while not events.fp.readline().startswith(b"data: "):
            pass
        thread = server._thread
        started = time.monotonic()
        server.stop()
        assert not thread.is_alive()
        assert time.monotonic() - started < 1.5
        live.close()
    finally:
        server.stop()


def test_shared_run_data_is_read_again_once_its_next_tick_has_passed(tmp_path, monkeypatch):
    from krellbot.api.operations_status import SharedStatus

    _scheduled(monkeypatch)
    state = _build_app(tmp_path).state.krellbot
    shared = SharedStatus()
    state.clock = lambda: 3610
    assert shared(state)["schedule"]["next_tick_ms"] == 3_660_000
    state.clock = lambda: 3650
    assert shared(state)["schedule"]["next_tick_ms"] == 3_660_000  # shared, at most ten seconds old
    state.clock = lambda: 3661
    assert shared(state)["schedule"]["next_tick_ms"] == 7_260_000


def test_a_paused_event_run_holding_a_position_keeps_its_place_in_the_rotation(workstation, monkeypatch):
    app, headers, _ = workstation
    _scheduled(monkeypatch)
    for run_id in ("held", "idle"):
        events.command(app, headers, "arm", **events.config("kalshi", run_id=run_id))
    filled = events.command(app, headers, "tick", run_id="held", request_id="first")
    assert filled["last_decision"]["status"] == "filled"
    for run_id in ("held", "idle"):
        events.command(app, headers, "pause", run_id=run_id)
    data = call(app, BASE, headers)[2]
    held, idle = data["events"]
    # The scheduler's own test: a paused run with a position is still checked.
    assert held["eligible"] is True and held["health"] == "checked"
    assert held["last_ms"] == filled["last_check_ms"]
    assert held["next_ms"] == data["schedule"]["next_tick_ms"] is not None
    assert idle == {
        "venue": "kalshi",
        "market": idle["market"],
        "eligible": False,
        "health": "paused",
        "last_ms": None,
        "next_ms": None,
    }


def _arm_events(home, *numbers):
    """Arm event runs ``run-N`` on markets ``EVENT-N``, none checked yet."""
    from krellbot.application import prediction_runs

    client = prediction_runs.PredictionRuns(home, {}, clock_ms=lambda: events.NOW)
    for n in numbers:
        client.command("arm", events.config("kalshi", run_id=f"run-{n}", market_id=f"EVENT-{n}"))
    return client


def _save_check(home, run_id, last_check_ms, decision=None):
    """Store a check of the run, as the scheduler saves one."""
    import json
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(home / "ops.sqlite")) as db:
        db.execute(
            "UPDATE prediction_runs SET payload=json_set(payload, '$.last_check_ms', ?, '$.last_decision', json(?))"
            " WHERE id=?",
            (last_check_ms, json.dumps(decision), run_id),
        )
        db.commit()


def test_a_check_saved_while_the_status_is_read_is_not_a_clock_error(tmp_path, monkeypatch):
    import json

    from krellbot.application import alerts
    from krellbot.service import supervise
    from tests import test_live_kill_switch_keeps_exits_and_stops as spot

    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    app = _build_app(tmp_path)
    clock = [3_700.0]
    app.state.krellbot.clock = lambda: clock[0]
    headers = session(app)
    spot._arm(tmp_path, mode="paper")
    _arm_events(tmp_path, 0)
    read_journal = alerts.read_journal_records

    def event_check_saved_during_the_scheduler_read(*args, **kwargs):
        clock[0] = 3_701.5
        _save_check(tmp_path, "run-0", 3_701_400)
        return {"enabled": True, "installed": True, "last_error": None, "kind": "container"}

    def spot_check_saved_during_the_journal_read(home):
        clock[0] = 3_702.5
        detail = {"pair": spot.PAIR, "mode": "paper", "reason": "hold"}
        tick = {"kind": "tick", "venue": spot.VENUE, "pack": spot.PACK, "bar_ts": 3_600_000, "ts": 3_702}
        _journal(tmp_path, json.dumps({**tick, "detail": detail}).encode())
        return read_journal(home)

    monkeypatch.setattr(supervise, "effective_scheduler_status", event_check_saved_during_the_scheduler_read)
    monkeypatch.setattr(alerts, "read_journal_records", spot_check_saved_during_the_journal_read)
    data = call(app, BASE, headers)[2]
    assert [(r["health"], r["last_ms"], r["next_ms"]) for r in data["events"]] == [("checked", 3_701_400, 7_260_000)]
    assert [(r["health"], r["next_ms"]) for r in data["spot"]] == [("checked", 7_260_000)]
    assert data["as_of_ms"] == 3_702_500


def test_spot_health_reads_the_journal_lines_paper_health_reads(tmp_path, monkeypatch):
    import json

    from tests import test_live_kill_switch_keeps_exits_and_stops as spot

    _scheduled(monkeypatch)
    app = _build_app(tmp_path)
    app.state.krellbot.clock = lambda: 3_700
    headers = session(app)
    spot._arm(tmp_path, mode="paper")
    detail = {"pair": spot.PAIR, "mode": "paper", "reason": "hold"}
    tick = {"kind": "tick", "venue": spot.VENUE, "pack": spot.PACK, "bar_ts": 3_600_000, "ts": 3_601, "detail": detail}
    failed = {**tick, "ts": 3_605, "detail": {**detail, "reason": "fetch_error", "error": "upstream\u2028timeout"}}
    for lines in (
        (b"\xff not UTF-8", json.dumps(tick).encode()),
        # As journal.append writes it: the line separator is not escaped.
        (json.dumps(tick).encode(), json.dumps(failed, ensure_ascii=False).encode()),
    ):
        _journal(tmp_path, *lines)
        state = call(app, "/api/v1/paper/health", headers)[2]["state"]
        assert call(app, BASE, headers)[2]["spot"][0]["health"] == state, lines


def test_a_journal_paper_health_cannot_read_leaves_spot_health_unknown_in_every_push(tmp_path, monkeypatch):
    import asyncio
    import json

    from krellbot.api import operations_status
    from tests import test_live_kill_switch_keeps_exits_and_stops as spot

    _scheduled(monkeypatch)
    monkeypatch.setattr(operations_status, "INTERVAL_S", 0.01)
    app = _build_app(tmp_path)
    app.state.krellbot.clock = lambda: 3_700
    headers = session(app)
    spot._arm(tmp_path, mode="paper")
    detail = {"pair": spot.PAIR, "mode": "paper", "reason": "hold"}
    tick = {"kind": "tick", "venue": spot.VENUE, "pack": spot.PACK, "bar_ts": 3_600_000, "ts": 3_605, "detail": detail}
    # Nested past the recursion limit: paper health's reader raises on this line.
    _journal(tmp_path, b"[" * 100_000, json.dumps(tick).encode())
    assert call(app, BASE, headers)[2]["spot"] is None

    async def scenario():
        stream = _Stream(app, headers)
        assert await stream.status() == 200
        for _ in range(2):
            assert b'"spot":null' in await stream.frame()
        await stream.hang_up()

    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_an_event_run_saved_before_it_was_funded_holds_nothing_and_hides_no_run(tmp_path, monkeypatch):
    from krellbot.execution import event_contracts

    _scheduled(monkeypatch)
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    app = _build_app(tmp_path)
    app.state.krellbot.clock = lambda: 3610
    headers = session(app)
    _arm_events(tmp_path, 0)
    # The workstation stops after saving the next run and before funding it.
    monkeypatch.setattr(event_contracts.PredictionPaperLedger, "fund", lambda self, owner, amount: None)
    client = _arm_events(tmp_path, 1)
    rows = call(app, BASE, headers)[2]["events"]
    assert [(r["market"], r["eligible"], r["health"], r["next_ms"]) for r in rows] == [
        ("EVENT-0", True, "waiting", 3_660_000),
        ("EVENT-1", True, "waiting", 3_660_000),
    ]
    client.command("pause", {"run_id": "run-1"})
    rows = call(app, BASE, headers)[2]["events"]
    assert [(r["eligible"], r["health"], r["next_ms"]) for r in rows] == [
        (True, "waiting", 3_660_000),
        (False, "paused", None),
    ]


def test_enabled_event_runs_with_no_run_stored_read_as_no_runs(tmp_path, monkeypatch):
    import sqlite3
    from contextlib import closing

    _scheduled(monkeypatch)
    app = _build_app(tmp_path)
    headers = session(app)
    (tmp_path / "run").mkdir(exist_ok=True)
    (tmp_path / "run" / "prediction-runs.enabled").touch()
    for table in ("unrelated (id INTEGER)", "prediction_runs (id TEXT PRIMARY KEY, payload TEXT NOT NULL)"):
        with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db:
            db.execute("CREATE TABLE " + table)
            db.commit()
        assert call(app, BASE, headers)[2]["events"] == [], table


def test_offline_event_feeds_leave_every_event_run_without_a_next_check(tmp_path, monkeypatch):
    _scheduled(monkeypatch)
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    app = _build_app(tmp_path)
    app.state.krellbot.clock = lambda: 3610
    headers = session(app)
    _arm_events(tmp_path, 0, 1)
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    data = call(app, BASE, headers)[2]
    assert data["schedule"]["offline"] is True and data["schedule"]["next_tick_ms"] == 3_660_000
    assert [(r["health"], r["next_ms"]) for r in data["events"]] == [("waiting", None), ("waiting", None)]


def test_an_event_check_dated_after_the_clock_hides_every_event_estimate(tmp_path, monkeypatch):
    _scheduled(monkeypatch)
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    app = _build_app(tmp_path)
    app.state.krellbot.clock = lambda: 3610
    headers = session(app)
    _arm_events(tmp_path, 0, 1)
    _save_check(tmp_path, "run-0", 3_610_001)
    rows = call(app, BASE, headers)[2]["events"]
    assert [(r["health"], r["last_ms"], r["next_ms"]) for r in rows] == [
        ("clock_error", None, None),
        ("waiting", None, None),
    ]


def test_an_event_run_overdue_in_the_rotation_or_refused_reads_so(tmp_path, monkeypatch):
    _scheduled(monkeypatch)
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    app = _build_app(tmp_path)
    app.state.krellbot.clock = lambda: 10_000
    headers = session(app)
    _arm_events(tmp_path, 0, 1)
    # Two runs and two checks a tick: a check more than two ticks old is overdue.
    _save_check(tmp_path, "run-0", 10_000_000 - 7_200_001)
    _save_check(tmp_path, "run-1", 9_000_000, {"status": "refused", "reason": "stale_book"})
    assert [r["health"] for r in call(app, BASE, headers)[2]["events"]] == ["stale", "refused"]


def test_a_session_revoked_during_the_read_gets_no_push():
    import asyncio

    from krellbot.api.operations_status import stream

    allowed = [True]

    def snapshot():
        allowed[0] = False  # The session ends while the runs are read.
        return {"schema_version": 1, "frozen": False}

    async def consume():
        iterator = stream(snapshot, lambda: allowed[0], interval=0)
        assert (await anext(iterator)).startswith(b"retry: ")
        assert await anext(iterator, None) is None

    asyncio.run(consume())


def test_each_push_reads_the_freeze_while_run_data_is_shared(tmp_path, monkeypatch):
    from krellbot.api.operations_status import SharedStatus
    from krellbot.application import live_gate

    _scheduled(monkeypatch)
    state = _build_app(tmp_path).state.krellbot
    shared = SharedStatus()
    state.clock = lambda: 3610
    assert shared(state)["frozen"] is False
    live_gate.engage_kill(tmp_path, reason="synthetic freeze", now=3610)
    state.clock = lambda: 3611
    again = shared(state)
    assert again["frozen"] is True and again["as_of_ms"] == 3_610_000  # the run data is shared
