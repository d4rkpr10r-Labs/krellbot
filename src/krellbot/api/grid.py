"""Replay a saved, validated grid, basket or margin revision over a recording sent in the request.

A replay saves nothing, arms nothing and sends nothing to a venue. A validated grid, basket or margin plan can also
open a forward paper account (``application.forward``), advanced one closed bar at a time. A recorded market can open
one forward maker account (``application.forward_maker``), advanced one recorded book at a time.
"""

from __future__ import annotations

import json
import re

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from krellbot.api.predictions import _unique_keys
from krellbot.application import forward, forward_maker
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
# fills on every bar, was about 5 MB and took half a second. More indicators take longer: ten 599-bar indicators
# took up to about three seconds, and fifty about 20 seconds.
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


_FORWARD_ACTIONS = {
    "start": {"action", "observation"},
    "read": {"action"},
    "advance": {"action", "receipt", "observation"},
    "close": {"action", "receipt"},
}
_FORWARD_COMMAND = (
    400,
    "invalid_forward_command",
    "Send one action, start, read, advance or close, with exactly its fields.",
)
# Every refusal leaves the account as it was.
_FORWARD_REFUSALS = {
    "invalid_forward_observation": (
        400,
        (
            "Start with 2 to 2,048 bars of each market that end with the latest closed bar. Then send exactly the "
            "next bar of every market once it has closed, and for a margin plan its mark and any rate due at its "
            "open."
        ),
    ),
    "forward_plan_refused": (
        409,
        "This basket cannot run: its markets, targets and account cap do not fit together. Change the plan first.",
    ),
    "forward_account_not_found": (404, "This revision has no forward paper account."),
    "forward_account_exists": (409, "This revision already has a forward paper account."),
    "forward_entries_frozen": (409, "Entries are frozen. Release them before starting a forward paper account."),
    "forward_receipt_stale": (409, "The account has changed since this receipt. Read it again."),
    "forward_close_requested": (409, "A close was already requested for this account."),
    "forward_account_closed": (409, "This account is closed."),
    "forward_history_full": (
        409,
        "The account reached the replay limit of 100,000 bars, 1,000,000 book rows or 100,000 fills.",
    ),
    "forward_replay_changed": (409, "This version replays the account's history differently, so it was not changed."),
    "forward_busy": (409, "Another paper entry change is in progress. Try again."),
    "forward_account_unreadable": (500, "The forward paper account could not be read."),
    "forward_account_unwritable": (500, "The forward paper account could not be saved."),
}


