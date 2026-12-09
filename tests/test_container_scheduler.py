"""The container scheduler ticks on the systemd cadence and reports itself through a file.

A container has no systemd. ``krellbot service run --container`` is the
scheduler entry that a second container from the same image runs:

* ``krellbot tick`` hourly at :01 UTC, catching up once on start when the
  last tick is over an hour old (the tick timer's ``Persistent=true``);
* ``krellbot service heartbeat`` every 15 minutes (``*:00/15``, no catch-up);
* the tick's own per-venue lock, so a second loop or a manual tick never
  ticks a venue at the same time;
* a failed tick or check is logged and the loop goes on; SIGTERM lets the
  running tick finish, then stops with exit 0.

The loop writes ``<home>/service/scheduler_heartbeat.json`` (kind
``container``, the last tick and the last heartbeat). Paper health and
``krellbot doctor`` count a file under two hours old as an installed and
enabled scheduler, an older one as stale, and fall back to the OS units
otherwise. It is a file read: no listener and no route.

Every test uses an isolated home, a fake clock and sleep, and fakes for the
tick's fetch. No network, no OS scheduler, no subprocess.
"""

from __future__ import annotations

import json
import os
import signal
import sys
import threading
import time
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot.service import container, supervise

HOUR = 1_699_999_200  # an exact UTC hour, hh:00:00
assert HOUR % 3600 == 0

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="the container scheduler runs on Linux")


class FakeTime:
    """A clock that only moves when the loop sleeps."""

    def __init__(self, start: int) -> None:
        self.now = float(start)

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        assert seconds > 0, "the loop never busy-waits"
        self.now += seconds


def _heartbeat_file(home: Path) -> Path:
    return home / "service" / "scheduler_heartbeat.json"


