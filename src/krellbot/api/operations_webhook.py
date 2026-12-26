"""Explicit, separate loopback listener for two signed, bodyless paper operations."""

from __future__ import annotations

import asyncio
import hmac
import os
import re
import secrets
import sys
import time
from collections import deque

from fastapi import Request
from fastapi.responses import JSONResponse

from krellbot import release_policy
from krellbot.application import live_gate
from krellbot.service import supervise
from krellbot.storage.live_marker import marker_path

_STATUS = "/v1/paper/status"
_FREEZE = "/v1/paper/freeze"


def _response(status, data=None):
    return JSONResponse(data or {"code": "refused"}, status_code=status, headers={"Cache-Control": "no-store"})


def _status(home, now, instance):
    state = live_gate.freeze_state(home)
    heartbeat = None
    try:
        recorded = int(supervise.last_heartbeat_path(home).read_text(encoding="ascii").strip())
        if 0 < recorded <= now:
            heartbeat = recorded
    except (OSError, ValueError):
        pass
    try:
        error = bool(supervise.last_error_path(home).read_text(encoding="utf-8").strip())
    except FileNotFoundError:
        error = False
    except (OSError, ValueError):
        error = None
    return _response(
        200,
        {
            "schema_version": 1,
            "at": now,
            "instance": instance,
            "generation": state.generation,
            "frozen": state.engaged,
            "heartbeat_at": heartbeat,
            "scheduler_error": error,
        },
    )


def _freeze(home, expected, now):
    if not release_policy.paper_only_release_active():
        return _response(403)
    try:
        marker_path(home).lstat()
    except FileNotFoundError:
        pass
    except OSError:
        return _response(503)
    else:
        return _response(403)
    try:
        live_gate.freeze_paper_entries(home, generation=expected, now=now)
    except live_gate.EntryFrozen:
        return _response(409)
    except OSError:
        # The durable switch can be engaged even when the generation write failed.
        return _response(503)
    return _response(200, {"schema_version": 1, "frozen": True})


def _single(request, name):
    values = request.headers.getlist(name)
    return values[0] if len(values) == 1 else ""


def create_listener(home, port, status_key, freeze_key, *, clock=time.time):
    """Two independent authorities. A new instance also invalidates old freeze signatures."""
    if len(status_key) != 32 or (freeze_key is not None and (len(freeze_key) != 32 or status_key == freeze_key)):
        raise ValueError("Distinct webhook keys required.")
    instance = secrets.token_hex(16)
    # Each scope has its own limit, so excessive status polling cannot block a freeze.
    budgets = {_STATUS: deque(), _FREEZE: deque()}

    async def operation(request):
        path = request.scope["path"]
        if (
            path not in budgets
            or request.scope["raw_path"] != path.encode("ascii")
            or request.method != "POST"
            or request.scope["query_string"]
            or not request.client
            or request.client.host != "127.0.0.1"
            or _single(request, "host") != f"127.0.0.1:{port}"
            or any(name in request.headers for name in ("cookie", "origin", "transfer-encoding"))
            or _single(request, "content-length") != "0"
        ):
            return _response(403)
        stamp = _single(request, "x-krell-time")
        tag = _single(request, "x-krell-state")
        signature = _single(request, "x-krell-signature")
        key = status_key if path == _STATUS else freeze_key
        now = int(clock())
        if (
            key is None
            or not re.fullmatch(r"[0-9]{10}", stamp)
            or abs(now - int(stamp)) > 30
            or not re.fullmatch("[0-9a-f]{64}", signature)
            or not (tag == "-" if path == _STATUS else re.fullmatch(instance + r"\.(0|[1-9][0-9]{0,18})", tag))
        ):
            return _response(403)
        message = f"krellbot-ops-1\nPOST\n{path}\n{stamp}\n{tag}".encode("ascii")
        if not hmac.compare_digest(signature, hmac.new(key, message, "sha256").hexdigest()):
            return _response(403)
        if (await request.receive()) != {"type": "http.request", "body": b"", "more_body": False}:
            return _response(403)
        budget = budgets[path]
        instant = time.monotonic()
        while budget and instant - budget[0] >= 60:
            budget.popleft()
        if len(budget) >= 30:
            return _response(429)
        budget.append(instant)
        if path == _STATUS:
            return await asyncio.to_thread(_status, home, now, instance)
        generation = int(tag.split(".")[1])
        return await asyncio.to_thread(_freeze, home, generation, now)

    async def app(scope, receive, send):
        request = Request(scope, receive)
        response = await operation(request)
        await response(scope, receive, send)

    return app


def _key(value):
    if not re.fullmatch("[a-fA-F0-9]{64}", value):
        raise ValueError
    return bytes.fromhex(value)


def serve(home, args):
    import uvicorn

    try:
        if len(args) != 2 or args[0] != "--port" or not re.fullmatch("[0-9]{4,5}", args[1]):
            raise ValueError
        port = int(args[1])
        if not 1024 <= port <= 65535 or not home.is_dir():
            raise ValueError
        status = _key(os.environ.get("KRELLBOT_STATUS_WEBHOOK_KEY", ""))
        write = os.environ.get("KRELLBOT_FREEZE_WEBHOOK_KEY")
        app = create_listener(home, port, status, _key(write) if write is not None else None)
    except ValueError:
        print(
            "Use operations-webhook --port PORT with an existing home and distinct keys. See docs/operations-webhook.md.",
            file=sys.stderr,
        )
        return 2
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=port,
        proxy_headers=False,
        access_log=False,
        lifespan="off",
        ws="none",
        limit_concurrency=16,
        log_level="error",
    )
    return 0
