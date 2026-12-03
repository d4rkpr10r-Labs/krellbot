"""Authenticated prediction-market discovery and local paper commands."""

from __future__ import annotations

import json

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from krellbot.application.markets import prediction_offline, prediction_providers, read_market
from krellbot.predictions.public_http import PredictionReadError

_BASE = "/api/v1/markets/prediction"
_PAPER = "/api/v1/prediction-paper"
_NO_STORE = {"Cache-Control": "no-store"}


def _error(exc: PredictionReadError) -> JSONResponse:
    headers = _NO_STORE.copy()
    if exc.retry_after is not None:
        headers["Retry-After"] = str(exc.retry_after)
    return JSONResponse({"error": {"code": exc.code, "message": str(exc)}}, status_code=exc.status, headers=headers)


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON property")
        result[key] = value
    return result


async def _payload(request: Request, limit: int):
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > limit:
            return _error(PredictionReadError(413, "payload_too_large", "The submitted data is too large."))
        raw.extend(chunk)
    try:
        body = json.loads(raw, object_pairs_hook=_unique_keys)
        if not isinstance(body, dict):
            raise TypeError
        return body
    except (TypeError, ValueError, RecursionError):
        return _error(PredictionReadError(400, "invalid_request", "Expected a JSON object with unique properties."))


def register(app: FastAPI) -> None:
    from krellbot.api.app import _gate_get, _gate_state_change

    def read(request: Request, market_id: str | None = None, *, book: bool = False):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        query = request.query_params
        allowed = {"provider", "limit", "cursor"} if market_id is None else {"provider"}
        if any(k not in allowed or len(query.getlist(k)) != 1 for k in query):
            return _error(PredictionReadError(400, "invalid_market_request", "Unknown or repeated query parameter."))
        try:
            body = read_market(
                state.home,
                provider=query.get("provider", "kalshi"),
                market_id=market_id,
                book=book,
                limit=query.get("limit", "20"),
                cursor=query.get("cursor"),
                transport=state.prediction_transport,
            )
        except PredictionReadError as exc:
            return _error(exc)
        return JSONResponse(body, headers=_NO_STORE)

    @app.get(_BASE)
    def markets(request: Request):
        return read(request)

    @app.get(_BASE + "/{market_id}")
    def market(request: Request, market_id: str):
        return read(request, market_id)

    @app.get(_BASE + "/{market_id}/book")
    def book(request: Request, market_id: str):
        return read(request, market_id, book=True)

    @app.get(_BASE + "/{market_id}/observation")
    def observation(request: Request, market_id: str):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        from krellbot.predictions.replay import capture

        if set(request.query_params) - {"provider"} or len(request.query_params.getlist("provider")) > 1:
            return _error(PredictionReadError(400, "invalid_market_request", "Unknown or repeated query parameter."))
        try:
            recording = capture(
                state.home, request.query_params.get("provider", "kalshi"), market_id, state.prediction_transport
            )
        except PredictionReadError as exc:
            return _error(exc)
        return JSONResponse(recording, headers=_NO_STORE)

    @app.post("/api/v1/prediction-replay")
    async def prediction_replay(request: Request):
        denied = _gate_state_change(request, request.app.state.krellbot)
        if denied is not None:
            return denied
        from krellbot.predictions.replay import MAX_BYTES, replay

        body = await _payload(request, MAX_BYTES)
        if isinstance(body, JSONResponse):
            return body
        if set(body) != {"recording", "strategy"}:
            return _error(PredictionReadError(400, "invalid_replay", "Supply a recording and strategy."))
        try:
            result = await run_in_threadpool(replay, body["recording"], body["strategy"])
        except (KeyError, TypeError, ValueError, ArithmeticError, RecursionError, OverflowError) as exc:
            # Imported files and deep domain validators may embed untrusted values in exceptions.
            message = (
                str(exc)
                if type(exc) is ValueError
                and str(exc)
                in (
                    "Supply 2 to 100 observations.",
                    "Order observations by strictly increasing capture time.",
                    "Use a current forecast with an expiry within 30 days of its observation.",
                )
                else "Invalid recording or replay strategy."
            )
            return _error(PredictionReadError(400, "invalid_replay", message))
        return JSONResponse(result, headers=_NO_STORE)

    @app.get(_PAPER + "/runs")
    def paper_status(request: Request):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        from krellbot.application.prediction_runs import PredictionRuns

        # Reading local paper history must work when the provider is offline.
        result = PredictionRuns(state.home, {}).status()
        return JSONResponse(result, headers=_NO_STORE)

    @app.get(_PAPER + "/runs/{run_id}")
    def paper_detail(request: Request, run_id: str):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        from krellbot.application.prediction_runs import PredictionRuns

        try:
            result = PredictionRuns(state.home, {}).detail(run_id)
        except ValueError:
            return _error(PredictionReadError(400, "invalid_prediction_run", "Invalid prediction run."))
        if result is None:
            return _error(PredictionReadError(404, "prediction_run_not_found", "The paper run was not found."))
        return JSONResponse(result, headers=_NO_STORE)

    @app.post(_PAPER + "/{action}")
    async def paper_command(request: Request, action: str):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        if action not in ("arm", "pause", "resume", "tick", "stop"):
            return _error(PredictionReadError(404, "unknown_prediction_action", "Unknown paper action."))
        if prediction_offline() and action not in ("pause", "stop"):
            return _error(
                PredictionReadError(403, "prediction_offline", "Paper commands require public provider data.")
            )
        body = await _payload(request, 16384)
        if isinstance(body, JSONResponse):
            return body

        from krellbot.application.prediction_runs import PredictionRuns

        try:
            providers = (
                {} if action in ("pause", "stop") else prediction_providers(transport=state.prediction_transport)
            )
            service = PredictionRuns(state.home, providers)
            reply = await run_in_threadpool(service.command, action, body)
        except PredictionReadError as exc:
            return _error(exc)
        except ValueError as exc:
            return _error(PredictionReadError(400, "prediction_paper_refused", str(exc)))
        return JSONResponse(reply, headers=_NO_STORE)