def _write_heartbeat(home: Path, *, updated_at: int, last_tick: int | None = None, last_heartbeat: int | None = None):
    path = _heartbeat_file(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {
        "schema_version": "1",
        "kind": "container",
        "updated_at": updated_at,
        "last_tick": last_tick,
        "last_heartbeat": last_heartbeat,
    }
    path.write_text(json.dumps(body), encoding="utf-8")


def _read_heartbeat(home: Path) -> dict:
    return json.loads(_heartbeat_file(home).read_text(encoding="utf-8"))


def _run(home: Path, fake: FakeTime, *, until: int, tick=None, heartbeat=None):
    """Run the loop until the fake clock reaches ``until``; return (rc, calls, logs)."""

    calls: list[tuple[str, int]] = []
    logs: list[str] = []

    def default_tick() -> int:
        return 0

    def default_heartbeat() -> int:
        return 0

    def recorded(kind, fn):
        def call():
            calls.append((kind, int(fake.now)))
            return fn()

        return call

    rc = container.run_loop(
        home,
        tick=recorded("tick", tick or default_tick),
        heartbeat=recorded("heartbeat", heartbeat or default_heartbeat),
        clock=fake.clock,
        sleep=fake.sleep,
        stopping=lambda: fake.now >= until,
        log=logs.append,
    )
    return rc, calls, logs


def _times(calls, kind):
    return [ts for k, ts in calls if k == kind]


# ---- cadence -------------------------------------------------------------


def test_ticks_hourly_at_one_past_and_checks_every_fifteen_minutes(home):
    # The loop restarts at hh:00:30 after a tick ten minutes ago: no catch-up.
    _write_heartbeat(home, updated_at=HOUR - 600, last_tick=HOUR - 600)
    fake = FakeTime(HOUR + 30)

    rc, calls, _ = _run(home, fake, until=HOUR + 2 * 3600 + 30)

    assert rc == 0
    assert _times(calls, "tick") == [HOUR + 60, HOUR + 3600 + 60]
    assert _times(calls, "heartbeat") == [HOUR + 900 * k for k in range(1, 9)]


@pytest.mark.parametrize(
    ("last_tick_age", "catches_up"),
    [
        (None, True),  # never ticked
        (3601, True),  # over an hour old
        (3600, False),  # exactly an hour is not over
        (600, False),
    ],
)
def test_catches_up_once_on_start_when_the_last_tick_is_over_an_hour_old(home, last_tick_age, catches_up):
    start = HOUR + 120  # hh:02, so the next :01 slot is almost an hour away
    if last_tick_age is not None:
        _write_heartbeat(home, updated_at=start - last_tick_age, last_tick=start - last_tick_age)
    fake = FakeTime(start)

    _, calls, logs = _run(home, fake, until=HOUR + 1800)

    assert _times(calls, "tick") == ([start] if catches_up else [])
    assert any("catch" in line for line in logs) is catches_up


def test_a_recent_tick_in_the_journal_counts_as_the_last_tick(home):
    """A manual tick ten minutes ago is the last tick, even with no scheduler file."""

    start = HOUR + 120
    journal = home / "journal"
    journal.mkdir()
    record = {"ts": start - 600, "kind": "tick", "venue": "kraken", "pack": "p", "bar_ts": 0, "detail": {}}
    (journal / "manual.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    fake = FakeTime(start)

    _, calls, _ = _run(home, fake, until=HOUR + 1800)

    assert _times(calls, "tick") == []


def test_a_missed_slot_is_skipped_not_queued(home):
    """A tick that overruns several slots is followed by the next future slot only."""

    _write_heartbeat(home, updated_at=HOUR, last_tick=HOUR)
    fake = FakeTime(HOUR + 30)

    def slow_tick() -> int:
        fake.now += 3 * 3600  # this tick takes three hours
        return 0

    _, calls, _ = _run(home, fake, until=HOUR + 4 * 3600 + 120, tick=slow_tick)

    assert _times(calls, "tick") == [HOUR + 60, HOUR + 4 * 3600 + 60]


# ---- the heartbeat file --------------------------------------------------


def test_the_loop_records_kind_last_tick_and_last_heartbeat(home):
    fake = FakeTime(HOUR + 30)

    _, calls, _ = _run(home, fake, until=HOUR + 3600 + 30)

    body = _read_heartbeat(home)
    assert body["kind"] == "container"
    assert body["last_tick"] == _times(calls, "tick")[-1] == HOUR + 60
    assert body["last_heartbeat"] == _times(calls, "heartbeat")[-1] == HOUR + 3600
    assert body["updated_at"] == HOUR + 3600
    assert set(body) == {"schema_version", "kind", "updated_at", "last_tick", "last_heartbeat"}


def test_the_loop_marks_itself_alive_as_soon_as_it_starts(home):
    _write_heartbeat(home, updated_at=HOUR - 600, last_tick=HOUR - 600, last_heartbeat=HOUR - 900)
    fake = FakeTime(HOUR + 30)

    _run(home, fake, until=HOUR + 31)

    body = _read_heartbeat(home)
    assert body["updated_at"] == HOUR + 30
    assert body["last_tick"] == HOUR - 600, "a restart keeps the previous tick time"
    assert body["last_heartbeat"] == HOUR - 900


# ---- failures ------------------------------------------------------------


def test_a_failed_tick_or_check_is_logged_and_the_loop_goes_on(home):
    _write_heartbeat(home, updated_at=HOUR, last_tick=HOUR)
    fake = FakeTime(HOUR + 30)
    outcomes = iter([RuntimeError("venue said no with a secret-ish detail"), SystemExit(3), 1, 0])
    checks = iter([OSError("disk")] + [0] * 20)

    def flaky_tick() -> int:
        outcome = next(outcomes)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    def flaky_heartbeat() -> int:
        outcome = next(checks)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    rc, calls, logs = _run(home, fake, until=HOUR + 4 * 3600, tick=flaky_tick, heartbeat=flaky_heartbeat)

    assert rc == 0
    assert _times(calls, "tick") == [HOUR + 60 + 3600 * k for k in range(4)]
    assert len(_times(calls, "heartbeat")) == 15
    text = "\n".join(logs)
    assert "tick failed: RuntimeError" in text
    assert "heartbeat failed: OSError" in text
    assert "secret-ish" not in text, "only the exception type is logged"
    assert _read_heartbeat(home)["last_tick"] == HOUR + 60 + 3 * 3600


# ---- the tick lock -------------------------------------------------------


def _arm_paper_pack(home: Path) -> None:
    from krellbot.config import ArmedPack, Config, save_config

    pack = {
        "schema_version": 1,
        "id": "loop-pack",
        "version": "1.0.0",
        "label": "loop-pack",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 50}},
        "markets": [{"venue": "kraken", "pair": "SUIUSD"}],
    }
    path = home / "loop-pack.json"
    path.write_text(json.dumps(pack), encoding="utf-8")
    save_config(
        home,
        Config(
            armed=[
                ArmedPack(
                    pack_path=str(path),
                    pack_sha256="0" * 64,
                    pack_id="loop-pack",
                    pack_version="1.0.0",
                    venue="kraken",
                    pair="SUIUSD",
                    cap=Decimal(100),
                    stop=Decimal(5),
                    mode="paper",
                    starting_cash=Decimal(1000),
                    requires_license=False,
                    armed_at_ts=1,
                )
            ]
        ),
    )


