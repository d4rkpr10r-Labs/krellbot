"""Explicit local research actions. Never send an address in the local request URL."""

import time

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from krellbot.application import wallet_research as research

_PATH = "/api/v1/prediction-wallets"
_HEADERS = {"Cache-Control": "no-store"}


def _failure(status):
    return JSONResponse({"code": "wallet_unavailable"}, status_code=status, headers=_HEADERS)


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
            return JSONResponse(research.snapshot(state.home), headers=_HEADERS)
        except OSError:
            return _failure(503)

    @app.post(_PATH)
    async def change(request: Request):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        if request.query_params:
            return _failure(400)
        body = await _payload(request, 1024)
        if isinstance(body, JSONResponse):
            return body
        try:
            panel = await run_in_threadpool(
                research.change, state.home, body, lambda: int((state.clock or time.time)() * 1000)
            )
            return JSONResponse(panel, headers=_HEADERS)
        except research.Conflict:
            return _failure(409)
        except ValueError:
            return _failure(400)
        except PermissionError:
            return _failure(403)
        except OSError:
            return _failure(503)

    @app.post(_PATH + "/copy")
    async def copy(request: Request):
        import sqlite3

        from krellbot.application.wallet_copy import experiment
        from krellbot.storage.database import StoreError

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        body = await _payload(request, 1024)
        if isinstance(body, JSONResponse):
            return body
        if request.query_params:
            return _failure(400)
        try:
            now = int((state.clock or time.time)() * 1000)
            panel = await run_in_threadpool(experiment, state.home, body, now)
            return JSONResponse(panel, headers=_HEADERS)
        except research.Conflict:
            return _failure(409)
        except (TypeError, ValueError, ArithmeticError):
            return _failure(400)
        except (StoreError, OSError, sqlite3.Error):
            return _failure(503)
