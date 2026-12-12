"""Paper health says when the hourly check next runs (``next_check_at``).

The installed scheduler's cadence decides it. The OS units fire at minute 1
of every local hour (``service.render``), and a container scheduler reports
its own next tick. It is null while nothing would check the run: no
scheduler installed, installed but not enabled, or a container scheduler
gone stale. Reading it never installs or enables anything.

It names no time the scheduler might not keep. Within an hour of a clock
change the platforms disagree about which minute 1 they keep (a repeated
1:01 AM fires once or twice, a skipped hour moves), so it is null there.
OS units another Krellbot folder installed check that folder's runs, not
this one's, so they name no time either. Nor do units whose owner file can't
be read or decoded: it claims nothing, and the rest of the health is as it was.

Every test uses an isolated home, a frozen app clock, a ``FakeSupervisor``
and the scheduler routes' own install and enable. No ``systemctl``,
``launchctl`` or ``schtasks`` process is spawned.
"""

from __future__ import annotations

import errno
import json
import os
import sys
import time
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot.service import container as kb_container
from krellbot.service.supervise import FakeSupervisor
from tests.test_multi_venue_paper_status import _arm, _write_pack
from tests.test_ns06_api import TEST_PORT, _build_app, _post_json, asgi_call

BOOT_TOKEN = "boot-next-check"
# 2026-12-08 13:30:00 UTC: not on an hour, so the next slot is unambiguous.
NOW = 1796736600
NEXT_UTC_SLOT = 1796738460  # 14:01:00 UTC

# America/New_York's and Australia/Lord_Howe's rules as POSIX TZ strings, so
# no time zone database is needed. New York's clocks go back at 2:00 EDT on
# 2026-11-01 (06:00 UTC) and forward at 2:00 EST on 2026-03-08 (07:00 UTC).
# Lord Howe's go back half an hour at 2:00 on 2027-04-04 (15:00 UTC).
NEW_YORK = "EST5EDT,M3.2.0,M11.1.0"
LORD_HOWE = "<+1030>-10:30<+11>-11,M10.1.0,M4.1.0"


class _Workstation:
    """One armed paper run behind a session, with a fake OS scheduler."""

    def __init__(self, home: Path, supervisor: FakeSupervisor) -> None:
        _arm(
            home,
            _write_pack(home, pack_id="wave", venue="kraken", pair="SUIUSD"),
            venue="kraken",
            paper_balance=Decimal(1000),
        )
        self.supervisor = supervisor
        self.app = _build_app(home, bootstrap_token=BOOT_TOKEN)
        state = self.app.state.krellbot
        state.clock = lambda: NOW
        state.scheduler_supervisor = supervisor
        state.scheduler_write_root = home / "user-home"
        state.scheduler_executable = sys.executable
        origin = ("Origin", f"http://127.0.0.1:{TEST_PORT}")
        status, _headers, body, cookies = _post_json(
            self.app, "/api/v1/session/bootstrap", {"token": BOOT_TOKEN}, headers=[origin]
        )
        assert status == 200, body
        cookie = next(c for c in cookies if c.startswith("krellbot_session=")).split(";", 1)[0]
        self.read_headers = [("Host", f"127.0.0.1:{TEST_PORT}"), origin, ("Cookie", cookie)]
        self.write_headers = [*self.read_headers, ("X-Krellbot-CSRF", json.loads(body)["csrf_token"])]

    def health(self) -> dict:
        status, _headers, body, _cookies = asgi_call(
            self.app, method="GET", path="/api/v1/paper/health", headers=self.read_headers
        )
        assert status == 200, body
        return json.loads(body)

    def scheduler(self, action: str) -> dict:
        status, _headers, body, _cookies = asgi_call(
            self.app,
            method="POST",
            path=f"/api/v1/scheduler/{action}",
            body=b"{}",
            headers=[*self.write_headers, ("Content-Type", "application/json")],
        )
        assert status == 200, body
        return json.loads(body)