class _SilentTransport:
    def get(self, url, headers=None):
        return {"error": [], "result": {}}

    def post(self, url, form, headers):
        return {"error": [], "result": {}}


def _tick_records(home: Path) -> list[dict]:
    records = []
    for path in sorted((home / "journal").glob("*.jsonl")) if (home / "journal").is_dir() else []:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                if rec.get("kind") == "tick":
                    records.append(rec)
    return records


def test_a_held_tick_lock_stops_the_loop_from_double_ticking(home, fresh_keyring, monkeypatch, capsys):
    """A manual tick or a second loop holds the venue's tick lock: the loop's tick does not run."""

    from krellbot.run.lock import TickLock

    _arm_paper_pack(home)
    fake = FakeTime(HOUR + 30)
    monkeypatch.setattr("krellbot.run._now_seconds", fake.clock)
    monkeypatch.setattr("krellbot.cli._now_seconds_tick", fake.clock)
    monkeypatch.setattr("krellbot.cli._default_fetch", lambda venue, pair, tf, transport: [])
    monkeypatch.setattr("krellbot.cli._default_transport", lambda: _SilentTransport())

    held = TickLock(home, "kraken")
    assert held.acquire()

    def sleep(seconds: float) -> None:
        held.release()  # the other tick finishes while the loop waits for :01
        fake.sleep(seconds)

    try:
        container.run_loop(
            home,
            tick=container.tick_command([]),
            heartbeat=lambda: 0,
            clock=fake.clock,
            sleep=sleep,
            stopping=lambda: fake.now >= HOUR + 61,
            log=lambda line: None,
        )
    finally:
        held.release()

    out = capsys.readouterr().out
    assert out.count("another tick running") == 1, "the catch-up tick on start found the lock held"
    assert len(_tick_records(home)) == 1, "only the :01 tick, after the lock was released, ticked"


# ---- freshness drives installed, enabled and stale ------------------------


NOW = HOUR + 5000


@pytest.mark.parametrize(
    ("age", "installed", "enabled"),
    [
        (0, True, True),
        (7199, True, True),  # under two hours: fresh
        (7200, True, False),  # two hours or more: stale
        (86400, True, False),
        (None, False, False),  # no file: the OS units decide
    ],
)
def test_heartbeat_freshness_drives_the_scheduler_status(home, age, installed, enabled):
    if age is not None:
        _write_heartbeat(home, updated_at=NOW - age, last_tick=NOW - age)

    status = supervise.effective_scheduler_status(
        home, write_root=home, supervisor=supervise.FakeSupervisor(enabled=True), now=NOW
    )

    assert (status["installed"], status["enabled"]) == (installed, enabled)
    os_shape = {"schema_version", "installed", "enabled", "last_error"}
    if age is None:
        assert set(status) == os_shape, "an OS scheduler keeps its closed shape"
    else:
        assert set(status) == os_shape | {"kind", "container"}
        assert status["kind"] == "container"