# A maker command names a market and at most a receipt or five settings, so the quote replay's limit fits it.
MAKER_BYTES = 4096
_MAKER_ACTIONS = {
    "start": {"action", "venue", "pair", "settings"},
    "read": {"action", "venue", "pair"},
    "advance": {"action", "venue", "pair", "receipt"},
    "close": {"action", "venue", "pair", "receipt"},
}
_MAKER_REQUEST = (400, "invalid_request", "Send the command as a JSON body, without query parameters.")
_MAKER_TOO_LARGE = (413, "maker_request_too_large", "Send a command of at most 4,096 bytes.")
# Every refusal leaves the account as it was. A maker account is a forward paper account, so the forward account's
# own checks give most of them: each has its own code here.
_MAKER_REFUSALS = {
    "invalid_maker_command": (
        400,
        "invalid_maker_command",
        (
            "Send one action, start, read, advance or close, with exactly its fields, for a Coinbase or Kraken pair "
            "the recorder supports. A start also needs a pair that reads as one base and quote: a Kraken symbol "
            "that reads two ways, such as SHIBUSD, has no maker account. A start's settings are cash, quantity, "
            "max_inventory, lifetime and reprice_bps, within the quote replay's limits."
        ),
    ),
    "maker_book_unavailable": (
        409,
        "maker_book_unavailable",
        (
            "The newest book recorded under the pair the account started with, or for a start the pair sent, cannot "
            "be used: none is recorded, it cannot be read or its time is ahead of this computer's clock. A start "
            "also needs one recorded in the last 30 seconds."
        ),
    ),
    "maker_no_new_book": (
        409,
        "maker_no_new_book",
        "No newer book has been recorded under the pair the account started with since its last one.",
    ),
    "forward_account_not_found": (404, "maker_account_not_found", "This market has no maker account."),
    "forward_account_exists": (
        409,
        "maker_account_exists",
        "This market already has a maker account. Its settings cannot be replaced.",
    ),
    "forward_entries_frozen": (
        409,
        "maker_entries_frozen",
        "Entries are frozen. Release them before starting a maker account.",
    ),
    "forward_receipt_stale": (409, "maker_receipt_stale", "The account has changed since this receipt. Read it again."),
    "forward_close_requested": (409, "maker_close_requested", "A close was already requested for this account."),
    "forward_account_closed": (409, "maker_account_closed", "This account is closed."),
    "forward_history_full": (409, "maker_history_full", "The account has read its limit of 10,000 books."),
    "forward_busy": (409, "maker_busy", "Another paper entry change is in progress. Try again."),
    "maker_fill_model_changed": (
        409,
        "maker_fill_model_changed",
        (
            "This version fills the account's quotes differently, so it was not changed. While it holds units, a "
            "paper loss limit in its currency freezes new entries once its last book goes stale: step or close it "
            "with the version that opened it, or retire its file by hand as the Forward paper accounts guide "
            "describes."
        ),
    ),
    "forward_account_unreadable": (500, "maker_account_unreadable", "The maker account could not be read."),
    "forward_account_unwritable": (500, "maker_account_unwritable", "The maker account could not be saved."),
}


def _refused(status: int, code: str, message: str) -> JSONResponse:
    """Fixed words only: a recording or a damaged file never reaches the answer."""
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status, headers=_NO_STORE)


def register(app: FastAPI) -> None:
    from krellbot.api.app import _draft_service, _gate_state_change

    async def accept(request: Request, revision_id: str):
        """The request body, or the refusal of the first check it fails, in this order."""
        denied = _gate_state_change(request, request.app.state.krellbot)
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
        return bytes(raw)

    async def replay(request: Request, revision_id: str, kind: str):
        raw = await accept(request, revision_id)
        if not isinstance(raw, bytes):
            return raw
        # The saved revision, the replay and its JSON, which can reach about 15 MB, stay off the event loop.
        drafts = _draft_service(request.app.state.krellbot)
        return await run_in_threadpool(_replay, drafts, revision_id, raw, kind)

    @app.post("/api/v1/strategies/drafts/{revision_id}/grid-replay")
    async def grid_replay(request: Request, revision_id: str):
        return await replay(request, revision_id, "grid")

    @app.post("/api/v1/strategies/drafts/{revision_id}/basket-replay")
    async def basket_replay(request: Request, revision_id: str):
        return await replay(request, revision_id, "basket")

    @app.post("/api/v1/strategies/drafts/{revision_id}/margin-replay")
    async def margin_replay(request: Request, revision_id: str):
        return await replay(request, revision_id, "margin")

    @app.post("/api/v1/strategies/drafts/{revision_id}/forward-paper")
    async def forward_paper(request: Request, revision_id: str):
        raw = await accept(request, revision_id)
        if not isinstance(raw, bytes):
            return raw
        state = request.app.state.krellbot
        # Every replay, file and lock wait of a step runs in a worker thread.
        return await run_in_threadpool(_forward, _draft_service(state), state.home, revision_id, raw)

    @app.post("/api/v1/paper/forward-maker")
    async def forward_maker_command(request: Request):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        if request.query_params or request.headers.get("content-type", "").split(";")[0] != "application/json":
            return _refused(*_MAKER_REQUEST)
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > MAKER_BYTES:
                return _refused(*_MAKER_TOO_LARGE)
            raw.extend(chunk)
        # The freeze, the recording, the account file and the lock are all read in a worker thread.
        return await run_in_threadpool(_forward_maker, state.home, bytes(raw))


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


