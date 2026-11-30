"""The container scheduler: ``krellbot service run --container`` (plumbing).

A container has no systemd, launchd or task scheduler, so nothing would tick
a paper run. A second container from the workstation image runs this loop
instead, against the same ``/data`` home. It keeps the cadence of the OS
units in :mod:`krellbot.service.render`:

* ``krellbot tick`` every hour at :01 UTC (``OnCalendar=*:01``). On start it
  catches up once when the last tick is over an hour old, as the tick timer's
  ``Persistent=true`` does. A slot missed while a tick ran long is skipped,
  not queued.
* ``krellbot service heartbeat`` every 15 minutes (``*:00/15``). A missed
  check is not caught up on start (``Persistent=false``).

Both run in this process through ``krellbot.cli.main``, the same entry the
units run, so the tick takes its venue's tick lock: two loops, or a loop and
a manual tick, never tick a venue at the same time. A failed tick or check is
logged by exception type only and the loop goes on. SIGTERM (``docker stop``)
lets the running tick finish, then the loop exits 0.

The loop writes ``<home>/service/scheduler_heartbeat.json`` when it starts
and after every tick and check: ``kind`` ``container``, ``updated_at``,
``last_tick`` and ``last_heartbeat`` (unix seconds). Paper health and
``krellbot doctor`` read it (:func:`read_status`): under two hours old the
scheduler is installed and enabled, older it is stale. It is a file read: the
loop opens no listener and adds no route.
"""

from __future__ import annotations

import json
import signal
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from krellbot import paths as kb_paths

from . import render

HEARTBEAT_FILENAME = "scheduler_heartbeat.json"
SCHEMA_VERSION = "1"
KIND = "container"

TICK_PERIOD_SECONDS = 3600
TICK_OFFSET_SECONDS = 60  # :01, like OnCalendar=*-*-* *:01:00
HEARTBEAT_PERIOD_SECONDS = render.HEARTBEAT_SECONDS
FRESH_SECONDS = 2 * 3600  # doctor.TICK_STALE_SECONDS
MAX_SLEEP_SECONDS = 60  # re-read the clock at least once a minute

USAGE = "usage: krellbot service run --container [-- --venue NAME [--offline-candles CSV]]"
_TICK_OPTIONS = ("--venue", "--offline-candles")


@dataclass(frozen=True)
class SchedulerHeartbeat:
    """What the loop last wrote; times are unix seconds."""

    updated_at: int
    last_tick: int | None = None
    last_heartbeat: int | None = None


@dataclass(frozen=True)
class SchedulerStatus:
    """A container scheduler seen through its heartbeat file."""

    age_s: int
    fresh: bool
    updated_at: int
    last_tick: int | None


def heartbeat_path(home: Path) -> Path:
    """Where the loop records that it is alive."""
    return Path(home) / "service" / HEARTBEAT_FILENAME


