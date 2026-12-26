"""One pass of the observation worker's captures for the Markets page, with no paper checks (ADR 0918).

The page asks for one pass at a time while it is open. Each pass captures the due watches as a pass of the terminal
worker does, through the same request windows, provider pauses, due times and capture lock. It never takes the
worker lock. While a terminal worker runs in this home, the page has nothing to start and is refused, and a terminal
worker that starts during a page pass waits for it, so a page never stops a terminal worker. Once a pass has
answered, the workstation records it for Operations (ADR 0627), so the page never waits for that record.
"""

from __future__ import annotations

import logging
import sqlite3

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from krellbot.application import observation_summary
from krellbot.application.markets import prediction_offline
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
    "terminal_worker_active": (
        409,
        "The terminal observation worker is already capturing in this home, so there is nothing to start here.",
    ),
    "observation_pass_running": (409, "Another pass from the Markets page is still running in this home."),
    "capture_busy": (409, "Another capture pass is still running."),
    "watchlist_unreadable": (409, "The saved watchlist could not be read."),
    "capture_unavailable": (503, "The local capture archive could not be read or written."),
    "workstation_stopping": (503, "The workstation is stopping. Start it again to capture."),
}


def _refused(code):
    status, message = _REFUSALS[code]
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status, headers=_NO_STORE)


def _pass(state):
    """The worker's captures with its default budget and request limits, through the workstation's transport.

    Also the pass's record for Operations, dated when the pass ended.
    """
    from krellbot.application.observation_scheduler import ObservationScheduler

    worker = ObservationScheduler(state.home, transport=state.prediction_transport)
    report = worker.page_pass()
    return report, worker.summary(report, source="page")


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
        from krellbot.application.observation_scheduler import PagePassBusy, TerminalWorkerActive

        try:
            report, row = await run_in_threadpool(_pass, state)
        except TerminalWorkerActive:
            return _refused("terminal_worker_active")
        except PagePassBusy:
            return _refused("observation_pass_running")
        except BlockingIOError:
            # A Capture due button, a discovery scan or a terminal worker of an earlier build is capturing.
            return _refused("capture_busy")
        except PredictionReadError as exc:
            known = exc.code in ("prediction_offline", "watchlist_unreadable")
            return _refused(exc.code if known else "capture_unavailable")
        except (StoreError, sqlite3.Error, ValueError, OSError):
            return _refused("capture_unavailable")
        except Exception as exc:  # noqa: BLE001 - such as a damaged archive row. Fixed words, and only the class logged.
            logging.getLogger("krellbot.api").warning("observation pass failed: %s", type(exc).__name__)
            return _refused("capture_unavailable")
        # Written after the answer is sent, and dropped if it cannot be: the page never waits for it.
        return JSONResponse(
            report, headers=_NO_STORE, background=BackgroundTask(observation_summary.publish, state.home, row)
        )
