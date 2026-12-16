"""Authenticated, wallet-independent grid replays of saved strategy revisions."""

from __future__ import annotations

import json
import re

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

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

    @app.post("/api/v1/strategies/drafts/{revision_id}/grid-replay")
    async def grid_replay(request: Request, revision_id: str):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        if not re.fullmatch(r"[a-f0-9]{64}", revision_id):
            return _error(404, "Unknown strategy revision.")
        try:
            draft = _draft_service(state).get(revision_id)
            if not draft or draft["state"] != "validated" or pack_sha256(draft["pack"]) != revision_id:
                return _error(409, "Save and validate the exact grid revision first.")
            raw = bytearray()
            async for chunk in request.stream():
                if len(raw) + len(chunk) > _LIMIT:
                    return _error(413, "Choose a recording up to 1 MiB or replay it with krellbot grid.")
                raw.extend(chunk)
            tape = json.loads(raw, object_pairs_hook=_unique)
            frames = tape.get("frames") if isinstance(tape, dict) else None
            if not isinstance(frames, list):
                raise TypeError
            if len(frames) * len(draft["pack"]["execution"]["entries"]) > 50000:
                return _error(413, "Use krellbot grid for more than 50,000 level and frame combinations.")
            result = await run_in_threadpool(replay_grid, draft["pack"], tape)
        except (OSError, KeyError, TypeError, ValueError, ArithmeticError, RecursionError):
            return _error(400, "Check the grid, market, timeframe, candle sequence and book observations.")
        return JSONResponse({"revision_id": revision_id, "result": result}, headers=_HEADERS)
