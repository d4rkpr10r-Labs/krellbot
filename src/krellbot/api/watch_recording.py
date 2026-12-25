"""Review or download a checked range of one watched contract's archived observations (ADR 0910)."""

from __future__ import annotations

import asyncio
import tempfile
import threading

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.requests import ClientDisconnect

from krellbot.application import watch_recording
from krellbot.predictions.recording_stream import Cancelled

_PATH = "/api/v1/prediction-watchlist/recording"
_NO_STORE = {"Cache-Control": "no-store"}
_BLOCK = 65536
# A download whose connection takes no block for this long ends and gives back its place, as an upload's idle bound
# does. A client reading 64 KiB a second waited at most about 21 seconds for one on loopback.
_DOWNLOAD_IDLE_SECONDS = 60
# Every refusal this route gives, each with a fixed status and message. No exception text or path leaves.
_REFUSALS = {
    "invalid_request": (400, "Choose a watched market and at most 10,000 consecutive observations."),
    "watch_not_found": (404, "Watch this market before exporting its observations."),
    "watchlist_unreadable": (409, "The saved watchlist could not be read."),
    "observations_not_found": (404, "This market has no archived observations."),
    "forecast_withheld": (409, "The frozen forecast evaluation withholds this market until it is revealed."),
    "forecasts_unavailable": (503, "The local forecast records could not be read."),
    "capture_gap": (409, "The range includes a missing, failed or late observation. Choose a consecutive range."),
    "terms_changed": (409, "The contract terms or the data source changed within the range. Choose another range."),
    "observation_unverifiable": (409, "An archived observation could not be verified. Nothing was exported."),
    "observation_refused": (409, "Replay refuses an archived observation in this range. Choose another range."),
    "private_content": (409, "An archived observation holds text that looks private. Nothing was exported."),
    "recording_changed": (409, "The range no longer matches its recording SHA-256. Check it again."),
    "recording_too_large": (413, "The range is larger than an import accepts. Choose fewer observations."),
    "export_busy": (409, "Another recording export is still running."),
    "export_stopped": (409, "The export stopped because its request ended."),
    "capture_busy": (409, "The local capture archive is busy. Try again shortly."),
    "capture_interrupted": (
        409,
        "The local capture archive has an unfinished write. The next capture pass clears it. Then try again.",
    ),
    "capture_unavailable": (503, "The local capture archive could not be read or written."),
    "storage_error": (503, "Temporary storage for this recording is unavailable."),
    "workstation_stopping": (503, "The workstation is stopping. Start it again to export the recording."),
}


def _refused(code):
    status, message = _REFUSALS[code]
    headers = {**_NO_STORE, "Retry-After": "1"} if code == "capture_busy" else _NO_STORE
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status, headers=headers)


class _Either:
    """Set once either flag is set: the workstation stopping, or the client leaving."""

    def __init__(self, *flags):
        self.flags = flags

    def is_set(self):
        return any(flag.is_set() for flag in self.flags)


async def _disconnected(request: Request):
    """Return once the client has left. After the body, a server sends nothing else."""
    while (await request.receive())["type"] != "http.disconnect":
        pass


def _blocks(chunks):
    """The checked bytes in blocks of at most 64 KiB, read in a worker thread."""
    block = bytearray()
    for chunk in chunks:
        block += chunk
        while len(block) >= _BLOCK:
            yield bytes(block[:_BLOCK])
            del block[:_BLOCK]
    if block:
        yield bytes(block)


class _Ended(Exception):
    """A download that made no progress within the idle time, or outlived the workstation."""


