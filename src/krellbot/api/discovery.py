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
            return _failure(400)
        try:
            data = discovery.feed(state.home, int((state.clock or time.time)() * 1000))
            return JSONResponse(data, headers=_HEADERS)
        except (sqlite3.Error, OSError, PredictionReadError, ValueError, TypeError):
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
        if request.query_params or set(body) != {"provider", "market_id", "evidence_sha256"}:
            return _failure(400)
        try:
            now = int((state.clock or time.time)() * 1000)
            data = await run_in_threadpool(discovery.trial, state.home, now, body)
            return JSONResponse(data, headers=_HEADERS)
        except (KeyError, TypeError, ValueError, ArithmeticError, RecursionError):
            return _failure(409)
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
        if request.query_params:
            return _failure(400)
        try:
            data = await run_in_threadpool(
                discovery.scan,
                state.home,
                body,
                clock_ms=lambda: int((state.clock or time.time)() * 1000),
                transport=state.prediction_transport,
            )
            return JSONResponse(data, headers=_HEADERS)
        except (KeyError, TypeError, ValueError):
            return _failure(400)
        except PredictionReadError as exc:
            return _failure(exc.status, exc.code)
        except BlockingIOError:
            # The observation worker or another scan holds the capture lock.
            return _failure(409, "capture_busy")
        except (OSError, sqlite3.Error):
            return _failure(503)
