"""Authenticated prediction-market discovery and local paper commands."""

from __future__ import annotations

import json
import tempfile

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from krellbot.application import live_gate
from krellbot.application.markets import prediction_offline, prediction_providers, read_market
from krellbot.predictions.public_http import PredictionReadError

_BASE = "/api/v1/markets/prediction"
_PAPER = "/api/v1/prediction-paper"
_NO_STORE = {"Cache-Control": "no-store"}


# Only these operator-facing strings may leave the application boundary. JSON,
# database and provider exceptions can contain parts of the submitted data.
_PUBLIC_MESSAGES = (
    "The submitted data is too large.",
    "Expected a JSON object.",
    "Unknown or repeated query parameter.",
    "Choose Kalshi or Polymarket.",
    "Choose a valid prediction market.",
    "Supply a recording and strategy.",
    "The local forecast holdout blocks this replay.",
    "Compare a saved strategy with its recording and scenario hashes.",
    "Scenario changed. Replay the recording again.",
    "Choose a decision in the recording.",
    "Paper history unavailable.",
    "Invalid execution scenario.",
    "Supply 2 to 10000 observations.",
    "Order observations by strictly increasing capture time.",
    "Invalid recording or replay strategy.",
    "The strategy pack does not match its saved revision.",
    "The recording does not match the strategy pack market.",
    "Polymarket token identity unavailable. Capture a new recording.",
    "Polymarket condition or outcome token mismatch.",
    "Market identity changed during the recording.",
    "Recording SHA-256 does not match. Check the selected file.",
    "Unknown paper action.",
    "New entries are frozen. Check Operations before starting or resuming a run.",
    "Paper commands require public provider data.",
    "Supply a bounded, unique request_id for this tick.",
    "Another prediction command is still running.",
    "This run ID already has a different strategy.",
    "Unknown prediction run.",
    "A stopped run cannot resume.",
    "Use a current forecast with an expiry within 30 days of its observation.",
    "Use the numeric Polymarket market ID.",
    "Supply a short, printable forecast source.",
    "Capital and order quantity must be positive and at most 1,000,000.",
    "Use at most two decimal places for the order quantity.",
    "The forecast and minimum edge must be probabilities; the minimum edge must be below one.",
    "Public market data is unavailable.",
    "The provider is busy. Try again shortly.",
    "The offline market fixture is unavailable.",
    "The offline fixture has no data for this request.",
)
_FALLBACK_MESSAGES = {
    400: "Check the market, strategy and request fields.",
    403: "This prediction operation is unavailable.",
    404: "The requested market or run could not be found.",
    409: "Refresh the run and try again.",
    502: "The provider returned unusable market data.",
    503: "Public market data is unavailable.",
}


