"""Authenticated price window previews, exact local import and verified download."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from krellbot.application.markets import prediction_offline
from krellbot.application.price_window import Windows
from krellbot.predictions.public_http import PredictionReadError


def register(app: FastAPI, base: str) -> None:
    from krellbot.api.app import SESSION_COOKIE, _gate_get, _gate_state_change
    from krellbot.api.predictions import _NO_STORE, _error, _payload

    windows = Windows()
    url = base + "/{market_id}/history-window"

    def bad(status=400):
        return _error(PredictionReadError(status, "price_window_unavailable", "Check this window."))

    @app.get(url)
    def preview(request: Request, market_id: str):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        query = request.query_params
        if len(query.multi_items()) != 3:
            return bad()
        try:
            result = windows.preview(
                state.home,
                market_id,
                dict(query),
                session=request.cookies[SESSION_COOKIE],
                offline=prediction_offline(),
                transport=state.prediction_transport,
            )
            return JSONResponse(result, headers=_NO_STORE)
        except PredictionReadError as exc:
            return _error(exc)
        except (OSError, ValueError, TypeError, KeyError):
            return bad(502)

    @app.post(url)
    async def save(request: Request, market_id: str):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        body = await _payload(request, 512)
        if isinstance(body, JSONResponse):
            return body
        if (
            set(body) != {"sha256"}
            or request.query_params
            or request.headers.get("content-type", "").split(";")[0] != "application/json"
        ):
            return bad()
        try:
            result = await run_in_threadpool(
                windows.save, state.home, market_id, body["sha256"], request.cookies[SESSION_COOKIE]
            )
            return JSONResponse(result, headers=_NO_STORE)
        except PredictionReadError as exc:
            return _error(exc)
        except (OSError, ValueError, TypeError, KeyError):
            return bad(409)

    @app.get(url + "/{sha}")
    def download(request: Request, market_id: str, sha: str):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        if request.query_params:
            return bad()
        try:
            raw = windows.download(state.home, market_id, sha)
        except PredictionReadError as exc:
            return _error(exc)
        except (OSError, ValueError, TypeError, KeyError):
            return bad(409)
        return Response(
            raw,
            media_type="application/json",
            headers={**_NO_STORE, "Content-Disposition": f'attachment; filename="{sha}.json"'},
        )