@pytest.fixture
def workstation(home: Path, fresh_keyring) -> _Workstation:
    return _Workstation(home, FakeSupervisor())


@pytest.fixture
def local_zone():
    """Run with a POSIX TZ string, then restore the process zone."""
    if not hasattr(time, "tzset"):
        pytest.skip("time.tzset is POSIX-only")
    saved = os.environ.get("TZ")

    def use(zone: str) -> None:
        os.environ["TZ"] = zone
        time.tzset()

    yield use
    if saved is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = saved
    time.tzset()


def test_it_is_null_while_no_scheduler_is_installed(workstation):
    body = workstation.health()

    assert body["scheduler_installed"] is False
    assert body["next_check_at"] is None


def test_it_is_null_while_the_scheduler_is_installed_but_not_enabled(workstation):
    assert workstation.scheduler("install")["installed"] is True

    body = workstation.health()

    assert (body["scheduler_installed"], body["scheduler_enabled"]) == (True, False)
    assert body["next_check_at"] is None


def test_it_is_the_next_minute_past_a_local_hour_once_the_scheduler_is_on(workstation):
    workstation.scheduler("install")
    assert workstation.scheduler("enable")["enabled"] is True

    body = workstation.health()

    assert (body["scheduler_installed"], body["scheduler_enabled"]) == (True, True)
    next_check = body["next_check_at"]
    assert isinstance(next_check, int)
    assert NOW < next_check <= NOW + 3600
    local = time.localtime(next_check)
    assert (local.tm_min, local.tm_sec) == (1, 0), "the OS units fire at minute 1 of every local hour"


@pytest.mark.parametrize(
    ("zone", "expected"),
    [
        ("UTC0", NEXT_UTC_SLOT),  # 13:30 -> 14:01
        ("IST-5:30", 1796736660),  # 19:00 local -> 19:01 local, 13:31 UTC
        ("NPT-5:45", 1796739360),  # 19:15 local -> 20:01 local, 14:16 UTC
    ],
)
def test_the_hour_is_the_computers_own_local_hour(workstation, local_zone, zone, expected):
    local_zone(zone)
    workstation.scheduler("install")
    workstation.scheduler("enable")

    assert workstation.health()["next_check_at"] == expected


@pytest.mark.parametrize(
    ("zone", "now", "expected"),
    [
        # New York, 2026-11-01: clocks go back from 2:00 EDT to 1:00 EST.
        pytest.param(NEW_YORK, 1793503800, 1793505660, id="11:30 PM EDT, an ordinary hour: 12:01 AM EDT"),
        pytest.param(NEW_YORK, 1793507400, None, id="12:30 AM EDT: 1:01 AM comes twice"),
        pytest.param(NEW_YORK, 1793511000, None, id="1:30 AM EDT: the next 1:01 AM is the repeated one"),
        pytest.param(NEW_YORK, 1793514600, 1793516460, id="1:30 AM EST, after the change: 2:01 AM EST"),
        # New York, 2026-03-08: clocks go forward from 2:00 EST to 3:00 EDT.
        pytest.param(NEW_YORK, 1772951400, None, id="1:30 AM EST: 2:01 AM never comes"),
        pytest.param(NEW_YORK, 1772955000, 1772956860, id="3:30 AM EDT, after the change: 4:01 AM EDT"),
        # Lord Howe, 2027-04-04: clocks go back half an hour, from 2:00 to 1:30.
        pytest.param(LORD_HOWE, 1806763500, None, id="1:45 AM +11: an hour later reads 1:31 AM"),
        pytest.param(LORD_HOWE, 1806768900, 1806769860, id="2:45 AM +1030, after the change: 3:01 AM"),
    ],
)
def test_no_time_is_named_within_an_hour_of_a_clock_change(workstation, local_zone, zone, now, expected):
    local_zone(zone)
    workstation.scheduler("install")
    workstation.scheduler("enable")
    workstation.app.state.krellbot.clock = lambda: now

    body = workstation.health()

    assert (body["scheduler_installed"], body["scheduler_enabled"]) == (True, True)
    assert body["next_check_at"] == expected
    if expected is not None:
        local = time.localtime(expected)
        assert (local.tm_min, local.tm_sec) == (1, 0)