def _error(exc: PredictionReadError) -> JSONResponse:
    headers = _NO_STORE.copy()
    if exc.retry_after is not None:
        headers["Retry-After"] = str(exc.retry_after)
    message = next(
        (text for text in _PUBLIC_MESSAGES if text == str(exc)),
        _FALLBACK_MESSAGES.get(exc.status, "The prediction request could not be completed."),
    )
    return JSONResponse({"error": {"code": exc.code, "message": message}}, status_code=exc.status, headers=headers)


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
        allowed = (
            {"provider", "limit", "cursor", "q", "group", "closes", "prior"} if market_id is None else {"provider"}
        )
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
                q=query.get("q", ""),
                group=query.get("group", ""),
                closes=query.get("closes", ""),
                prior=query.get("prior", ""),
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

    @app.get(_BASE + "/{market_id}/history")
    def market_history(request: Request, market_id: str):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        from krellbot.data.kalshi_history import read_history

        query = request.query_params
        if any(len(query.getlist(key)) != 1 for key in query):
            return _error(PredictionReadError(400, "invalid_history_request", "Use each history parameter once."))
        try:
            result = read_history(
                state.home, market_id, dict(query), offline=prediction_offline(), transport=state.prediction_transport
            )
        except PredictionReadError as exc:
            return _error(exc)
        return JSONResponse(result, headers=_NO_STORE)

    from krellbot.api import history_windows

    history_windows.register(app, _BASE)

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

    from krellbot.api import discovery as _discovery

    _discovery.register(app)

    @app.post("/api/v1/prediction-replay")
    async def prediction_replay(request: Request):
        denied = _gate_state_change(request, request.app.state.krellbot)
        if denied is not None:
            return denied
        from krellbot.predictions.replay import MAX_BYTES

        body = await _payload(request, MAX_BYTES)
        if isinstance(body, JSONResponse):
            return body
        return await run_in_threadpool(replay_response, request.app.state.krellbot.home, body)

    def replay_response(home, body):
        from krellbot.application.forecast_holdout import ForecastHoldoutRefusal
        from krellbot.predictions.replay import replay

        if (
            set(body) - {"recording_sha256", "comparison", "execution"} != {"recording", "strategy"}
            or not isinstance(body.get("recording_sha256", ""), str)
            or not isinstance(body.get("comparison", {}), dict)
            or not isinstance(body.get("execution", {}), dict)
        ):
            return _error(PredictionReadError(400, "invalid_replay", "Supply a recording and strategy."))
        try:
            result = replay(home=home, **body)
        except ForecastHoldoutRefusal as exc:
            return _error(PredictionReadError(409, "holdout_refused", str(exc)))
        except (KeyError, TypeError, ValueError, ArithmeticError, RecursionError, OverflowError) as exc:
            return _error(PredictionReadError(400, "invalid_replay", str(exc)))
        return JSONResponse(result, headers=_NO_STORE)

    @app.post("/api/v1/prediction-replay/import")
    async def prediction_import(request: Request):
        return await recording_upload(request, preview=False)

    @app.post("/api/v1/prediction-replay/preview")
    async def prediction_preview(request: Request):
        return await recording_upload(request, preview=True)

    history_path = "/api/v1/prediction-replay/history"

    @app.post(history_path)
    async def remember(request: Request):
        return await recording_upload(request, preview=False, save=True)

    @app.get(history_path)
    def list_history(request: Request):
        from krellbot.predictions.replay_history import history

        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        try:
            return JSONResponse(history(state.home), headers=_NO_STORE)
        except (OSError, ValueError):
            return _error(PredictionReadError(503, "history_error", "Paper history unavailable."))

    @app.post(history_path + "/{reference}")
    def reopen(request: Request, reference: str):
        from krellbot.application.forecast_holdout import ForecastHoldoutRefusal
        from krellbot.predictions.replay_history import reopen_replay

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        try:
            return JSONResponse(reopen_replay(state.home, reference), headers=_NO_STORE)
        except ForecastHoldoutRefusal as exc:
            return _error(PredictionReadError(409, "holdout_refused", str(exc)))
        except (OSError, KeyError, TypeError, ValueError, ArithmeticError, RecursionError, AttributeError):
            return _error(PredictionReadError(409, "unverified_history", "Paper history unavailable."))

    async def recording_upload(request: Request, *, preview: bool, save: bool = False):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        from krellbot.predictions.recording_stream import MAX_UPLOAD, read_import

        def run(stream):
            with read_import(stream, _unique_keys, preview=preview) as body:
                if preview:
                    from krellbot.predictions.replay import recording_preview

                    return JSONResponse({"bytes": size, **recording_preview(body["recording"])}, headers=_NO_STORE)
                if save:
                    from krellbot.application.forecast_holdout import ForecastHoldoutRefusal
                    from krellbot.predictions.replay_history import save_replay

                    try:
                        return JSONResponse(save_replay(state.home, **body), headers=_NO_STORE)
                    except ForecastHoldoutRefusal as exc:
                        return _error(PredictionReadError(409, "holdout_refused", str(exc)))
                return replay_response(state.home, body)

        try:
            with tempfile.TemporaryFile() as upload:
                size = 0
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_UPLOAD:
                        return _error(PredictionReadError(413, "payload_too_large", "The submitted data is too large."))
                    if chunk:
                        await run_in_threadpool(upload.write, chunk)
                return await run_in_threadpool(run, upload)
        except (KeyError, TypeError, ValueError, ArithmeticError, RecursionError, OverflowError):
            return _error(PredictionReadError(400, "invalid_replay", "Invalid recording or replay strategy."))
        except OSError:
            return _error(PredictionReadError(503, "storage_error", "Recording storage unavailable."))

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
        except live_gate.EntryFrozen as exc:
            return _error(
                PredictionReadError(
                    409, str(exc), "New entries are frozen. Check Operations before starting or resuming a run."
                )
            )
        except ValueError as exc:
            return _error(PredictionReadError(400, "prediction_paper_refused", str(exc)))
        return JSONResponse(reply, headers=_NO_STORE)

    @app.get("/api/v1/prediction-forecasts")
    def forecast_registry(request: Request):
        from krellbot.application.forecasts import ForecastRegistry

        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        return JSONResponse({"forecasts": ForecastRegistry(state.home).rows()}, headers=_NO_STORE)

    @app.post("/api/v1/prediction-forecasts")
    async def declare_forecast(request: Request):
        from krellbot.application.forecasts import ForecastRegistry

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        body = await _payload(request, 8192)
        if isinstance(body, JSONResponse):
            return body
        try:
            saved = await run_in_threadpool(ForecastRegistry(state.home).declare, body)
            return JSONResponse({"registered": saved}, headers=_NO_STORE)
        except ValueError:
            return _error(PredictionReadError(400, "invalid_forecast", "Invalid forecast declaration."))

    @app.post("/api/v1/prediction-forecasts/local-model")
    async def local_forecast(request: Request):
        from krellbot.application.forecasts import ForecastRegistry
        from krellbot.application.local_model import evaluate

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        body = await _payload(request, 8192)
        if isinstance(body, JSONResponse):
            return body
        try:
            result = await run_in_threadpool(evaluate, ForecastRegistry(state.home), body)
            return JSONResponse(result, headers=_NO_STORE)
        except ValueError:
            return _error(PredictionReadError(400, "invalid_model", "Invalid local forecast."))

    @app.post("/api/v1/prediction-forecasts/observe")
    async def observe_forecast(request: Request):
        from krellbot.application.forecasts import ForecastRegistry

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        body = await _payload(request, 1024)
        if isinstance(body, JSONResponse):
            return body
        try:
            providers = prediction_providers(transport=state.prediction_transport)
            await run_in_threadpool(ForecastRegistry(state.home).refresh, providers, body)
            return JSONResponse({"checked": True}, headers=_NO_STORE)
        except PredictionReadError as exc:
            return _error(exc)
        except ValueError:
            return _error(PredictionReadError(400, "invalid_observation", "Invalid observation."))

    @app.post("/api/v1/prediction-forecasts/split")
    async def forecast_split(request: Request):
        from krellbot.api.app import SESSION_COOKIE
        from krellbot.application.forecast_split import FrozenSplit

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        body = await _payload(request, 1024)
        if isinstance(body, JSONResponse):
            return body
        try:
            holdout = FrozenSplit(state.home)
            actions = request.headers.getlist("X-Krellbot-Split-Action")
            boundary = {"cutoff_ms", "embargo_ms"}
            if actions == ["preview"] and set(body) == boundary:
                data = await run_in_threadpool(holdout.preview, session=request.cookies[SESSION_COOKIE], **body)
            elif actions == ["confirm"] and set(body) == boundary | {"preview_token", "acknowledge_sparse"}:
                data = await run_in_threadpool(holdout.confirm, session=request.cookies[SESSION_COOKIE], **body)
            elif actions:
                return _error(PredictionReadError(400, "invalid_split", "Invalid holdout request."))
            elif set(body) == {"reveal"}:
                data = await run_in_threadpool(holdout.reveal, body["reveal"])
            elif set(body) == boundary and "sec-fetch-site" not in request.headers:
                # Preserve the direct API contract. A dropped browser action
                # header must not silently turn a preview into a permanent lock.
                data = await run_in_threadpool(holdout.lock, **body)
            else:
                return _error(PredictionReadError(400, "invalid_split", "Invalid holdout request."))
            return JSONResponse(data, headers=_NO_STORE)
        except ValueError:
            return JSONResponse(
                {
                    "error": {
                        "code": "holdout_unavailable",
                        "message": "Check the frozen split or eligible event coverage.",
                    }
                },
                status_code=409,
                headers=_NO_STORE,
            )

    from krellbot.api import watch_recording

    watch_recording.register(app)

    @app.get("/api/v1/prediction-watchlist")
    def watchlist(request: Request):
        from krellbot.application.watchlist import saved_markets

        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        try:
            return JSONResponse(saved_markets(state.home), headers=_NO_STORE)
        except PredictionReadError as exc:
            return _error(exc)

    @app.post("/api/v1/prediction-watchlist")
    async def update_watchlist(request: Request):
        from krellbot.application.watchlist import change_watchlist

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        body = await _payload(request, 8192)
        if isinstance(body, JSONResponse):
            return body
        try:
            return JSONResponse(await run_in_threadpool(change_watchlist, state.home, body), headers=_NO_STORE)
        except PredictionReadError as exc:
            return _error(exc)
        except OSError:
            return _error(PredictionReadError(503, "watchlist_write_error", "Cannot save watchlist."))

    @app.get("/api/v1/prediction-watchlist/capture")
    def capture_status(request: Request):
        import sqlite3

        from krellbot.application.capture import capture_coverage

        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        try:
            return JSONResponse(capture_coverage(state.home), headers=_NO_STORE)
        except PredictionReadError as exc:
            return _error(exc)
        except (OSError, sqlite3.Error):
            return _error(PredictionReadError(503, "capture_unavailable", "Capture unavailable."))

    @app.post("/api/v1/prediction-watchlist/capture")
    async def capture_watched(request: Request):
        import sqlite3

        from krellbot.application.capture import CaptureService
        from krellbot.predictions.replay import capture

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        body = await _payload(request, 256)
        if isinstance(body, JSONResponse):
            return body
        if not body or any(
            k not in ("kalshi", "polymarket") or type(n) is not int or not 0 <= n <= 10 for k, n in body.items()
        ):
            return _error(PredictionReadError(400, "invalid_capture_budget", "Invalid capture budget."))

        def run():
            def read(home, provider, market):
                return capture(home, provider, market, transport=state.prediction_transport)

            return CaptureService(state.home, reader=read).run_once(body)

        try:
            return JSONResponse(await run_in_threadpool(run), headers=_NO_STORE)
        except PredictionReadError as exc:
            return _error(exc)
        except BlockingIOError:
            return _error(PredictionReadError(409, "capture_busy", "Capture busy."))
        except (OSError, sqlite3.Error):
            return _error(PredictionReadError(503, "capture_unavailable", "Capture unavailable."))

    @app.post("/api/v1/prediction-forecasts/history")
    async def historical_forecasts(request: Request):
        from krellbot.application.historical_forecasts import historical_scores

        denied = _gate_state_change(request, request.app.state.krellbot)
        if denied is not None:
            return denied
        body = await _payload(request, 2 * 1024 * 1024)
        if isinstance(body, JSONResponse):
            return body
        try:
            report = await run_in_threadpool(historical_scores, body)
            return JSONResponse(report, headers=_NO_STORE)
        except ValueError:
            return _error(PredictionReadError(400, "invalid_history", "Invalid historical forecasts."))

    @app.get("/api/v1/prediction-forecasts/scores")
    def forecast_scores(request: Request):
        from krellbot.application.forecast_scores import frozen_scores

        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        try:
            return JSONResponse(frozen_scores(state.home), headers=_NO_STORE)
        except (ValueError, ArithmeticError):
            return _error(PredictionReadError(409, "unverified_holdout", "Unverified holdout."))

    @app.get("/api/v1/prediction-forecasts/assessment/scores")
    def forecast_assessment(request: Request):
        from krellbot.application.forecast_assessment import assess
        from krellbot.application.forecast_scores import frozen_scores

        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        try:
            return JSONResponse(assess(frozen_scores(state.home)), headers=_NO_STORE)
        except (ValueError, ArithmeticError):
            return _error(PredictionReadError(409, "unverified_holdout", "Unverified holdout."))

    from krellbot.api import joint, studies

    joint.register(app)
    studies.register(app)
