"""Session-gated spot research, local watchlists and public book capture."""

import asyncio
import json
import re
import sqlite3
from decimal import Decimal
from functools import partial

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from krellbot.api.jobs import _SIDE_CAR_JOB_ID
from krellbot.application import market_maker, spot_depth
from krellbot.application.intrabar_detail import LEVEL, NUMBER, inspect_bar
from krellbot.application.paper_replay_compare import REPLAY_VENUES, project_replay_compare
from krellbot.application.spot_capture import (
    PROVIDERS,
    SpotCaptureService,
    WatchlistBusy,
    WatchlistFull,
    WatchlistUnavailable,
    WatchlistUnreadable,
)
from krellbot.application.spot_variants import bar_sensitivity, stop_variant
from krellbot.backtest.engine import STOP_MODELS
from krellbot.data import spot_books
from krellbot.predictions.public_http import PredictionReadError

# A bar time as the trace and the fills record give it: whole milliseconds, at most 15 digits.
_BAR_TS = re.compile(r"0|[1-9][0-9]{0,14}")
# A Research fill's reference names what its bar's check compared (ADR 0717).
_RESEARCH = {"job_id", "bar_ts", "run_id", "receipt_canonical_sha256", "book_sha256"}
_DIGEST = re.compile("[0-9a-f]{64}")


