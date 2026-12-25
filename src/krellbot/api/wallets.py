"""Explicit local research actions. Never send an address in the local request URL."""

import sqlite3
import threading
import time

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from krellbot.application import wallet_copy
from krellbot.application import wallet_research as research
from krellbot.predictions.public_http import PredictionReadError
from krellbot.storage.database import StoreError

_PATH = "/api/v1/prediction-wallets"
_HEADERS = {"Cache-Control": "no-store"}
_INVALID = (400, "invalid_wallet_request", "Choose track, refresh or remove for one address.")
_INVALID_COPY = (400, "invalid_copy_request", "Check the copy experiment settings.")
_BUSY_COPY = (409, "wallet_copy_busy", "Another copy experiment is still running.")


def register(app):
    from krellbot.api.app import _gate_get, _gate_state_change
    from krellbot.api.predictions import _error, _payload

    # One copy experiment at a time: each can take seconds of CPU in a shared worker thread.
    copying = threading.Lock()

    @app.get(_PATH)
    def read(request: Request):
        # A plain def runs in the threadpool. Reading the panel never contacts Polymarket.
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        if request.query_params:
            return _error(PredictionReadError(*_INVALID))
        try:
            return JSONResponse(research.snapshot(state.home), headers=_HEADERS)
        except PredictionReadError as exc:
            return _error(exc)

    @app.post(_PATH)
    async def change(request: Request):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        if request.query_params:
            return _error(PredictionReadError(*_INVALID))
        body = await _payload(request, 1024)
        if isinstance(body, JSONResponse):
            return body
        try:
            # The public read, its wait for a request slot and the file write all run in a worker thread.
            panel = await run_in_threadpool(
                research.change,
                state.home,
                body,
                lambda: int((state.clock or time.time)() * 1000),
                transport=state.prediction_transport,
            )
            return JSONResponse(panel, headers=_HEADERS)
        except PredictionReadError as exc:
            return _error(exc)
        except OSError:
            return _error(PredictionReadError(503, "wallet_write_error", "Cannot save wallet history."))

    @app.post(_PATH + "/copy")
    async def copy(request: Request):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        if request.query_params:
            return _error(PredictionReadError(*_INVALID_COPY))
        body = await _payload(request, 1024)
        if isinstance(body, JSONResponse):
            return body
        if not copying.acquire(blocking=False):
            return _error(PredictionReadError(*_BUSY_COPY))
        try:
            # The clock, the saved history, the capture archive and the temporary ledger are all read in a worker
            # thread. Nothing here reads the network.
            result = await run_in_threadpool(
                wallet_copy.experiment, state.home, body, lambda: int((state.clock or time.time)() * 1000)
            )
            return JSONResponse(result, headers=_HEADERS)
        except PredictionReadError as exc:
            return _error(exc)
        except (StoreError, OSError, sqlite3.Error):
            # Only the temporary ledger is left to fail here. Archive and history faults have their own codes.
            return _error(wallet_copy._unavailable())
        finally:
            # A cancelled request still waits for a worker thread that has started, so the hold covers the whole run.
            copying.release()
