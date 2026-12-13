"""Session-gated spot research, local watchlists and public book capture."""

import asyncio
import json
import re
import sqlite3
from decimal import Decimal
from functools import partial

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from krellbot.application import spot_depth
from krellbot.application.intrabar_detail import NUMBER, inspect_bar
from krellbot.application.paper_replay_compare import REPLAY_VENUES, project_replay_compare
from krellbot.application.spot_capture import PROVIDERS, SpotCaptureService
from krellbot.application.spot_variants import bar_sensitivity, stop_variant
from krellbot.backtest.engine import STOP_MODELS
from krellbot.data import spot_books


def register(app: FastAPI) -> None:
    from krellbot.api.app import _PAPER_FILLS_PAIR, _gate_get, _gate_state_change

    headers = {"Cache-Control": "no-store"}

    @app.post("/api/v1/paper/depth-fill")
    async def depth_fill(request: Request):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        invalid = JSONResponse({"code": "invalid_depth_scenario"}, status_code=400, headers=headers)
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 2048:
                return invalid
            raw.extend(chunk)
        try:
            data = json.loads(raw, object_pairs_hook=_unique)
            if (
                request.query_params
                or request.headers.get("content-type", "").split(";")[0] != "application/json"
                or not isinstance(data, dict)
                or set(data) - {"queue", "sensitivity", "research"}
                != {"venue", "pair", "side", "sequence", "quantity", "limit"}
                or ("research" in data and not _valid_reference(data["research"]))
                or ("queue" in data and not _valid_queue(data["queue"]))
                or ("sensitivity" in data and not spot_depth.valid_study(data["sensitivity"]))
                or not spot_books.supported(data["venue"], data["pair"])
                or data["side"] not in ("buy", "sell")
                or type(data["sequence"]) is not int
                or not 1 <= data["sequence"] <= 2**53 - 1
                or not NUMBER.fullmatch(data["quantity"])
                or Decimal(data["quantity"]) <= 0
                or (data["limit"] is not None and (not NUMBER.fullmatch(data["limit"]) or Decimal(data["limit"]) <= 0))
            ):
                return invalid
        except (ValueError, TypeError, RecursionError):
            return invalid
        try:
            if "research" in data:
                from krellbot.application.research_depth import replay_selection

                body = await asyncio.to_thread(replay_selection, state, data)
            else:
                body = await asyncio.to_thread(spot_depth.simulate, state.home, **data)
            return JSONResponse(body, headers=headers)
        except (ValueError, OSError, TypeError, KeyError, sqlite3.Error, RecursionError, ArithmeticError):
            return JSONResponse({"code": "recorded_depth_unavailable"}, status_code=409, headers=headers)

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
        except (ValueError, OSError, TypeError, KeyError, sqlite3.Error, RecursionError):
            return JSONResponse({"code": "spot_capture_unavailable"}, status_code=409, headers=headers)

    @app.get("/api/v1/jobs/{job_id}/recorded-depth/{stamp}")
    def research_depth(request: Request, job_id: str, stamp: str):
        from krellbot.application.research_depth import compare

        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        if request.query_params or not re.fullmatch(r"0|[1-9][0-9]{0,15}", stamp):
            return JSONResponse({"code": "invalid_depth_request"}, status_code=400, headers=headers)
        try:
            source = state.jobs.depth_source(job_id, int(stamp))
            report = compare(state.home, int(stamp), *source, job_id=job_id)
            return JSONResponse(report, headers=headers)
        except (KeyError, TypeError, ValueError, OSError, ArithmeticError, RecursionError, sqlite3.Error):
            return JSONResponse({"code": "depth_comparison_unavailable"}, status_code=409, headers=headers)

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
                or not all(NUMBER.fullmatch(data[k]) for k in ("stop", "take_profit"))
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
        if (
            len(q.multi_items()) != 3
            or venue not in REPLAY_VENUES
            or not _PAPER_FILLS_PAIR.fullmatch(pair)
            or model not in STOP_MODELS
        ):
            return JSONResponse(
                {"code": "invalid_stop_variant", "message": "Select a supported market and stop rule."},
                status_code=400,
                headers=headers,
            )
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


def _valid_queue(value):
    return (
        isinstance(value, dict)
        and set(value) == {"model", "ahead", "repeats"}
        and value["model"] == "fifo_takers_v1"
        and type(value["repeats"]) is int
        and 1 <= value["repeats"] <= 16
        and NUMBER.fullmatch(value["ahead"]) is not None
    )


def _valid_reference(value):
    return (
        isinstance(value, dict)
        and set(value) == {"job_id", "bar_ts", "study_sha256"}
        and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value["job_id"])
        and type(value["bar_ts"]) is int
        and 0 <= value["bar_ts"] <= 2**53 - 1
        and re.fullmatch(r"[a-f0-9]{64}", value["study_sha256"])
    )