def _optional_time(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def read_heartbeat(home: Path) -> SchedulerHeartbeat | None:
    """Return the loop's record, or None when it is missing, unreadable or not a container's."""
    try:
        body = json.loads(heartbeat_path(home).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(body, dict) or body.get("kind") != KIND:
        return None
    updated_at = _optional_time(body.get("updated_at"))
    if updated_at is None:
        return None
    return SchedulerHeartbeat(
        updated_at=updated_at,
        last_tick=_optional_time(body.get("last_tick")),
        last_heartbeat=_optional_time(body.get("last_heartbeat")),
    )


def read_status(home: Path, *, now: int) -> SchedulerStatus | None:
    """Return the container scheduler's age and freshness, or None when there is none."""
    record = read_heartbeat(home)
    if record is None:
        return None
    age = max(0, int(now) - record.updated_at)
    return SchedulerStatus(
        age_s=age, fresh=age < FRESH_SECONDS, updated_at=record.updated_at, last_tick=record.last_tick
    )


def write_heartbeat(home: Path, record: SchedulerHeartbeat) -> None:
    """Atomically replace the loop's record. Raises ``OSError`` when it cannot."""
    path = heartbeat_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {
        "schema_version": SCHEMA_VERSION,
        "kind": KIND,
        "updated_at": int(record.updated_at),
        "last_tick": record.last_tick,
        "last_heartbeat": record.last_heartbeat,
    }
    kb_paths.atomic_write(path, (json.dumps(body, sort_keys=True) + "\n").encode("utf-8"))


def next_tick_at(now: float) -> int:
    """The first :01 slot strictly after ``now``."""
    t = int(now)
    return t - (t - TICK_OFFSET_SECONDS) % TICK_PERIOD_SECONDS + TICK_PERIOD_SECONDS


def next_heartbeat_at(now: float) -> int:
    """The first quarter hour strictly after ``now``."""
    t = int(now)
    return t - t % HEARTBEAT_PERIOD_SECONDS + HEARTBEAT_PERIOD_SECONDS


def _last_tick(home: Path, record: SchedulerHeartbeat | None, now: int) -> int | None:
    """The newest of this loop's last tick and the journal's last tick record."""
    from krellbot import doctor as kb_doctor

    candidates = []
    if record is not None and record.last_tick is not None:
        candidates.append(record.last_tick)
    journal_age = kb_doctor._last_tick_age(Path(home), now)
    if journal_age is not None:
        candidates.append(now - journal_age)
    return max(candidates) if candidates else None


def _stamp(now: float) -> str:
    return datetime.fromtimestamp(int(now), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _print_log(line: str) -> None:
    print(line, flush=True)


def run_loop(
    home: Path,
    *,
    tick: Callable[[], int],
    heartbeat: Callable[[], int],
    clock: Callable[[], float],
    sleep: Callable[[float], object],
    stopping: Callable[[], bool],
    log: Callable[[str], None] = _print_log,
) -> int:
    """Run the tick and heartbeat on the OS units' cadence until ``stopping()``.

    ``clock`` returns unix seconds and ``sleep`` waits (it may return early;
    the loop re-reads the clock). Each sleep is at most a minute, so a clock
    change is noticed. Returns 0 once ``stopping()`` is true.
    """
    home = Path(home)
    previous = read_heartbeat(home)
    state = {
        "last_tick": previous.last_tick if previous else None,
        "last_heartbeat": previous.last_heartbeat if previous else None,
    }

    def say(message: str) -> None:
        log(f"{_stamp(clock())} scheduler: {message}")

    def save() -> None:
        try:
            write_heartbeat(home, SchedulerHeartbeat(updated_at=int(clock()), **state))
        except OSError as exc:
            say(f"could not write {HEARTBEAT_FILENAME}: {type(exc).__name__}")

    def run(kind: str, job: Callable[[], int]) -> None:
        state[f"last_{kind}"] = int(clock())
        try:
            rc = job()
        except SystemExit as exc:
            say(f"{kind} exited with code {exc.code}")
        except Exception as exc:  # noqa: BLE001 — one failure never stops the loop
            say(f"{kind} failed: {type(exc).__name__}")
        else:
            say(f"{kind} finished with exit code {rc}")
        save()

    save()
    say("started; ticks hourly at :01 UTC, heartbeat every 15 minutes")
    now = int(clock())
    last = _last_tick(home, previous, now)
    if not stopping() and (last is None or now - last > TICK_PERIOD_SECONDS):
        say("the last tick is over an hour old; catching up now")
        run("tick", tick)
    next_tick = next_tick_at(clock())
    next_heartbeat = next_heartbeat_at(clock())

    while not stopping():
        now = clock()
        due = min(next_tick, next_heartbeat)
        if now < due:
            sleep(min(due - now, MAX_SLEEP_SECONDS))
            continue
        if now >= next_tick:
            run("tick", tick)
            next_tick = next_tick_at(clock())
            if stopping():
                break
        if now >= next_heartbeat:
            run("heartbeat", heartbeat)
            next_heartbeat = next_heartbeat_at(clock())
    say("stopped")
    return 0


def tick_command(tick_args: list[str]) -> Callable[[], int]:
    """``krellbot tick [tick_args]`` in this process, as the tick unit runs it."""
    argv = ["krellbot", "tick", *tick_args]

    def tick() -> int:
        from krellbot import cli as kb_cli

        return kb_cli.main(list(argv))

    return tick


def heartbeat_command() -> int:
    """``krellbot service heartbeat`` in this process, as the heartbeat unit runs it."""
    from krellbot import cli as kb_cli

    return kb_cli.main(["krellbot", "service", "heartbeat"])


def _parse(args: list[str]) -> list[str] | None:
    """Return the tick options, or None when ``args`` is not ``--container [-- tick options]``."""
    args = list(args)
    tick_args: list[str] = []
    if "--" in args:
        split = args.index("--")
        args, tick_args = args[:split], args[split + 1 :]
    if args != ["--container"]:
        return None
    i = 0
    while i < len(tick_args):
        if tick_args[i] not in _TICK_OPTIONS or i + 1 >= len(tick_args):
            return None
        i += 2
    return tick_args


def main(
    args: list[str],
    *,
    tick: Callable[[], int] | None = None,
    heartbeat: Callable[[], int] | None = None,
    clock: Callable[[], float] | None = None,
    sleep: Callable[[float], object] | None = None,
) -> int:
    """``krellbot service run --container [-- tick options]``: the container scheduler entry.

    The options after ``--`` go to every ``krellbot tick`` unchanged; only
    ``--venue`` and ``--offline-candles`` are accepted (a fixture run, such as
    the container smoke, ticks offline candles). Anything else exits 2.
    SIGTERM and SIGINT stop the loop after the running tick or check; the
    previous handlers are put back on return.
    """
    tick_args = _parse(args)
    if tick_args is None:
        print(USAGE, file=sys.stderr)
        return 2
    home = kb_paths.home()
    stop = threading.Event()

    def on_signal(signum, frame) -> None:
        stop.set()

    previous = {sig: signal.signal(sig, on_signal) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        return run_loop(
            home,
            tick=tick or tick_command(tick_args),
            heartbeat=heartbeat or heartbeat_command,
            clock=clock or time.time,
            sleep=sleep or stop.wait,
            stopping=stop.is_set,
        )
    finally:
        for sig, handler in previous.items():
            if handler is not None:
                signal.signal(sig, handler)
