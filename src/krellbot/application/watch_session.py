"""One watch-only browser session per home. A request advances exactly one bounded pass."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time
from contextlib import contextmanager

from krellbot.application.markets import prediction_offline
from krellbot.application.observation_scheduler import ObservationScheduler
from krellbot.application.spot_capture import PROVIDERS, SpotCaptureService
from krellbot.paths import atomic_write
from krellbot.run.lock import TickLock

_IDLE_MS = 30_000


@contextmanager
def _lock(home, key):
    with TickLock(home, "watch-session-" + key) as held:
        if not held:
            raise BlockingIOError
        yield


def _now():
    return time.time_ns() // 1_000_000


def _identity(ticket, session, mode, spot):
    return hashlib.sha256(json.dumps([ticket, session, mode, spot]).encode()).hexdigest()


def _read(path):
    try:
        with path.open("rb") as file:
            return json.loads(file.read(512))
    except FileNotFoundError:
        return None


def _owner(path, ticket, session):
    row = _read(path)
    if not row or not hmac.compare_digest(row["owner"], _identity(ticket, session, row["mode"], row["spot"])):
        raise BlockingIOError
    return row


def _save(path, row, *, first):
    atomic_write(path, json.dumps({**row, "first": first, "at_ms": _now()}).encode(), mode=0o600)


def _pass(home, row):
    spot = row["spot"]
    worker = ObservationScheduler(
        home,
        book_mode=row["mode"],
        measure_books=True,
        spot=SpotCaptureService(home) if spot else None,
    )
    # Keep the same worker lock, persistent rolling budgets and due times as the scheduler.
    result = worker.step(check_budgets={}, spot_budgets=dict.fromkeys(PROVIDERS, 1) if spot else None)
    if result.get("offline"):
        raise PermissionError
    return {
        "events": result["capture"]["captured"],
        "spot": result.get("spot", {}).get("captured", 0),
        "gaps": result["capture"]["gaps"] + result.get("spot", {}).get("gaps", 0),
    }


def command(home, session, body, *, injected=False):
    action = body.get("action")
    if action == "start":
        if (
            set(body) != {"action", "mode", "spot"}
            or type(body["spot"]) is not bool
            or body["mode"] not in ("rest", "stream", "compare", "auto")
        ):
            raise ValueError
    elif (
        action not in ("step", "stop")
        or set(body) != {"action", "ticket"}
        or not isinstance(body["ticket"], str)
        or not re.fullmatch("[a-f0-9]{64}", body["ticket"])
    ):
        raise ValueError
    path = home / "run" / "watch-session-v1.json"
    if action == "stop":
        # Revoke the next pass even when the current bounded read is still finishing.
        with _lock(home, "owner"):
            _owner(path, body["ticket"], session)
            path.unlink()
            return {"stopped": True}
    if injected or prediction_offline():
        raise PermissionError
    with _lock(home, "pass"):
        with _lock(home, "owner"):
            if action == "start":
                prior = _read(path)
                if prior and _now() - prior["at_ms"] < _IDLE_MS:
                    raise BlockingIOError
                ticket = secrets.token_hex(32)
                opts = {"mode": body["mode"], "spot": body["spot"]}
                _save(path, {**opts, "owner": _identity(ticket, session, **opts)}, first=True)
                return {"ticket": ticket}
            ticket = body["ticket"]
            row = _owner(path, ticket, session)
            wait_ms = 0 if row["first"] else 1000
            if not wait_ms <= _now() - row["at_ms"] < _IDLE_MS:
                raise BlockingIOError
        result = _pass(home, row)
        with _lock(home, "owner"):
            _owner(path, ticket, session)
            _save(path, row, first=False)
        return result
