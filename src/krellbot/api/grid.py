"""Authenticated, wallet-independent paper replays of saved strategy revisions."""

from __future__ import annotations

import json
import re

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from krellbot.application.basket import replay_basket
from krellbot.application.margin_replay import replay_margin
from krellbot.backtest.receipt import pack_sha256
from krellbot.execution.grid import replay_grid

_LIMIT = 1024 * 1024
_HEADERS = {"Cache-Control": "no-store"}


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate field")
    return obj


def _error(status, message):
    return JSONResponse({"message": message}, status_code=status, headers=_HEADERS)


def register(app: FastAPI):
    from krellbot.api.app import _draft_service, _gate_state_change

    @app.post("/api/v1/strategies/drafts/{revision_id}/forward-paper")
    async def forward_paper(request: Request, revision_id: str):
        from krellbot.application import forward, live_gate

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        snapshot = live_gate.freeze_state(state.home)
        try:
            raw = bytearray()
            async for chunk in request.stream():
                if len(raw) + len(chunk) > _LIMIT:
                    return _error(413, "Choose an observation up to 1 MiB.")
                raw.extend(chunk)
            body = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
            result = await run_in_threadpool(forward.command, state.home, revision_id, body, snapshot)
            return JSONResponse(result, headers=_HEADERS)
        except forward.Conflict:
            return _error(409, "Check validation, account status, freeze and current receipt.")
        except (OSError, KeyError, TypeError, IndexError, ValueError, ArithmeticError, RecursionError, AttributeError):
            return _error(400, "Check markets and supply exactly the next closed observation.")

    @app.post("/api/v1/strategies/drafts/{revision_id}/grid-replay")
    async def grid_replay(request: Request, revision_id: str):
        return await run(request, revision_id, "grid", replay_grid)

    @app.post("/api/v1/strategies/drafts/{revision_id}/basket-replay")
    async def basket_replay(request: Request, revision_id: str):
        return await run(request, revision_id, "basket", replay_basket)

    @app.post("/api/v1/strategies/drafts/{revision_id}/margin-replay")
    async def margin_replay(request: Request, revision_id: str):
        return await run(request, revision_id, "margin", replay_margin)

    async def run(request: Request, revision_id: str, kind, replay):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        if not re.fullmatch(r"[a-f0-9]{64}", revision_id):
            return _error(404, "Unknown strategy revision.")
        try:
            draft = _draft_service(state).get(revision_id)
            if not draft or draft["state"] != "validated" or pack_sha256(draft["pack"]) != revision_id:
                return _error(409, f"Save and validate the exact {kind} revision first.")
            plan = draft["pack"].get("execution", {})
            if kind not in plan:
                raise ValueError
            raw = bytearray()
            async for chunk in request.stream():
                if len(raw) + len(chunk) > _LIMIT:
                    return _error(413, f"Choose a recording up to 1 MiB or replay it with krellbot {kind}.")
                raw.extend(chunk)
            tape = json.loads(raw, object_pairs_hook=_unique)
            if not isinstance(tape, dict):
                raise TypeError
            if kind == "basket":
                series = tape.get("series")
                if not isinstance(series, dict) or not all(isinstance(rows, list) for rows in series.values()):
                    raise TypeError
                units = sum(map(len, series.values()))
            else:
                frames = tape.get("frames")
                if not isinstance(frames, list):
                    raise TypeError
                units = len(frames) * len(plan["entries"])
            if units > 50000:
                return _error(413, f"Choose a smaller recording or use krellbot {kind}.")
            result = await run_in_threadpool(replay, draft["pack"], tape)
        except (OSError, KeyError, TypeError, ValueError, ArithmeticError, RecursionError):
            return _error(400, f"Check the {kind}, markets, timeframe, aligned bars and execution settings.")
        return JSONResponse({"revision_id": revision_id, "result": result}, headers=_HEADERS)
