"""Session-gated, read-only simulation experiments for active paper runs."""

import asyncio
import json
import re
from decimal import Decimal
from functools import partial

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from krellbot.application.intrabar_detail import NUMBER, inspect_bar
from krellbot.application.paper_replay_compare import REPLAY_VENUES, project_replay_compare
from krellbot.application.spot_variants import bar_sensitivity, stop_variant
from krellbot.backtest.engine import STOP_MODELS
from krellbot.data import spot_books


def register(app: FastAPI) -> None:
    from krellbot.api.app import _PAPER_FILLS_PAIR, _gate_get, _gate_state_change

    headers = {"Cache-Control": "no-store"}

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
