"""Authenticated local feed and a pinned, isolated paper scenario."""

import sqlite3
import time

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from krellbot.application import discovery
from krellbot.application.markets import prediction_offline
from krellbot.predictions.public_http import PredictionReadError

_PATH = "/api/v1/prediction-discovery"
_HEADERS = {"Cache-Control": "no-store"}


def _failure(status, code="discovery_unavailable"):
    return JSONResponse({"code": code}, status_code=status, headers=_HEADERS)


def register(app):
    from krellbot.api.app import _gate_get, _gate_state_change
    from krellbot.api.predictions import _payload

    @app.get(_PATH)
    def read(request: Request):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        if request.query_params:
            return _failure(400, "invalid_request")
        try:
            data = discovery.feed(state.home, int((state.clock or time.time)() * 1000))
            return JSONResponse(data, headers=_HEADERS)
        except PredictionReadError as exc:
            # An unreadable watchlist keeps its own status and code.
            return _failure(exc.status, exc.code)
        except (sqlite3.Error, OSError, ValueError, TypeError):
            return _failure(503)

    @app.post(_PATH + "/trial")
    async def trial(request: Request):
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
            discovery.trial_key(body)
        except (KeyError, TypeError, ValueError):
            return _failure(400, "invalid_request")
        try:
            # The worker reads the clock, so a queued trial judges the 60-second expiry when it starts.
            data = await run_in_threadpool(
                lambda: discovery.trial(state.home, int((state.clock or time.time)() * 1000), body)
            )
            return JSONResponse(data, headers=_HEADERS)
        except (KeyError, TypeError, ValueError, ArithmeticError, RecursionError):
            return _failure(409, "evidence_changed")
        except (OSError, sqlite3.Error):
            return _failure(503)

    @app.post(_PATH + "/scan")
    async def scan(request: Request):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        if prediction_offline():
            # Offline reads return fixture data, which never enters the public series.
            return _failure(403, "prediction_offline")
        body = await _payload(request, 2048)
        if isinstance(body, JSONResponse):
            return body
        try:
            if request.query_params:
                raise ValueError
            keys = discovery.scan_keys(body)
        except (KeyError, TypeError, ValueError):
            return _failure(400, "invalid_request")
        try:
            # The scan waits for the capture lock in a worker thread, never on the event loop.
            data = await run_in_threadpool(
                discovery.scan,
                state.home,
                keys,
                clock_ms=lambda: int((state.clock or time.time)() * 1000),
                transport=state.prediction_transport,
            )
            return JSONResponse(data, headers=_HEADERS)
        except PredictionReadError as exc:
            return _failure(exc.status, exc.code)
        except BlockingIOError:
            # The observation worker or another scan still held the capture lock after the wait.
            return _failure(409, "capture_busy")
        except (OSError, sqlite3.Error, ValueError, TypeError):
            # The request was valid and evidence may already be recorded.
            return _failure(503)