def test_a_stale_heartbeat_does_not_hide_an_installed_os_scheduler(home, monkeypatch):
    _write_heartbeat(home, updated_at=NOW - 86400)
    monkeypatch.setattr(supervise, "units_installed", lambda write_root: True)

    status = supervise.effective_scheduler_status(
        home, write_root=home, supervisor=supervise.FakeSupervisor(enabled=True), now=NOW
    )

    assert (status["installed"], status["enabled"]) == (True, True)
    assert "kind" not in status, "the OS units are the scheduler reported"


@pytest.mark.parametrize(
    "body",
    ["not json", json.dumps({"kind": "systemd", "updated_at": NOW}), json.dumps({"kind": "container"}), "[]"],
)
def test_an_unreadable_or_foreign_heartbeat_file_is_ignored(home, body):
    path = _heartbeat_file(home)
    path.parent.mkdir(parents=True)
    path.write_text(body, encoding="utf-8")

    status = supervise.effective_scheduler_status(
        home, write_root=home, supervisor=supervise.FakeSupervisor(enabled=True), now=NOW
    )

    assert (status["installed"], status["enabled"]) == (False, False)


@pytest.fixture
def paper_health(home):
    from tests.test_multi_venue_paper_status import _arm, _authenticated_headers, _bootstrap_session, _get, _write_pack
    from tests.test_ns06_api import _build_app

    _arm(
        home,
        _write_pack(home, pack_id="wave", venue="kraken", pair="SUIUSD"),
        venue="kraken",
        paper_balance=Decimal(1000),
    )
    app = _build_app(home)
    app.state.krellbot.clock = lambda: NOW
    app.state.krellbot.scheduler_supervisor = supervise.FakeSupervisor()
    app.state.krellbot.scheduler_write_root = home
    headers = _authenticated_headers(_bootstrap_session(app, "boot-test-token"))

    def read() -> dict:
        status, body = _get(app, "/api/v1/paper/health", headers=headers)
        assert status == 200
        return body

    return read


@pytest.mark.parametrize(
    ("age", "installed", "enabled"),
    [(60, True, True), (7200, True, False), (None, False, False)],
)
def test_paper_health_reads_the_container_scheduler_heartbeat(home, paper_health, age, installed, enabled):
    before = paper_health()
    if age is not None:
        _write_heartbeat(home, updated_at=NOW - age, last_tick=NOW - age)

    body = paper_health()

    assert body["scheduler_installed"] is installed
    assert body["scheduler_enabled"] is enabled
    assert body["scheduler_error"] is False
    # NOW is HOUR + 5000, so a fresh container's next check is HOUR + 2h at :01.
    assert body["next_check_at"] == (HOUR + 2 * 3600 + 60 if enabled else None)
    unchanged = {k: v for k, v in body.items() if not k.startswith("scheduler_") and k != "next_check_at"}
    assert unchanged == {k: v for k, v in before.items() if not k.startswith("scheduler_") and k != "next_check_at"}


def _doctor(home: Path) -> dict:
    from krellbot import doctor

    _rc, body = doctor.run(home=home, write_root=home, clock=lambda: NOW, time_source=lambda: NOW, as_json=True)
    return json.loads(body)


def test_doctor_counts_a_fresh_container_scheduler_as_installed(home, fresh_keyring):
    without = _doctor(home)
    _write_heartbeat(home, updated_at=NOW - 60, last_tick=NOW - 60)

    report = _doctor(home)

    assert without["service_installed"] is False
    assert report["service_installed"] is True
    assert not [w for w in report["warnings"] if "scheduler" in w]
    assert set(report) == set(without), "doctor's JSON keys stay stable"


