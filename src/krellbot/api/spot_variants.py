"""Session-gated spot research, local watchlists and public book capture."""

import asyncio
import json
import re
import sqlite3
from decimal import Decimal
from functools import partial

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from krellbot.application import market_maker, spot_depth
from krellbot.application.intrabar_detail import NUMBER, inspect_bar
from krellbot.application.paper_replay_compare import REPLAY_VENUES, project_replay_compare
from krellbot.application.spot_capture import PROVIDERS, SpotCaptureService
from krellbot.application.spot_variants import bar_sensitivity, stop_variant
from krellbot.backtest.engine import STOP_MODELS
from krellbot.data import spot_books


def register(app: FastAPI) -> None:
    from krellbot.api.app import _PAPER_FILLS_PAIR, _gate_get, _gate_state_change

    headers = {"Cache-Control": "no-store"}

    @app.post("/api/v1/paper/forward-maker")
    async def forward_maker_command(request: Request):
        from krellbot.application import forward, forward_maker, live_gate

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        snapshot = live_gate.freeze_state(state.home)
        try:
            if request.query_params or request.headers.getlist("content-type") != ["application/json"]:
                raise ValueError
            raw = bytearray()
            async for chunk in request.stream():
                if len(raw) + len(chunk) > 4096:
                    raise ValueError
                raw.extend(chunk)
            body = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
            result = await asyncio.to_thread(forward_maker.command, state.home, body, snapshot)
            return JSONResponse(result, headers=headers)
        except forward.Conflict:
            return JSONResponse({"code": "maker_account_conflict"}, status_code=409, headers=headers)
        except (
            ValueError,
            TypeError,
            ArithmeticError,
            KeyError,
            OSError,
            IndexError,
            AttributeError,
            sqlite3.Error,
            RecursionError,
        ):
            return JSONResponse({"code": "invalid_maker_command"}, status_code=400, headers=headers)

    @app.post("/api/v1/paper/maker-replay")
    async def maker(request: Request):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        invalid = JSONResponse({"code": "invalid_maker_scenario"}, status_code=400, headers=headers)
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 4096:
                return invalid
            raw.extend(chunk)
        try:
            if request.query_params or request.headers.getlist("content-type") != ["application/json"]:
                return invalid
            plan = json.loads(raw, object_pairs_hook=_unique)
            market_maker.validate(plan)
        except (ValueError, TypeError, RecursionError):
            return invalid
        try:
            result = await asyncio.to_thread(market_maker.simulate, state.home, plan)
            return JSONResponse(result, headers=headers)
        except (ValueError, TypeError, ArithmeticError, KeyError, OSError, sqlite3.Error, RecursionError):
            return JSONResponse({"code": "maker_books_unavailable"}, status_code=409, headers=headers)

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
                or set(data) - {"queue"} != {"venue", "pair", "side", "sequence", "quantity", "limit"}
                or ("queue" in data and not _valid_queue(data["queue"]))
                or not spot_books.supported(data["venue"], data["pair"])
                or data["side"] not in ("buy", "sell")
                or type(data["sequence"]) is not int
                or data["sequence"] < 1
                or not NUMBER.fullmatch(data["quantity"])
                or Decimal(data["quantity"]) <= 0
                or (data["limit"] is not None and (not NUMBER.fullmatch(data["limit"]) or Decimal(data["limit"]) <= 0))
            ):
                return invalid
        except (ValueError, TypeError, RecursionError):
            return invalid
        try:
            body = await asyncio.to_thread(spot_depth.simulate, state.home, **data)
            return JSONResponse(body, headers=headers)
        except (ValueError, OSError, TypeError, KeyError, sqlite3.Error, RecursionError):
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


def _valid_queue(value):
    return (
        isinstance(value, dict)
        and set(value) == {"model", "ahead", "repeats"}
        and value["model"] == "fifo_takers_v1"
        and type(value["repeats"]) is int
        and 1 <= value["repeats"] <= 16
        and NUMBER.fullmatch(value["ahead"]) is not None
    )