def register(app: FastAPI) -> None:
    from krellbot.api.app import _PAPER_FILLS_PAIR, _gate_get, _gate_state_change
    from krellbot.api.jobs import JOB_ERROR_NOT_FOUND

    headers = {"Cache-Control": "no-store"}

    @app.post("/api/v1/paper/depth-fill")
    async def depth_fill(request: Request):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 2048:
                return JSONResponse({"code": "depth_request_too_large"}, status_code=413, headers=headers)
            raw.extend(chunk)
        invalid = JSONResponse({"code": "invalid_depth_scenario"}, status_code=400, headers=headers)
        try:
            data = json.loads(raw, object_pairs_hook=_unique)
            if (
                request.query_params
                or request.headers.get("content-type", "").split(";")[0] != "application/json"
                or not isinstance(data, dict)
                or set(data) - {"queue", "sensitivity", "research"}
                != {"venue", "pair", "side", "sequence", "quantity", "limit"}
                or ("queue" in data and not _valid_queue(data["queue"]))
                or ("sensitivity" in data and not spot_depth.valid_study(data["sensitivity"]))
                or not spot_books.supported(data["venue"], data["pair"])
                or data["side"] not in ("buy", "sell")
                or type(data["sequence"]) is not int
                or data["sequence"] < 1
                or not NUMBER.fullmatch(data["quantity"])
                or Decimal(data["quantity"]) <= 0
                or (data["limit"] is not None and (not NUMBER.fullmatch(data["limit"]) or Decimal(data["limit"]) <= 0))
                or ("research" in data and not _valid_research(data))
            ):
                return invalid
        except (ValueError, TypeError, RecursionError):
            return invalid
        try:
            body = await asyncio.to_thread(spot_depth.simulate, state.home, **data, jobs=state.jobs)
            return JSONResponse(body, headers=headers)
        except (
            ValueError,
            ArithmeticError,
            LookupError,
            AttributeError,
            OSError,
            TypeError,
            sqlite3.Error,
            RecursionError,
        ):
            return JSONResponse({"code": "recorded_depth_unavailable"}, status_code=409, headers=headers)

    @app.get("/api/v1/paper/depth-fill/snapshots")
    async def depth_snapshots(request: Request):
        """The pair's latest recordings a depth study can choose, oldest first (ADR 0717). Read-only."""
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        invalid = JSONResponse({"code": "invalid_depth_snapshots"}, status_code=400, headers=headers)
        async for chunk in request.stream():
            if chunk:
                return invalid
        q = request.query_params
        venue, pair = q.get("venue", ""), q.get("pair", "")
        if len(q.multi_items()) != 2 or not spot_books.supported(venue, pair):
            return invalid
        try:
            body = await asyncio.to_thread(spot_depth.snapshots, state.home, venue, pair)
            return JSONResponse(body, headers=headers)
        except (ValueError, LookupError, OSError, TypeError, sqlite3.Error, RecursionError):
            return JSONResponse({"code": "recorded_depth_unavailable"}, status_code=409, headers=headers)

    @app.post("/api/v1/paper/maker-replay")
    async def maker_replay(request: Request):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 4096:
                return JSONResponse({"code": "maker_request_too_large"}, status_code=413, headers=headers)
            raw.extend(chunk)
        try:
            plan = json.loads(raw, object_pairs_hook=_unique)
            if request.query_params or request.headers.get("content-type", "").split(";")[0] != "application/json":
                raise ValueError
            market_maker.validate(plan)
        except (ValueError, TypeError, RecursionError):
            return JSONResponse({"code": "invalid_maker_scenario"}, status_code=400, headers=headers)
        try:
            body = await asyncio.to_thread(market_maker.simulate, state.home, plan)
            return JSONResponse(body, headers=headers)
        except (ValueError, ArithmeticError, LookupError, OSError, TypeError, sqlite3.Error, RecursionError):
            return JSONResponse({"code": "maker_books_unavailable"}, status_code=409, headers=headers)

    @app.get("/api/v1/paper/spot-books")
    @app.post("/api/v1/paper/spot-books")
    async def recorder(request: Request):
        state = request.app.state.krellbot
        gate = _gate_get if request.method == "GET" else _gate_state_change
        denied = gate(request, state)
        if denied is not None:
            return denied
        invalid = JSONResponse({"code": "invalid_spot_watch"}, status_code=400, headers=headers)
        async for chunk in request.stream():
            if chunk:
                return invalid
        q = request.query_params
        action = q.get("action")
        service = SpotCaptureService(state.home)
        try:
            report = None
            if request.method == "GET":
                if q:
                    return invalid
            elif len(q.multi_items()) == 1 and action == "capture":
                report = await asyncio.to_thread(service.run_once, dict.fromkeys(PROVIDERS, 2))
            elif len(q.multi_items()) == 1 and action == "reset":
                await asyncio.to_thread(service.start_new_list)
            elif len(q.multi_items()) == 3 and action in ("watch", "unwatch"):
                venue, pair = q.get("venue", ""), q.get("pair", "")
                if not spot_books.supported(venue, pair):
                    return invalid
                await asyncio.to_thread(service.watch, venue, pair, action == "watch")
            else:
                return invalid
            body = await asyncio.to_thread(service.coverage)
            if report is not None:
                body["pass"] = report
            return JSONResponse(body, headers=headers)
        except PredictionReadError as exc:
            return JSONResponse({"code": exc.code}, status_code=exc.status, headers=headers)
        except (WatchlistUnreadable, WatchlistUnavailable, WatchlistFull, WatchlistBusy) as exc:
            code = {
                WatchlistUnreadable: "unreadable",
                WatchlistUnavailable: "unavailable",
                WatchlistFull: "full",
                WatchlistBusy: "busy",
            }[type(exc)]
            return JSONResponse({"code": "spot_watchlist_" + code}, status_code=409, headers=headers)
        except (ValueError, OSError, TypeError, KeyError, sqlite3.Error, RecursionError):
            return JSONResponse({"code": "spot_capture_unavailable"}, status_code=409, headers=headers)

    @app.get("/api/v1/jobs/{job_id}/recorded-depth/{bar_ts}")
    async def recorded_depth(request: Request, job_id: str, bar_ts: str):
        """One Research bar's opening fill beside the book recorded at its open (ADR 0715).

        Same session gate as the result route (``_gate_get``); read-only, and it places no order. The bar
        time is checked before anything is read, and the reads run in a worker thread. A bar whose fill
        cannot be compared is 409 ``depth_comparison_unavailable`` with its ``reason``; an answer whose
        outcome is unknown says why. Every answer past the gate is ``no-store`` and names no path.
        """
        from krellbot.application import research_depth

        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        if request.query_params or not _BAR_TS.fullmatch(bar_ts):
            invalid = {"code": "invalid_depth_request", "message": "Ask for one bar by its time in milliseconds."}
            return JSONResponse(invalid, status_code=400, headers=headers)
        if state.jobs.get(job_id) is None:
            missing = {"code": JOB_ERROR_NOT_FOUND, "message": "job not found"}
            return JSONResponse(missing, status_code=404, headers=headers)
        try:
            report, reason = await asyncio.to_thread(
                research_depth.compare, state.home, state.jobs, job_id, int(bar_ts)
            )
        except (
            ValueError,
            ArithmeticError,
            LookupError,
            AttributeError,
            OSError,
            TypeError,
            sqlite3.Error,
            RecursionError,
        ):
            report, reason = None, research_depth.UNREADABLE
        if report is None:
            refusal = {
                "schema_version": research_depth.SCHEMA_VERSION,
                "code": "depth_comparison_unavailable",
                "reason": reason,
                "message": "This bar's fill cannot be compared with recorded depth.",
            }
            return JSONResponse(refusal, status_code=409, headers=headers)
        return JSONResponse(report, headers=headers)

    @app.get("/api/v1/paper/spot-book")
    def preview(request: Request):
        denied = _gate_get(request, request.app.state.krellbot)
        if denied is not None:
            return denied
        q = request.query_params
        venue, pair = q.get("venue", ""), q.get("pair", "")
        if len(q.multi_items()) != 2 or not spot_books.supported(venue, pair):
            return JSONResponse({"code": "invalid_spot_book"}, status_code=400, headers=headers)
        return JSONResponse(spot_books.observe(venue, pair), headers=headers)

    @app.post("/api/v1/paper/intrabar-detail")
    async def detail(request: Request):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 1048576:
                return JSONResponse({"code": "detail_too_large"}, status_code=413, headers=headers)
            raw.extend(chunk)
        try:
            data = json.loads(raw, object_pairs_hook=_unique)
            if (
                request.query_params
                or request.headers.get("content-type", "").split(";")[0] != "application/json"
                or not isinstance(data, dict)
                or set(data)
                != {"venue", "pair", "stop_model", "scenario_sha256", "index", "stop", "take_profit", "csv"}
                or type(data["index"]) is not int
                or not all(isinstance(v, str) for k, v in data.items() if k != "index")
                or not re.fullmatch("[0-9a-f]{64}", data["scenario_sha256"])
                or data["venue"] not in REPLAY_VENUES
                or not _PAPER_FILLS_PAIR.fullmatch(data["pair"])
                or data["stop_model"] not in STOP_MODELS
                or not all(LEVEL.fullmatch(data[k]) for k in ("stop", "take_profit"))
                or not 0 < Decimal(data["stop"]) < Decimal(data["take_profit"])
            ):
                raise ValueError
        except (ValueError, RecursionError):
            return JSONResponse({"code": "invalid_detail_request"}, status_code=400, headers=headers)
        venue, pair = data.pop("venue"), data.pop("pair")
        return await asyncio.to_thread(project, state, venue, pair, partial(inspect_bar, **data))

    @app.get("/api/v1/paper/stop-variant")
    def variant(request: Request):
        return simulate(request, stop_variant)

    @app.get("/api/v1/paper/bar-sensitivity")
    def sensitivity(request: Request):
        return simulate(request, bar_sensitivity)

    def simulate(request: Request, calculation):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        q = request.query_params
        venue, pair, model = q.get("venue", ""), q.get("pair", ""), q.get("stop_model", "")
        # A stop replay may also report one compared bar, named by the time its candle opened.
        selected = q.get("selected_ms")
        if (
            len(q.multi_items()) != (4 if selected is not None else 3)
            or (selected is not None and (calculation is not stop_variant or not re.fullmatch("[0-9]{1,16}", selected)))
            or venue not in REPLAY_VENUES
            or not _PAPER_FILLS_PAIR.fullmatch(pair)
            or model not in STOP_MODELS
        ):
            return JSONResponse(
                {"code": "invalid_stop_variant", "message": "Select a supported market and stop rule."},
                status_code=400,
                headers=headers,
            )
        if selected is not None:
            calculation = partial(calculation, selected_ms=int(selected))
        return project(state, venue, pair, partial(calculation, stop_model=model))

    def project(state, venue: str, pair: str, calculation):
        try:
            body = project_replay_compare(
                state.home,
                venue=venue,
                pair=pair,
                read_runs=state.jobs.run_evidence,
                variant=calculation,
            )
        except Exception:  # noqa: BLE001 — never return file paths or exception text.
            return JSONResponse(
                {"code": "variant_unavailable", "message": "The simulation could not be verified."},
                status_code=500,
                headers=headers,
            )
        if body is None:
            return JSONResponse(
                {"code": "no_paper_arm", "message": "No active paper run on this market."},
                status_code=404,
                headers=headers,
            )
        if body["status"] == "unavailable":
            body = {k: body[k] for k in ("schema_version", "status", "unavailable")}
        return JSONResponse(body, headers=headers)


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError
    return data


def _valid_research(data):
    """A Research fill's reference, well formed. The fill it names had no limit, at a sequence SQLite can hold."""
    value = data["research"]
    return (
        isinstance(value, dict)
        and set(value) == _RESEARCH
        and type(value["job_id"]) is str
        and _SIDE_CAR_JOB_ID.fullmatch(value["job_id"]) is not None
        and type(value["bar_ts"]) is int
        and 0 <= value["bar_ts"] <= 999_999_999_999_999
        and all(type(value[k]) is str and _DIGEST.fullmatch(value[k]) for k in _RESEARCH - {"job_id", "bar_ts"})
        and data["limit"] is None
        and data["sequence"] <= 2**63 - 1
    )


def _valid_queue(value):
    return (
        isinstance(value, dict)
        and set(value) == {"model", "ahead", "repeats"}
        and value["model"] == "fifo_takers_v1"
        and type(value["repeats"]) is int
        and 1 <= value["repeats"] <= 16
        and NUMBER.fullmatch(value["ahead"]) is not None
    )