def test_doctor_warns_when_the_container_scheduler_is_stale(home, fresh_keyring):
    _write_heartbeat(home, updated_at=NOW - 9000, last_tick=NOW - 9000)

    report = _doctor(home)

    assert report["service_installed"] is True
    assert [w for w in report["warnings"] if "container scheduler" in w and "stale" in w]


def test_doctor_text_names_the_container_scheduler(home, fresh_keyring):
    from krellbot import doctor

    _write_heartbeat(home, updated_at=NOW - 60)

    _rc, text = doctor.run(home=home, write_root=home, clock=lambda: NOW, time_source=lambda: NOW)

    assert "service installed: yes (container scheduler, last seen 60s ago)" in text.splitlines()


# ---- the entry point -----------------------------------------------------


def test_service_run_needs_the_container_flag(home, fresh_keyring, capsys):
    from krellbot import cli

    assert cli.main(["krellbot", "service", "run"]) == 2
    assert "krellbot service run --container" in capsys.readouterr().err


@pytest.mark.parametrize(
    "extra",
    [["--host", "0.0.0.0"], ["--", "--venue"], ["--", "--live"], ["--", "--venue", "kraken", "extra"]],
)
def test_service_run_refuses_unknown_options(home, fresh_keyring, capsys, extra):
    from krellbot import cli

    assert cli.main(["krellbot", "service", "run", "--container", *extra]) == 2
    assert "krellbot service run --container" in capsys.readouterr().err


def test_service_run_container_runs_the_tick_and_heartbeat_commands(home, monkeypatch):
    """The loop calls the same entry points the systemd units run, in this process."""

    from krellbot import cli

    captured: dict = {}

    def fake_run_loop(loop_home, **kwargs):
        captured.update(kwargs, home=loop_home)
        return 0

    monkeypatch.setattr(container, "run_loop", fake_run_loop)
    rc = cli.cmd_service(["run", "--container", "--", "--venue", "kraken", "--offline-candles", "candles.csv"])
    assert rc == 0
    assert captured["home"] == home

    seen: list[list[str]] = []
    monkeypatch.setattr(cli, "main", lambda argv: seen.append(list(argv)) or 0)
    assert captured["tick"]() == 0
    assert captured["heartbeat"]() == 0
    assert seen == [
        ["krellbot", "tick", "--venue", "kraken", "--offline-candles", "candles.csv"],
        ["krellbot", "service", "heartbeat"],
    ]


# ---- SIGTERM -------------------------------------------------------------


@posix_only
def test_sigterm_during_a_tick_lets_it_finish_then_stops_cleanly(home):
    fake = FakeTime(HOUR + 30)
    calls: list[str] = []

    def tick() -> int:
        calls.append("tick started")
        signal.raise_signal(signal.SIGTERM)
        calls.append("tick finished")
        return 0

    def heartbeat() -> int:
        calls.append("heartbeat")
        return 0

    previous = signal.getsignal(signal.SIGTERM)
    rc = container.main(["--container"], tick=tick, heartbeat=heartbeat, clock=fake.clock, sleep=fake.sleep)

    assert rc == 0
    assert calls == ["tick started", "tick finished"], "the catch-up tick ran to the end, and nothing after it"
    assert _read_heartbeat(home)["last_tick"] == HOUR + 30
    assert signal.getsignal(signal.SIGTERM) == previous, "the handler is put back"