def test_units_another_krellbot_folder_installed_name_no_time_for_this_run(workstation, tmp_path_factory):
    from krellbot import service as kb_service

    other = tmp_path_factory.mktemp("another-krellbot-folder")
    write_root = workstation.app.state.krellbot.scheduler_write_root
    assert kb_service.install(home=other, executable=sys.executable, write_root=write_root) == 0
    workstation.supervisor.enabled = True

    body = workstation.health()

    assert body["next_check_at"] is None


def _all_but_next_check(body: dict) -> dict:
    return {key: value for key, value in body.items() if key != "next_check_at"}


def _claimed_by_this_home(workstation, local_zone) -> dict:
    """Install and enable, and read the health while this home's owner file claims the units."""
    local_zone("UTC0")
    workstation.scheduler("install")
    workstation.scheduler("enable")
    claimed = workstation.health()
    assert claimed["next_check_at"] == NEXT_UTC_SLOT, "this home's owner file claims the units"
    return claimed


def test_an_owner_file_that_cannot_be_decoded_names_no_time_and_changes_nothing_else(home, workstation, local_zone):
    claimed = _claimed_by_this_home(workstation, local_zone)
    owner = home / "service" / "owners" / "default.owner"
    assert b"krellbot_home=" in owner.read_bytes()
    # It still records this home, but it is no longer UTF-8.
    owner.write_bytes(owner.read_bytes() + b"\xff\xfe\n")

    body = workstation.health()

    assert body["next_check_at"] is None
    assert _all_but_next_check(body) == _all_but_next_check(claimed)


def test_an_owner_file_that_cannot_be_read_names_no_time_and_changes_nothing_else(workstation, local_zone, monkeypatch):
    claimed = _claimed_by_this_home(workstation, local_zone)
    # As on a folder this user may not search: the owner file's stat fails
    # with EACCES. Path.exists() reaches that stat through Path.stat up to
    # Python 3.13 (3.10's pathlib bound os.stat at import) and through
    # os.stat from 3.14, so both refuse.
    owner = os.path.join("service", "owners", "default.owner")
    real_os_stat = os.stat
    real_path_stat = Path.stat

    def refused(name: str) -> PermissionError:
        return PermissionError(errno.EACCES, os.strerror(errno.EACCES), name)

    def os_stat(path, *args, **kwargs):
        name = os.fspath(path) if isinstance(path, (str, os.PathLike)) else None
        if isinstance(name, str) and name.endswith(owner):
            raise refused(name)
        return real_os_stat(path, *args, **kwargs)

    def path_stat(self, *args, **kwargs):
        if str(self).endswith(owner):
            raise refused(str(self))
        return real_path_stat(self, *args, **kwargs)

    monkeypatch.setattr(os, "stat", os_stat)
    monkeypatch.setattr(Path, "stat", path_stat)

    body = workstation.health()

    assert body["next_check_at"] is None
    assert _all_but_next_check(body) == _all_but_next_check(claimed)


def test_a_check_due_this_very_second_is_not_the_next_one(workstation, local_zone):
    local_zone("UTC0")
    workstation.scheduler("install")
    workstation.scheduler("enable")
    workstation.app.state.krellbot.clock = lambda: NEXT_UTC_SLOT

    assert workstation.health()["next_check_at"] == NEXT_UTC_SLOT + 3600


def test_a_fresh_container_scheduler_reports_its_own_next_tick(home, workstation):
    kb_container.write_heartbeat(home, kb_container.SchedulerHeartbeat(updated_at=NOW - 60, last_tick=NOW - 60))

    body = workstation.health()

    assert (body["scheduler_installed"], body["scheduler_enabled"]) == (True, True)
    assert body["next_check_at"] == kb_container.next_tick_at(NOW) == NEXT_UTC_SLOT


