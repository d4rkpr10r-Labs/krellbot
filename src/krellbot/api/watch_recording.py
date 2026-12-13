"""Inspect or download archived observations in the local workstation session."""

import sqlite3
import tempfile
import threading
from contextlib import ExitStack, contextmanager
from typing import Annotated

from fastapi import Depends, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool

from krellbot.application import watch_recording
from krellbot.predictions.public_http import PredictionReadError


def register(app):
    from krellbot.api.app import _gate_state_change
    from krellbot.api.predictions import _NO_STORE, _payload

    busy = threading.Lock()

    @contextmanager
    def private_file():
        with tempfile.TemporaryFile() as stream:
            yield stream

    async def resources():
        # Request scope covers streaming, including cancellation or disconnect.
        with ExitStack() as stack:
            yield stack

    def unavailable(status):
        return JSONResponse({"status": "unavailable"}, status_code=status, headers=_NO_STORE)

    @app.post("/api/v1/prediction-watchlist/recording")
    async def archive(request: Request, stack: Annotated[ExitStack, Depends(resources)]):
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
            return unavailable(400)
        if not busy.acquire(blocking=False):
            return unavailable(409)
        stack.callback(busy.release)
        try:
            stream = stack.enter_context(private_file())
            meta, chunks = await run_in_threadpool(watch_recording.prepare, state.home, body, stream)
            if "sha256" not in body:
                return JSONResponse(meta, headers=_NO_STORE)
            return StreamingResponse(
                chunks,
                media_type="application/json",
                headers={
                    **_NO_STORE,
                    "Content-Length": str(meta["bytes"]),
                    "Content-Disposition": 'attachment; filename="watch-recording.json"',
                    "X-Recording-SHA256": meta["sha256"],
                },
            )
        except (OSError, sqlite3.Error):
            return unavailable(503)
        except (KeyError, TypeError, ValueError, ArithmeticError, AttributeError, RecursionError, PredictionReadError):
            return unavailable(409)
