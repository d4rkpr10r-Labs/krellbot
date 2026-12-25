"""Replay a saved, validated grid, basket or margin revision over a recording sent in the request.

Nothing is saved, armed or sent to a venue.
"""

from __future__ import annotations

import json
import re

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from krellbot.api.predictions import _unique_keys
from krellbot.application.basket import replay_basket
from krellbot.application.margin_replay import replay_margin
from krellbot.application.strategy import StrategyDraftService
from krellbot.backtest.receipt import pack_sha256
from krellbot.execution.grid import replay_grid
from krellbot.pack.lint import check_document

# One recording per request. Within this size most replays take about a second. Each indicator adds work for
# every bar, so a plan with many long indicators can take a minute or more; it runs in a worker thread.
# A basket recording this size holds at most about 13,000 frames across its series, far fewer than the engine
# allows. The largest answers measured stayed under 8 MB, and indicators add time as above.
# A margin recording this size holds at most about 6,700 bars of trades and marks. The largest answer measured, two
# fills on every bar, was about 5 MB and took half a second. Ten 599-bar indicators took up to about three seconds.
MAX_BYTES = 1024 * 1024
_NO_STORE = {"Cache-Control": "no-store"}
_REVISION = re.compile("[0-9a-f]{64}")
_NOT_FOUND = (404, "draft_not_found", "Unknown strategy revision.")
_INVALID_REQUEST = (400, "invalid_request", "Send the recording as a JSON body, without query parameters.")
_TOO_LARGE = (413, "recording_too_large", "Choose a recording of at most 1 MiB.")
# Each kind of replay refuses a revision that is not a validated plan of its kind, a saved revision it cannot read
# and inputs its engine refuses. A basket's replay also checks the plan's markets and targets against each other,
# and a margin replay checks the contract terms against the plan.
_REFUSALS = {
    "grid": (
        (409, "grid_not_validated", "Save and validate this exact grid revision first."),
        (500, "grid_revision_unreadable", "The saved revision could not be read."),
        (
            400,
            "invalid_grid_recording",
            "Check the recording's market, timeframe, bars and books. A replay stops above 100,000 fills.",
        ),
    ),
    "basket": (
        (409, "basket_not_validated", "Save and validate this exact basket revision first."),
        (500, "basket_revision_unreadable", "The saved revision could not be read."),
        (
            400,
            "invalid_basket_inputs",
            (
                "Check the recording's venue, timeframe, cash, fee, series and frozen bars, and the basket's "
                "markets and targets."
            ),
        ),
    ),
    "margin": (
        (409, "margin_not_validated", "Save and validate this exact margin plan revision first."),
        (500, "margin_revision_unreadable", "The saved revision could not be read."),
        (
            400,
            "invalid_margin_recording",
            (
                "Check the recording's market, timeframe, cash, fee, trade and mark bars, contract terms, carry "
                "rates and frozen bars."
            ),
        ),
    ),
}


def _refused(status: int, code: str, message: str) -> JSONResponse:
    """Fixed words only: a recording or a damaged file never reaches the answer."""
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status, headers=_NO_STORE)


def register(app: FastAPI) -> None:
    from krellbot.api.app import _draft_service, _gate_state_change

    async def replay(request: Request, revision_id: str, kind: str):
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
        return await run_in_threadpool(_replay, _draft_service(state), revision_id, bytes(raw), kind)

    @app.post("/api/v1/strategies/drafts/{revision_id}/grid-replay")
    async def grid_replay(request: Request, revision_id: str):
        return await replay(request, revision_id, "grid")

    @app.post("/api/v1/strategies/drafts/{revision_id}/basket-replay")
    async def basket_replay(request: Request, revision_id: str):
        return await replay(request, revision_id, "basket")

    @app.post("/api/v1/strategies/drafts/{revision_id}/margin-replay")
    async def margin_replay(request: Request, revision_id: str):
        return await replay(request, revision_id, "margin")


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


def _replay(drafts: StrategyDraftService, revision_id: str, raw: bytes, kind: str) -> JSONResponse:
    """Replay the saved revision this id names, if it is a validated plan of this kind. Runs in a worker thread."""
    not_validated, unreadable, invalid = _REFUSALS[kind]
    try:
        draft = drafts.get(revision_id)
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        return _refused(*unreadable)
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
        or kind not in pack["execution"]
    ):
        return _refused(*not_validated)
    engine = {"grid": replay_grid, "basket": replay_basket, "margin": replay_margin}[kind]
    try:
        result = engine(pack, json.loads(raw, object_pairs_hook=_unique_keys))
    except (ValueError, TypeError, KeyError, ArithmeticError, RecursionError):
        return _refused(*invalid)
    return JSONResponse({"revision_id": revision_id, "result": result}, headers=_NO_STORE)