@posix_only
def test_sigterm_wakes_the_loop_from_its_sleep(home):
    hit: list[int] = []

    def fallback(signum, frame):
        hit.append(signum)  # only if the loop failed to install its own handler

    previous = signal.signal(signal.SIGTERM, fallback)
    timer = threading.Timer(0.3, os.kill, args=(os.getpid(), signal.SIGTERM))
    try:
        _write_heartbeat(home, updated_at=int(time.time()), last_tick=int(time.time()))
        timer.start()
        started = time.monotonic()
        rc = container.main(["--container"], tick=lambda: 0, heartbeat=lambda: 0)
        elapsed = time.monotonic() - started
    finally:
        timer.cancel()
        restored = signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGTERM, previous)

    assert rc == 0
    assert elapsed < 10, f"the loop slept through SIGTERM ({elapsed:.1f}s)"
    assert hit == [], "the loop's own handler took the signal"
    assert restored is fallback


# ---- Operations → Scheduler and the diagnostic report ---------------------


@pytest.fixture
def workstation_read(home):
    """GET a session-gated read from a workstation whose clock is NOW."""

    from tests.test_multi_venue_paper_status import _authenticated_headers, _bootstrap_session, _get
    from tests.test_ns06_api import _build_app

    app = _build_app(home)
    app.state.krellbot.clock = lambda: NOW
    app.state.krellbot.scheduler_supervisor = supervise.FakeSupervisor()
    app.state.krellbot.scheduler_write_root = home
    headers = _authenticated_headers(_bootstrap_session(app, "boot-test-token"))

    def read(path: str) -> dict:
        status, body = _get(app, path, headers=headers)
        assert status == 200, body
        return body

    return read


def test_scheduler_route_reports_a_running_container_scheduler(home, workstation_read):
    _write_heartbeat(home, updated_at=NOW - 60, last_tick=NOW - 120, last_heartbeat=NOW - 60)

    body = workstation_read("/api/v1/scheduler")

    assert body["kind"] == "container"
    assert (body["installed"], body["enabled"], body["last_error"]) == (True, True, None)
    assert body["container"] == {
        "stale": False,
        "last_tick": NOW - 120,
        "next_tick": container.next_tick_at(NOW),
        "quiet_s": 120,
    }


def test_scheduler_route_reports_a_stale_container_scheduler(home, workstation_read):
    _write_heartbeat(home, updated_at=NOW - 3 * 3600, last_tick=NOW - 3 * 3600 - 30)

    body = workstation_read("/api/v1/scheduler")

    assert body["kind"] == "container"
    assert (body["installed"], body["enabled"]) == (True, False)
    assert body["container"] == {"stale": True, "last_tick": NOW - 3 * 3600 - 30, "next_tick": None, "quiet_s": 10830}


def test_a_stale_container_that_never_ticked_counts_quiet_time_from_its_last_sign_of_life(home, workstation_read):
    _write_heartbeat(home, updated_at=NOW - 4 * 3600)

    body = workstation_read("/api/v1/scheduler")

    assert body["container"]["last_tick"] is None
    assert body["container"]["quiet_s"] == 4 * 3600


def test_scheduler_route_keeps_the_os_shape_without_a_container_scheduler(home, workstation_read):
    body = workstation_read("/api/v1/scheduler")

    assert body == {"schema_version": "1", "installed": False, "enabled": False, "last_error": None}


def test_an_os_install_error_does_not_contradict_a_running_container_scheduler(home, workstation_read):
    supervise.set_last_error(home, "systemctl daemon-reload: [Errno 2] No such file or directory")
    _write_heartbeat(home, updated_at=NOW - 60, last_tick=NOW - 60)

    body = workstation_read("/api/v1/scheduler")

    assert body["last_error"] is None
    assert supervise.get_last_error(home), "the OS record itself is left alone"


def test_diagnostic_report_names_the_container_scheduler(home, workstation_read):
    without = workstation_read("/api/v1/diagnostics/report")["scheduler"]
    _write_heartbeat(home, updated_at=NOW - 60, last_tick=NOW - 60)

    report = workstation_read("/api/v1/diagnostics/report")

    assert without == {"installed": False, "enabled": False, "has_error": False}
    assert report["scheduler"] == {"installed": True, "enabled": True, "has_error": False, "kind": "container"}
