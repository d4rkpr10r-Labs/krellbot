"""Review or download a checked range of one watched contract's archived observations (ADR 0910)."""

from __future__ import annotations

import asyncio
import tempfile

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from krellbot.application import watch_recording
from krellbot.predictions.recording_stream import Cancelled

_PATH = "/api/v1/prediction-watchlist/recording"
_NO_STORE = {"Cache-Control": "no-store"}
_BLOCK = 65536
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
    "private_content": (409, "An archived observation holds text that looks private. Nothing was exported."),
    "recording_changed": (409, "The range no longer matches its recording SHA-256. Check it again."),
    "recording_too_large": (413, "The range is larger than an import accepts. Choose fewer observations."),
    "export_busy": (409, "Another recording export is still running."),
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


def _blocks(chunks, closing):
    """The checked bytes in blocks of about 64 KiB, read in a worker thread. A stopping workstation ends them."""
    block = bytearray()
    for chunk in chunks:
        block += chunk
        if len(block) >= _BLOCK:
            if closing.is_set():
                return
            yield bytes(block)
            block.clear()
    if block and not closing.is_set():
        yield bytes(block)


class _Download(StreamingResponse):
    """Give the export's place and its staged file back however the download ends, even if it never starts."""

    def __init__(self, content, release, headers):
        super().__init__(content, media_type="application/json", headers=headers)
        self._release = release

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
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

        # A stopping workstation ends the check at its next observation.
        job = asyncio.ensure_future(asyncio.to_thread(watch_recording.prepare, state.home, body, stream, state.closing))
        try:
            # asyncio.wait never cancels the job, so a cancelled request cannot free the place while the thread runs.
            await asyncio.wait({job})
        except asyncio.CancelledError:
            job.add_done_callback(lambda done: (release(), done.cancelled() or done.exception()))
            raise
        download = None
        try:
            meta, chunks = job.result()
            if "sha256" not in body:
                return JSONResponse(meta, headers=_NO_STORE)
            headers = {
                **_NO_STORE,
                "Content-Length": str(meta["bytes"]),
                "Content-Disposition": 'attachment; filename="watch-recording.json"',
                "X-Recording-SHA256": meta["sha256"],
            }
            download = _Download(_blocks(chunks, state.closing), release, headers)
            return download
        except watch_recording.Refused as exc:
            return _refused(exc.code)
        except Cancelled:
            return _refused("workstation_stopping")
        except OSError:
            return _refused("storage_error")
        finally:
            if download is None:
                release()
