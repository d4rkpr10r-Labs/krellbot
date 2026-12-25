"""Replay a saved, validated grid revision over a recording sent in the request. Nothing is saved or armed."""

from __future__ import annotations

import json
import re

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from krellbot.api.predictions import _unique_keys
from krellbot.application.strategy import StrategyDraftService
from krellbot.backtest.receipt import pack_sha256
from krellbot.execution.grid import replay_grid
from krellbot.pack.lint import check_document

# One recording per request. Within this size most replays take about a second. Each indicator adds work for
# every bar, so a plan with many long indicators can take a minute or more; it runs in a worker thread.
MAX_BYTES = 1024 * 1024
_NO_STORE = {"Cache-Control": "no-store"}
_REVISION = re.compile("[0-9a-f]{64}")
_NOT_FOUND = (404, "draft_not_found", "Unknown strategy revision.")
_NOT_VALIDATED = (409, "grid_not_validated", "Save and validate this exact grid revision first.")
_UNREADABLE = (500, "grid_revision_unreadable", "The saved revision could not be read.")
_INVALID_REQUEST = (400, "invalid_request", "Send the recording as a JSON body, without query parameters.")
_TOO_LARGE = (413, "recording_too_large", "Choose a recording of at most 1 MiB.")
_INVALID_RECORDING = (
    400,
    "invalid_grid_recording",
    "Check the recording's market, timeframe, bars and books. A replay stops above 100,000 fills.",
)


def _refused(status: int, code: str, message: str) -> JSONResponse:
    """Fixed words only: a recording or a damaged file never reaches the answer."""
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status, headers=_NO_STORE)


def register(app: FastAPI) -> None:
    from krellbot.api.app import _draft_service, _gate_state_change

    @app.post("/api/v1/strategies/drafts/{revision_id}/grid-replay")
    async def grid_replay(request: Request, revision_id: str):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        if not _REVISION.fullmatch(revision_id):
            return _refused(*_NOT_FOUND)
        if request.query_params or request.headers.get("content-type", "").split(";")[0] != "application/json":
            return _refused(*_INVALID_REQUEST)
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > MAX_BYTES:
                return _refused(*_TOO_LARGE)
            raw.extend(chunk)
        # The saved revision, the replay and its JSON, which can reach about 15 MB, stay off the event loop.
        return await run_in_threadpool(_replay, _draft_service(state), revision_id, bytes(raw))


def _too_deep(pack: object) -> bool:
    """Whether a pack nests past 64 levels, far beyond any valid plan. The check itself recurses, so it cannot say."""
    level = [pack]
    for _ in range(64):
        level = [
            child
            for value in level
            if isinstance(value, (dict, list))
            for child in (value.values() if isinstance(value, dict) else value)
        ]
        if not level:
            return False
    return True


def _replay(drafts: StrategyDraftService, revision_id: str, raw: bytes) -> JSONResponse:
    """Replay the saved revision this id names, if it is a validated grid. Runs in a worker thread."""
    try:
        draft = drafts.get(revision_id)
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        return _refused(*_UNREADABLE)
    if draft is None:
        return _refused(*_NOT_FOUND)
    pack = draft["pack"]
    # The id is the SHA-256 of the pack's canonical JSON. A saved state can be edited by hand or predate a
    # lint rule, so the document is checked again, as the engine will check it, before any replay.
    if (
        _too_deep(pack)
        or pack_sha256(pack) != revision_id
        or draft["state"] != "validated"
        or draft["pack_format"] != "spot_plan"
        or check_document(pack)
        or "grid" not in pack["execution"]
    ):
        return _refused(*_NOT_VALIDATED)
    try:
        result = replay_grid(pack, json.loads(raw, object_pairs_hook=_unique_keys))
    except (ValueError, TypeError, KeyError, ArithmeticError, RecursionError):
        return _refused(*_INVALID_RECORDING)
    return JSONResponse({"revision_id": revision_id, "result": result}, headers=_NO_STORE)
