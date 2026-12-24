"""Authenticated prediction-market discovery and local paper commands."""

from __future__ import annotations

import json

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
    "Compare a saved strategy with its recording and scenario hashes.",
    "Check the forecast history: every field, time, outcome and reading.",
    "Scenario changed. Replay the recording again.",
    "Choose a decision in the recording.",
    "Paper history unavailable.",
    "Invalid execution scenario.",
    "Supply 2 to 100 observations.",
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
    "This run's saved state is not recognized, so it cannot resume.",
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
    "Set a whole capture budget from 0 to 10 for Kalshi, Polymarket or both.",
    "Capture requires public provider data.",
    "Another capture pass is still running.",
    "The local capture archive could not be read or written.",
    "The local forecast records could not be read.",
    "The local store is busy. Try again shortly.",
    "The saved event family limits could not be read. Restore them before freezing a split.",
    "The local capture archive could not be read. Repair or move it before freezing a split.",
    "The local capture archive is busy. Try again shortly.",
    "The local capture archive has an unfinished write. The next capture pass clears it. Then try again.",
    "Review both legs and check the paired observations.",
    # The shared Polymarket request window, which a wallet refresh also uses.
    "The provider is paused after failures.",
    "No local provider request slot became free.",
    "Choose track, refresh or remove for one address.",
    "Use a public address: 0x and 40 hexadecimal characters.",
    "Track this address first.",
    "Track at most eight addresses.",
    "Another wallet change is still running.",
    "Wait 15 seconds between refreshes of one address.",
    "This computer's clock is out of step with the wallet history. Check the clock.",
    "Refresh requires public provider data.",
    "Polymarket returned trades that could not be checked. Nothing was saved.",
    "The saved wallet history could not be read.",
    "Cannot save wallet history.",
    "Check both sets of contracts and exclusions.",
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

    @app.post("/api/v1/research/candidates")
    async def venue_candidates(request: Request):
        from krellbot.application.cross_venue import scan

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        body = await _payload(request, 2 * 1024 * 1024)
        if isinstance(body, JSONResponse):
            return body
        try:
            if set(body) != {"kalshi", "polymarket", "exclude", "at_ms"}:
                raise ValueError
            result = await run_in_threadpool(scan, state.home, **body)
            return JSONResponse(result, headers=_NO_STORE)
        except (TypeError, ValueError, KeyError, ArithmeticError, RecursionError):
            return _error(
                PredictionReadError(400, "invalid_candidates", "Check both sets of contracts and exclusions.")
            )

    @app.post("/api/v1/research/paired-simulation")
    async def paired_simulation(request: Request):
        from krellbot.application.paired_simulation import simulate

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        body = await _payload(request, 256 * 1024)
        if isinstance(body, JSONResponse):
            return body
        try:
            if set(body) != {"contracts", "observations", "at_ms", "quantity", "kalshi_side"}:
                raise ValueError
            result = await run_in_threadpool(simulate, state.home, **body)
            return JSONResponse(result, headers=_NO_STORE)
        except (TypeError, ValueError, KeyError, ArithmeticError, RecursionError):
            return _error(
                PredictionReadError(400, "invalid_pair", "Review both legs and check the paired observations.")
            )

    @app.post("/api/v1/research/rule-review")
    async def rule_review(request: Request):
        from krellbot.application.rule_mapping import RuleReview

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        body = await _payload(request, 128 * 1024)
        if isinstance(body, JSONResponse):
            return body
        try:
            review = RuleReview(state.home)
            if set(body) == {"contracts"}:
                data = await run_in_threadpool(review.inspect, **body)
            elif set(body) == {"contracts", "sha256", "decision"}:
                data = await run_in_threadpool(review.decide, **body)
            else:
                raise ValueError
            return JSONResponse(data, headers=_NO_STORE)
        except (ValueError, OSError, RecursionError):
            return _error(
                PredictionReadError(400, "invalid_pair", "Check both contracts and review their exact terms.")
            )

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
    from krellbot.api import wallets as _wallets

    _discovery.register(app)
    _wallets.register(app)

    @app.post("/api/v1/prediction-replay")
    async def prediction_replay(request: Request):
        denied = _gate_state_change(request, request.app.state.krellbot)
        if denied is not None:
            return denied
        from krellbot.predictions.replay import MAX_BYTES, replay

        body = await _payload(request, MAX_BYTES)
        if isinstance(body, JSONResponse):
            return body
        if (
            set(body) - {"recording_sha256", "comparison", "execution"} != {"recording", "strategy"}
            or not isinstance(body.get("recording_sha256", ""), str)
            or not isinstance(body.get("comparison", {}), dict)
        ):
            return _error(PredictionReadError(400, "invalid_replay", "Supply a recording and strategy."))
        if not isinstance(body.get("execution", {}), dict):
            return _error(PredictionReadError(400, "invalid_replay", "Invalid execution scenario."))
        try:
            result = await run_in_threadpool(replay, home=request.app.state.krellbot.home, **body)
        except (KeyError, TypeError, ValueError, ArithmeticError, RecursionError, OverflowError) as exc:
            return _error(PredictionReadError(400, "invalid_replay", str(exc)))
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
        except live_gate.EntryFrozen as exc:
            return _error(
                PredictionReadError(
                    409, str(exc), "New entries are frozen. Check Operations before starting or resuming a run."
                )
            )
        except ValueError as exc:
            return _error(PredictionReadError(400, "prediction_paper_refused", str(exc)))
        return JSONResponse(reply, headers=_NO_STORE)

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
        if request.query_params:
            return _error(PredictionReadError(400, "invalid_capture_request", "Unknown or repeated query parameter."))
        try:
            return JSONResponse(capture_coverage(state.home), headers=_NO_STORE)
        except PredictionReadError as exc:
            return _error(exc)
        except (OSError, sqlite3.Error):
            return _error(
                PredictionReadError(
                    503, "capture_unavailable", "The local capture archive could not be read or written."
                )
            )

    @app.post("/api/v1/prediction-watchlist/capture")
    async def capture_watched(request: Request):
        import sqlite3

        from krellbot.application.capture import CaptureService
        from krellbot.predictions.replay import capture

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        if prediction_offline():
            return _error(PredictionReadError(403, "prediction_offline", "Capture requires public provider data."))
        body = await _payload(request, 256)
        if isinstance(body, JSONResponse) and body.status_code != 400:
            return body
        # A capture body holds only budgets, so any malformed one gets the budget message.
        if (
            not isinstance(body, dict)
            or not body
            or any(k not in ("kalshi", "polymarket") or type(n) is not int or not 0 <= n <= 10 for k, n in body.items())
        ):
            return _error(
                PredictionReadError(
                    400,
                    "invalid_capture_budget",
                    "Set a whole capture budget from 0 to 10 for Kalshi, Polymarket or both.",
                )
            )

        def run():
            def read(home, provider, market):
                return capture(home, provider, market, transport=state.prediction_transport)

            return CaptureService(state.home, reader=read).run_once(body)

        try:
            return JSONResponse(await run_in_threadpool(run), headers=_NO_STORE)
        except PredictionReadError as exc:
            return _error(exc)
        except BlockingIOError:
            return _error(PredictionReadError(409, "capture_busy", "Another capture pass is still running."))
        except (OSError, sqlite3.Error):
            return _error(
                PredictionReadError(
                    503, "capture_unavailable", "The local capture archive could not be read or written."
                )
            )

    @app.get("/api/v1/prediction-forecasts")
    def forecast_registry(request: Request):
        import sqlite3

        from krellbot.application.forecasts import ForecastRegistry

        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        try:
            return JSONResponse({"forecasts": ForecastRegistry(state.home).rows()}, headers=_NO_STORE)
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError, sqlite3.Error, OSError):
            # A damaged registry or holdout record shows no records at all, never unmasked ones.
            return _error(
                PredictionReadError(503, "forecasts_unavailable", "The local forecast records could not be read.")
            )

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
        except PredictionReadError as exc:
            return _error(exc)
        except ValueError:
            return _error(PredictionReadError(400, "invalid_forecast", "Invalid forecast declaration."))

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
        from krellbot.application.forecast_scores import (
            ObservationsBusy,
            ObservationsInterrupted,
            ObservationsUnavailable,
        )
        from krellbot.application.forecast_split import FrozenSplit
        from krellbot.execution.family_risk import FamilyRefused
        from krellbot.storage.database import StoreBusy, StoreError

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        body = await _payload(request, 1024)
        if isinstance(body, JSONResponse):
            return body
        try:
            holdout = FrozenSplit(state.home)
            if set(body) == {"reveal"}:
                data = await run_in_threadpool(holdout.reveal, body["reveal"])
            elif set(body) == {"cutoff_ms", "embargo_ms"}:
                data = await run_in_threadpool(holdout.lock, **body)
            else:
                return _error(PredictionReadError(400, "invalid_split", "Invalid holdout request."))
            return JSONResponse(data, headers=_NO_STORE)
        except StoreBusy:
            # Another writer holds the store. Nothing was locked or revealed, so it can be retried.
            return _error(
                PredictionReadError(409, "holdout_busy", "The local store is busy. Try again shortly.", retry_after=1)
            )
        except FamilyRefused:
            # Read before any forecast record, so it says nothing about outcomes. A missing link could leak.
            return _error(
                PredictionReadError(
                    503,
                    "family_risk_unknown",
                    "The saved event family limits could not be read. Restore them before freezing a split.",
                )
            )
        except ObservationsBusy:
            # Another connection holds the archive. Nothing was locked, so it can be retried.
            return _error(
                PredictionReadError(
                    409, "capture_busy", "The local capture archive is busy. Try again shortly.", retry_after=1
                )
            )
        except ObservationsInterrupted:
            # The lock reads the archive without writing, so it cannot roll back a crashed write. A capture pass does.
            return _error(
                PredictionReadError(
                    409,
                    "capture_interrupted",
                    "The local capture archive has an unfinished write. The next capture pass clears it. Then try again.",
                    retry_after=1,
                )
            )
        except ObservationsUnavailable:
            # Midpoints are saved only at the lock, so an unreadable archive locks nothing.
            return _error(
                PredictionReadError(
                    503,
                    "capture_unavailable",
                    "The local capture archive could not be read. Repair or move it before freezing a split.",
                )
            )
        except (ValueError, StoreError):
            # One answer for every other refusal, a damaged store included.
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

    @app.post("/api/v1/prediction-forecasts/history")
    async def historical_forecasts(request: Request):
        from krellbot.application.historical_forecasts import MAX_BYTES, historical_scores

        denied = _gate_state_change(request, request.app.state.krellbot)
        if denied is not None:
            return denied
        body = await _payload(request, MAX_BYTES)
        if isinstance(body, JSONResponse):
            return body
        try:
            # Computed from the document alone: no record in the home is read or written, and no lock is held.
            result = await run_in_threadpool(historical_scores, body)
        except (ValueError, TypeError, LookupError, AttributeError, ArithmeticError, RecursionError):
            return _error(
                PredictionReadError(
                    400, "invalid_history", "Check the forecast history: every field, time, outcome and reading."
                )
            )
        return JSONResponse(result, headers=_NO_STORE)

    def frozen(request: Request, view):
        import sqlite3

        from krellbot.application.forecast_scores import frozen_scores

        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        try:
            return JSONResponse(view(frozen_scores(state.home)), headers=_NO_STORE)
        except (
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            ArithmeticError,
            RecursionError,
            sqlite3.Error,
            OSError,
        ):
            # A damaged holdout or sealed record gives no scores at all, never a partial or zero score.
            return _error(
                PredictionReadError(503, "forecasts_unavailable", "The local forecast records could not be read.")
            )

    @app.get("/api/v1/prediction-forecasts/scores")
    def forecast_scores(request: Request):
        # Every figure, for checking the arithmetic. It makes no claim about forecast skill.
        return frozen(request, lambda scores: scores)

    @app.get("/api/v1/prediction-forecasts/assessment/scores")
    def forecast_assessment(request: Request):
        from krellbot.application.forecast_assessment import assess

        # Below a coverage floor this gives counts and the missed floors, never a comparison (ADR 1206).
        return frozen(request, assess)