class _Download(StreamingResponse):
    """Each block must leave within the idle time, and none leaves once the workstation is stopping.

    A block leaves when the server's connection takes it, as nginx's send_timeout counts. The operating system
    takes bytes in bursts of up to about a third of its send buffer, so that is the progress a client must make
    within the idle time. The export's place and its staged file are given back however the download ends. An
    ended download stays short of its Content-Length, so the client sees it incomplete.
    """

    def __init__(self, content, release, closing, headers):
        super().__init__(content, media_type="application/json", headers=headers)
        self._release, self._closing = release, closing

    async def __call__(self, scope, receive, send):
        from krellbot.api.predictions import _until_set

        stopping = asyncio.ensure_future(_until_set(self._closing))

        async def bounded(message):
            if message["type"] != "http.response.body":
                return await send(message)
            if stopping.done():
                raise _Ended
            sending = asyncio.ensure_future(send(message))
            # Retrieved, so a send that fails after it was abandoned logs nothing.
            sending.add_done_callback(lambda done: done.cancelled() or done.exception())
            try:
                # asyncio.wait never cancels the send, so the wait restarts with each block.
                done, _ = await asyncio.wait(
                    {sending, stopping}, timeout=_DOWNLOAD_IDLE_SECONDS, return_when=asyncio.FIRST_COMPLETED
                )
            except asyncio.CancelledError:
                sending.cancel()
                raise
            if sending not in done:
                sending.cancel()
                raise _Ended
            sending.result()

        try:
            await super().__call__(scope, receive, bounded)
        except (_Ended, ClientDisconnect):
            pass
        finally:
            stopping.cancel()
            self._release()


def register(app: FastAPI) -> None:
    from krellbot.api.app import _gate_state_change
    from krellbot.api.predictions import _payload

    # One review or download per workstation, from its first read to its last byte. Read and set on the event loop.
    exporting = {"busy": False}

    @app.post(_PATH)
    async def watch_recording_range(request: Request):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        body = await _payload(request, 1024)
        if isinstance(body, JSONResponse):
            return body
        try:
            if request.query_params:
                raise ValueError
            watch_recording.validate(body)
        except (KeyError, TypeError, ValueError):
            return _refused("invalid_request")
        if exporting["busy"]:
            return _refused("export_busy")
        try:
            # An unnamed file on POSIX and delete-on-close on Windows, so a crash leaves nothing behind.
            stream = tempfile.TemporaryFile()  # noqa: SIM115 - closed when the check or its download ends
        except OSError:
            return _refused("storage_error")
        exporting["busy"] = True

        def release():
            if not stream.closed:
                stream.close()
                exporting["busy"] = False

        # Once the client leaves or the workstation stops, the check stops at its next observation or statement.
        left = threading.Event()
        listener = asyncio.ensure_future(_disconnected(request))
        listener.add_done_callback(lambda _: left.set())
        job = asyncio.ensure_future(
            asyncio.to_thread(watch_recording.prepare, state.home, body, stream, _Either(state.closing, left))
        )
        try:
            # asyncio.wait never cancels the job, so a cancelled request cannot free the place while the thread runs.
            await asyncio.wait({job})
        except asyncio.CancelledError:
            left.set()
            job.add_done_callback(lambda done: (release(), done.cancelled() or done.exception()))
            raise
        finally:
            # Before any answer, so the download's own disconnect check is the only reader left.
            listener.cancel()
        download = None
        try:
            meta, chunks = job.result()
            if state.closing.is_set():
                return _refused("workstation_stopping")
            if "sha256" not in body:
                return JSONResponse(meta, headers=_NO_STORE)
            headers = {
                **_NO_STORE,
                "Content-Length": str(meta["bytes"]),
                "Content-Disposition": 'attachment; filename="watch-recording.json"',
                "X-Recording-SHA256": meta["sha256"],
            }
            download = _Download(_blocks(chunks), release, state.closing, headers)
            return download
        except watch_recording.Refused as exc:
            return _refused(exc.code)
        except Cancelled:
            return _refused("workstation_stopping" if state.closing.is_set() else "export_stopped")
        except OSError:
            return _refused("storage_error")
        finally:
            if download is None:
                release()
