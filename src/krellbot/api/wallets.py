"""Explicit local research actions. Never send an address in the local request URL."""

import time

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from krellbot.application import wallet_research as research
from krellbot.predictions.public_http import PredictionReadError

_PATH = "/api/v1/prediction-wallets"
_HEADERS = {"Cache-Control": "no-store"}
_INVALID = (400, "invalid_wallet_request", "Choose track, refresh or remove for one address.")


def register(app):
    from krellbot.api.app import _gate_get, _gate_state_change
    from krellbot.api.predictions import _error, _payload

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
