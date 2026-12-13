"""Read-only local operations summary and bounded server-sent events."""

import asyncio
import json
import threading
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from krellbot.application import live_gate, observation_status, operations_status
from krellbot.service import supervise

_BASE = "/api/v1/operations/status"
_HEADERS = {"Cache-Control": "no-store"}


async def stream(snapshot, permitted, *, interval=2):
    """Check session validity before each push and after a blocking status read."""
    for _ in range(300):
        if not permitted():
            return
        data = await asyncio.to_thread(snapshot)
        if not permitted():
            return
        yield "data: " + json.dumps(data, separators=(",", ":"), allow_nan=False) + "\n\n"
        await asyncio.sleep(interval)


def register(app: FastAPI):
    from krellbot.api.app import _app_now, _gate_get, _scheduler_supervisor, _scheduler_write_root

    mutex = threading.Lock()
    cached = None
    checked = 0.0

    def status(state, *, refresh=False):
        nonlocal cached, checked
        with mutex:
            if refresh or cached is None or time.monotonic() - checked >= 10:
                now = _app_now(state)
                try:
                    scheduler = supervise.effective_scheduler_status(
                        state.home,
                        write_root=_scheduler_write_root(state),
                        supervisor=_scheduler_supervisor(state),
                        now=now,
                    )
                except (ValueError, RuntimeError, OSError):
                    scheduler = None
                now_ms = int((state.clock or time.time)() * 1000)
                cached = operations_status.snapshot(state.home, now_ms=now_ms, scheduler=scheduler)
                checked = time.monotonic()
            observer = observation_status.read(state.home, now_ms=int((state.clock or time.time)() * 1000))
            return {**cached, "frozen": live_gate.kill_state(state.home).engaged, "observer": observer}

    @app.get(_BASE)
    @app.get(_BASE + "/events")
    async def summary(request: Request):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        if request.query_params:
            return JSONResponse({"code": "unexpected_parameter"}, status_code=400, headers=_HEADERS)
        if request.url.path.endswith("/events"):
            if request.headers.get("accept") != "text/event-stream":
                return JSONResponse({"code": "event_stream_required"}, status_code=406, headers=_HEADERS)
            return StreamingResponse(
                stream(lambda: status(state), lambda: _gate_get(request, state) is None),
                media_type="text/event-stream",
                headers=_HEADERS,
            )
        return JSONResponse(await asyncio.to_thread(status, state, refresh=True), headers=_HEADERS)