def _plan(drafts: StrategyDraftService, revision_id: str, kind: str | None) -> dict | JSONResponse:
    """The saved revision this id names if it is a validated plan of this kind, or the refusal.

    A forward account's start names no kind: a saved basket or margin plan is checked as one, and anything else as a
    grid.
    """
    not_validated, unreadable, _invalid = _REFUSALS[kind or "grid"]
    try:
        draft = drafts.get(revision_id)
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        return _refused(*unreadable)
    if draft is None:
        return _refused(*_NOT_FOUND)
    pack = draft["pack"]
    if kind is None:
        execution = pack.get("execution") if isinstance(pack, dict) else None
        named = [name for name in ("basket", "margin") if isinstance(execution, dict) and name in execution]
        kind = named[0] if named else "grid"
        not_validated = _REFUSALS[kind][0]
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
    return pack


def _replay(drafts: StrategyDraftService, revision_id: str, raw: bytes, kind: str) -> JSONResponse:
    """Replay the saved revision this id names, if it is a validated plan of this kind. Runs in a worker thread."""
    pack = _plan(drafts, revision_id, kind)
    if isinstance(pack, JSONResponse):
        return pack
    invalid = _REFUSALS[kind][2]
    engine = {"grid": replay_grid, "basket": replay_basket, "margin": replay_margin}[kind]
    try:
        result = engine(pack, json.loads(raw, object_pairs_hook=_unique_keys))
    except (ValueError, TypeError, KeyError, ArithmeticError, RecursionError):
        return _refused(*invalid)
    return JSONResponse({"revision_id": revision_id, "result": result}, headers=_NO_STORE)


def _forward(drafts: StrategyDraftService, home, revision_id: str, raw: bytes) -> JSONResponse:
    """Run one forward paper command in a worker thread. After the start, the account holds its own plan."""
    try:
        command = json.loads(raw, object_pairs_hook=_unique_keys)
    except (ValueError, RecursionError):
        command = None
    action = command.get("action") if isinstance(command, dict) else None
    if not isinstance(action, str) or set(command) != _FORWARD_ACTIONS.get(action):
        return _refused(*_FORWARD_COMMAND)
    try:
        if action == "start":
            pack = _plan(drafts, revision_id, None)
            if isinstance(pack, JSONResponse):
                return pack
            view = forward.start(home, revision_id, pack, command["observation"])
        elif action == "read":
            view = forward.read(home, revision_id)
        elif action == "advance":
            view = forward.advance(home, revision_id, command["receipt"], command["observation"])
        else:
            view = forward.close(home, revision_id, command["receipt"])
    except forward.Refusal as refusal:
        response = _refused(_FORWARD_REFUSALS[refusal.code][0], refusal.code, _FORWARD_REFUSALS[refusal.code][1])
        if refusal.code == "forward_busy":
            response.headers["Retry-After"] = "1"
        return response
    return JSONResponse(view, headers=_NO_STORE)


def _forward_maker(home, raw: bytes) -> JSONResponse:
    """Run one maker account command in a worker thread."""
    try:
        command = json.loads(raw, object_pairs_hook=_unique_keys)
    except (ValueError, RecursionError):
        command = None
    action = command.get("action") if isinstance(command, dict) else None
    try:
        if not isinstance(action, str) or set(command) != _MAKER_ACTIONS.get(action):
            raise forward.Refusal("invalid_maker_command")
        venue, pair = command["venue"], command["pair"]
        if action == "start":
            view = forward_maker.start(home, venue, pair, command["settings"])
        elif action == "read":
            view = forward_maker.read(home, venue, pair)
        elif action == "advance":
            view = forward_maker.advance(home, venue, pair, command["receipt"])
        else:
            view = forward_maker.close(home, venue, pair, command["receipt"])
    except forward.Refusal as refusal:
        response = _refused(*_MAKER_REFUSALS[refusal.code])
        if refusal.code == "forward_busy":
            response.headers["Retry-After"] = "1"
        return response
    return JSONResponse(view, headers=_NO_STORE)
