"""One pass of the observation worker for the Markets page, with no paper checks (ADR 0918).

The page asks for one pass at a time while it is open. Each pass is the terminal worker's own ``step``, under the
same home lock, request windows, provider pauses and due times. So the page, the terminal worker, another tab and a
Capture due button never capture at the same time, and none captures a watch again before it is due.
"""

from __future__ import annotations

import sqlite3

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from krellbot.application.markets import PROVIDERS, prediction_offline
from krellbot.predictions.public_http import PredictionReadError
from krellbot.storage.database import StoreError

_PATH = "/api/v1/prediction-watchlist/observation-pass"
_NO_STORE = {"Cache-Control": "no-store"}
# The body is an empty object: the budgets, venues and markets are the worker's defaults and the watchlist.
_LIMIT = 256
# Every refusal this route gives, each with a fixed status and message. No exception text or path leaves.
_REFUSALS = {
    "invalid_request": (400, "Send an empty JSON object. A pass takes no settings."),
    "prediction_offline": (403, "Capture requires public provider data."),
    "capture_busy": (409, "Another capture pass is still running."),
    "capture_unavailable": (503, "The local capture archive could not be read or written."),
    "workstation_stopping": (503, "The workstation is stopping. Start it again to capture."),
}


def _refused(code):
    status, message = _REFUSALS[code]
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status, headers=_NO_STORE)


def _pass(state):
    """The worker's pass with no paper checks, its default capture budget and its default request limits."""
    from krellbot.application.observation_scheduler import ObservationScheduler

    worker = ObservationScheduler(state.home, transport=state.prediction_transport)
    return worker.step(check_budgets=dict.fromkeys(PROVIDERS, 0))


def register(app: FastAPI) -> None:
    from krellbot.api.app import _gate_state_change
    from krellbot.api.predictions import _payload

    @app.post(_PATH)
    async def observation_pass(request: Request):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        body = await _payload(request, _LIMIT)
        if isinstance(body, JSONResponse) and body.status_code != 400:
            return body
        if isinstance(body, JSONResponse) or body or request.query_params:
            return _refused("invalid_request")
        if state.closing.is_set():
            return _refused("workstation_stopping")
        if prediction_offline():
            return _refused("prediction_offline")
        from krellbot.application.observation_scheduler import WorkerBusy

        try:
            report = await run_in_threadpool(_pass, state)
        except WorkerBusy:
            return _refused("capture_busy")
        except PredictionReadError as exc:
            return _refused("prediction_offline" if exc.code == "prediction_offline" else "capture_unavailable")
        except (StoreError, sqlite3.Error, ValueError, OSError):
            return _refused("capture_unavailable")
        if report.get("offline"):
            return _refused("prediction_offline")
        if "capture" not in report:
            # The worker reports only the class of what stopped its captures. A held capture lock is another pass.
            busy = report.get("capture_error") == "BlockingIOError"
            return _refused("capture_busy" if busy else "capture_unavailable")
        return JSONResponse({**report["capture"], "paused": report["paused"]}, headers=_NO_STORE)
