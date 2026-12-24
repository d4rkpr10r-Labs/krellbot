"""Local paper exposure and risk controls."""

import sqlite3

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from krellbot.api.predictions import _payload
from krellbot.application.exposure import paper_exposure
from krellbot.execution import family_risk
from krellbot.execution.event_contracts import workstation_states
from krellbot.storage.database import OperationalStore, StoreBusy, StoreError
from krellbot.storage.read_only import read_sqlite_snapshot

_NO_STORE = {"Cache-Control": "no-store"}


def _register_limits(app: FastAPI) -> None:
    from krellbot.api import paper_loss

    paper_loss.register(app)


def register(app: FastAPI) -> None:
    from krellbot.api.app import _gate_get, _gate_state_change

    _register_limits(app)

    @app.get("/api/v1/paper/exposure")
    def exposure(request: Request):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        if request.query_params:
            return JSONResponse({"code": "unexpected_parameter"}, status_code=400, headers=_NO_STORE)
        return JSONResponse(paper_exposure(state.home), headers=_NO_STORE)

    @app.get("/api/v1/paper/protections")
    def protections(request: Request):
        from krellbot.application.protection_report import protection_report

        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        if request.query_params:
            return JSONResponse({"code": "unexpected_parameter"}, status_code=400, headers=_NO_STORE)
        try:
            return JSONResponse(protection_report(state.home), headers=_NO_STORE)
        except (OSError, ValueError, TypeError, ArithmeticError):
            return JSONResponse({"code": "protections_unavailable"}, status_code=503, headers=_NO_STORE)

    @app.get("/api/v1/paper/family-risk")
    def families(request: Request):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        if request.query_params:
            return JSONResponse({"code": "unexpected_parameter"}, status_code=400, headers=_NO_STORE)
        return _family_response(state.home)

    @app.put("/api/v1/paper/family-risk")
    async def set_limits(request: Request):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        if request.query_params:
            return JSONResponse({"code": "unexpected_parameter"}, status_code=400, headers=_NO_STORE)
        payload = await _payload(request, 65536)
        if not isinstance(payload, dict):
            return payload
        try:
            family_risk.validate_change(payload)
        except (TypeError, ValueError):
            return JSONResponse({"code": "invalid_family_limits"}, status_code=400, headers=_NO_STORE)
        return await run_in_threadpool(_family_response, state.home, payload)


def _report(store):
    """Read usage at a committed snapshot, outside the writer lock."""

    def read(conn):
        return family_risk.report(conn, workstation_states(store, conn))

    result = read_sqlite_snapshot(store.path, read, missing=None)
    return family_risk.report(None, ()) if result is None else result


def _family_response(home, payload=None):
    store = OperationalStore(home / "ops.sqlite")
    saved = None
    try:
        if payload is not None:
            # A damaged ledger leaves the policy unchanged. The writer holds the store only for the change.
            _report(store)
            with store.transaction() as conn:
                revision = family_risk.change(conn, payload)
            # Committed. A read that fails after this must not claim that nothing changed.
            saved = {"code": "family_policy_saved_usage_unknown", "revision": revision}
        return JSONResponse(_report(store), headers=_NO_STORE)
    except StoreBusy:
        error = {"code": "store_busy"}
    except (
        StoreError,
        sqlite3.Error,
        ValueError,
        TypeError,
        KeyError,
        ArithmeticError,
        OSError,
        RecursionError,
    ) as exc:
        # The request was validated before the store was read, so any other fault is local state.
        if isinstance(exc, ValueError) and str(exc) == "family_policy_changed":
            return JSONResponse({"code": "family_policy_changed"}, status_code=409, headers=_NO_STORE)
        error = {"code": "family_risk_unknown"}
    return JSONResponse(saved or error, status_code=503, headers=_NO_STORE)