def test_a_stale_container_scheduler_has_no_next_check(home, workstation):
    stale = NOW - kb_container.FRESH_SECONDS
    kb_container.write_heartbeat(home, kb_container.SchedulerHeartbeat(updated_at=stale, last_tick=stale))

    body = workstation.health()

    assert (body["scheduler_installed"], body["scheduler_enabled"]) == (True, False)
    assert body["next_check_at"] is None


@pytest.mark.parametrize(
    ("now", "wrote", "ticked", "expected"),
    [
        pytest.param(
            NOW, NOW - 10 * 60, NOW - 10 * 60, NEXT_UTC_SLOT, id="the loop wrote 10 minutes ago: its next tick"
        ),
        pytest.param(NOW, NOW - 45 * 60, NOW - 45 * 60, None, id="the loop has been silent 45 minutes: no time"),
        # Two heartbeat periods are 1800 seconds: one second short of them
        # still names the tick, and silence for all of them names none.
        pytest.param(NOW, NOW - 1799, NOW - 1799, NEXT_UTC_SLOT, id="silent 1799 seconds: its next tick"),
        pytest.param(NOW, NOW - 1800, NOW - 1800, None, id="silent 1800 seconds: no time"),
        # 13:59 UTC: the tick ran at 13:01 and the loop last wrote at 13:45.
        pytest.param(
            NOW + 29 * 60,
            NOW + 15 * 60,
            NOW - 29 * 60,
            NEXT_UTC_SLOT,
            id="58 minutes after its tick, 14 after its write",
        ),
    ],
)
def test_a_container_scheduler_names_its_next_tick_only_while_its_loop_keeps_writing(
    home, workstation, now, wrote, ticked, expected
):
    # The loop writes its heartbeat file at least every heartbeat period (15
    # minutes). Status still counts it enabled for two hours after its last
    # write, but one silent for half an hour may have stopped, so no time is
    # named for it. The last write decides, not the last tick.
    workstation.app.state.krellbot.clock = lambda: now
    kb_container.write_heartbeat(home, kb_container.SchedulerHeartbeat(updated_at=wrote, last_tick=ticked))

    body = workstation.health()

    assert (body["scheduler_installed"], body["scheduler_enabled"]) == (True, True), "under FRESH_SECONDS it reads on"
    assert body["next_check_at"] == expected


def test_the_owner_file_is_read_off_the_event_loop(workstation, local_zone, monkeypatch):
    # An owner file on a stalled network path, or a FIFO, must not block the
    # loopback server while paper health reads it.
    import asyncio

    from krellbot.service import supervise as kb_supervise

    _claimed_by_this_home(workstation, local_zone)
    real_resolve_owner = kb_supervise.resolve_owner
    on_the_loop: list[bool] = []

    def resolve_owner(home):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            on_the_loop.append(False)
        else:
            on_the_loop.append(True)
        return real_resolve_owner(home)

    monkeypatch.setattr(kb_supervise, "resolve_owner", resolve_owner)

    assert workstation.health()["next_check_at"] == NEXT_UTC_SLOT
    assert on_the_loop == [False]


def test_reading_it_never_installs_or_enables_the_scheduler(workstation):
    first = workstation.health()
    second = workstation.health()

    assert first["next_check_at"] is None and second["next_check_at"] is None
    assert workstation.supervisor.enable_calls == []
    assert workstation.supervisor.enabled is False
    assert not (workstation.app.state.krellbot.scheduler_write_root).exists()


def test_no_paper_run_has_no_next_check(home, fresh_keyring):
    app = _Workstation(home, FakeSupervisor(enabled=True))
    from krellbot import config

    saved = config.load_config(home)
    saved.armed = []
    config.save_config(home, saved)

    assert app.health() == {"schema_version": "1", "armed": False}
