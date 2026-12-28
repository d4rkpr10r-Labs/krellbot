"""Read-only Operations status: one dated read, or a bounded server-sent event stream."""

import asyncio
import threading
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from krellbot.application import live_gate, observation_summary, operations_status
from krellbot.service import supervise

_BASE = "/api/v1/operations/status"
_HEADERS = {"Cache-Control": "no-store"}
# The headers of the workstation's other event streams.
_STREAM_HEADERS = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
# Open streams per workstation. A stream that ends during a read gives its slot
# back at once, and that read still finishes in its worker thread.
MAX_STREAMS = 4
FRAMES = 300  # A stream ends after this many pushes and the browser opens a new one.
INTERVAL_S = 2.0  # Between pushes.
SHARED_S = 10  # Run data is shared by every stream for up to this long.
_WAKE_S = 0.25  # How soon a revoked session or a stopping workstation ends a stream.
_RETRY = b"retry: 1000\r\n\r\n"  # Reopen a renewed stream after one second.


class SharedStatus:
    """Run data shared for up to ten seconds, never past its next tick.

    The freeze and the last capture pass's record are read every time. Reading the record takes no lock and writes
    nothing, and a record that cannot be read is unknown, never a failed read (ADR 0627).
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._data = None
        self._read_at = 0.0

    def __call__(self, state, *, refresh=False):
        from krellbot.api.app import _app_now, _scheduler_supervisor, _scheduler_write_root

        def clock_ms():
            return int((state.clock or time.time)() * 1000)

        with self._lock:
            data = self._data
            next_tick = data["schedule"]["next_tick_ms"] if data else None
            if (
                refresh
                or data is None
                or time.monotonic() - self._read_at >= SHARED_S
                or (next_tick is not None and clock_ms() >= next_tick)
            ):
                try:
                    scheduler = supervise.effective_scheduler_status(
                        state.home,
                        write_root=_scheduler_write_root(state),
                        supervisor=_scheduler_supervisor(state),
                        now=_app_now(state),
                    )
                except (ValueError, RuntimeError, OSError):
                    scheduler = None
                # The snapshot reads the clock after the scheduler and the runs.
                data = operations_status.snapshot(state.home, clock_ms=clock_ms, scheduler=scheduler)
                self._data, self._read_at = data, time.monotonic()
        return {
            **data,
            "frozen": live_gate.freeze_state(state.home).engaged,
            "capture": observation_summary.read(state.home, clock_ms=clock_ms),
        }


async def stream(snapshot, permitted, *, interval=INTERVAL_S, frames=FRAMES):
    """Check the session before each push and after the blocking read. End soon after it is revoked."""
    from krellbot.api.app import _format_sse

    loop = asyncio.get_running_loop()
    yield _RETRY
    for frame in range(1, frames + 1):
        if not permitted():
            return
        data = await asyncio.to_thread(snapshot)
        if not permitted():
            return
        yield _format_sse(event_id=str(frame), event_name="status", data_payload=data)
        deadline = loop.time() + interval
        while (left := deadline - loop.time()) > 0:
            await asyncio.sleep(min(left, _WAKE_S))
            if not permitted():
                return


class _Bounded(StreamingResponse):
    """Give the stream's slot back however the response ends, even if it never starts."""

    def __init__(self, content, release):
        super().__init__(content, media_type="text/event-stream", headers=_STREAM_HEADERS)
        self._release = release

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._release()


def register(app: FastAPI):
    from krellbot.api.app import _gate_get

    shared = SharedStatus()
    slots = threading.BoundedSemaphore(MAX_STREAMS)

    @app.get(_BASE)
    @app.get(_BASE + "/events")
    async def summary(request: Request):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        if request.query_params:
            return JSONResponse({"code": "unexpected_parameter"}, status_code=400, headers=_HEADERS)
        if not request.url.path.endswith("/events"):
            return JSONResponse(await asyncio.to_thread(shared, state, refresh=True), headers=_HEADERS)
        if request.headers.get("accept") != "text/event-stream":
            return JSONResponse({"code": "event_stream_required"}, status_code=406, headers=_HEADERS)
        if not slots.acquire(blocking=False):
            return JSONResponse({"code": "too_many_streams"}, status_code=429, headers=_HEADERS)

        def permitted():
            # The same session and origin check as every read, and a stopping workstation.
            return not state.closing.is_set() and _gate_get(request, state) is None

        return _Bounded(stream(lambda: shared(state), permitted, interval=INTERVAL_S), slots.release)
