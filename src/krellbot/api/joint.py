"""Inspect a joint pack 3, save that exact revision as a draft and replay it in isolated paper (ADR 1305).

The three loopback routes of the Markets panel. Like the private replay and the paired study, each checks the
session, CSRF token, origin and host before it reads the body, reads at most a fixed number of bytes as one JSON
object with no repeated keys (`_payload`, which also takes UTF-16 or UTF-32 text and a byte-order mark), and does its
work and renders its answer in a worker thread. A refusal carries fixed words only, never the request or a saved
file. Inspecting reads the request alone. Saving goes through the draft store, which keeps the state of a revision it
already holds, and never validates, arms or deploys. A replay runs only a saved revision whose bytes, details and lint
still check out. A revision with no saved file is not saved, and saving it again mends that. A saved copy that is
damaged or incomplete is refused on both routes: the draft store never rewrites a revision file it finds, so saving
again cannot replace it, and the refusal names that file. Whatever the draft store raises, a save answers with what
the two files then hold. `joint_paper.replay` writes nothing to the home and never touches a paper account or a run.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from krellbot.api.predictions import _NO_STORE, _PUBLIC_MESSAGES, _error, _payload
from krellbot.application import joint_paper
from krellbot.application.cross_market_study import REGISTRY_UNAVAILABLE
from krellbot.application.experiment_verifier import ExperimentRefused
from krellbot.application.strategy import StrategyDraftService, _read_regular_file
from krellbot.pack.joint import check_joint
from krellbot.predictions.public_http import PredictionReadError
from krellbot.predictions.replay import MAX_BYTES
from krellbot.research.experiment_manifest import canonical, digest

_PATH = "/api/v1/prediction-joint/"
# A joint pack is a few kilobytes. `_saved` reads no more than this of a saved revision file before it asks the draft
# store for the draft, which reads the details and the pack again its own way.
PACK_BYTES = 64 * 1024
# The request's own fields around a pack or the inputs.
_ENVELOPE = 256
_REVISION = re.compile("[0-9a-f]{64}")
_TERMS = ("reference", "timezone", "cutoff_ms", "strike_usd", "comparison", "venue", "pair", "timeframe")
_INVALID_PACK = (400, "invalid_joint_pack", "Choose a joint pack of at most 64 KiB that passes lint.")
_PACK_CHANGED = (409, "joint_pack_changed", "This pack is not the revision you inspected. Inspect it again.")
_NOT_SAVED = (409, "joint_revision_not_saved", "This revision is not saved. Save it as a draft again.")
_COPY_DAMAGED = (
    409,
    "joint_revision_damaged",
    (
        "The saved copy of this revision is damaged or incomplete, and saving again cannot replace it. "
        "If this answer stays the same a moment later, move <revision SHA-256>.json out of the drafts folder in the "
        "Krellbot home, then save it again as a new draft."
    ),
)
_INVALID_INPUTS = (400, "invalid_joint_inputs", "Check the event recording and the spot history.")
_UNAVAILABLE = (503, "joint_files_unavailable", "The local files for this experiment could not be read or written.")
_FORECASTS_UNAVAILABLE = "The local forecast records could not be read."
_LOCKS_UNAVAILABLE = "The local holdout locks could not be read."
# How long a save waits before it reads a revision once more, for another save of it to write its second file.
_SETTLE_SECONDS = 0.1
# What a damaged request, pack or saved file raises. No answer repeats it.
_DAMAGED = (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, RecursionError)


def _refused(status: int, code: str, message: str) -> JSONResponse:
    return _error(PredictionReadError(status, code, message))


class _Refusal(Exception):
    """Why a saved revision cannot be used: one of the refusals above."""

    def __init__(self, refusal: tuple[int, str, str]):
        super().__init__(refusal[1])
        self.refusal = refusal


def _answer(data: dict) -> JSONResponse:
    """Rendered where it is built, in the worker. Text JSON cannot carry, such as a lone surrogate, is a ValueError."""
    return JSONResponse(data, headers=_NO_STORE)


def _is_revision(value: object) -> bool:
    return isinstance(value, str) and _REVISION.fullmatch(value) is not None


def _passes(pack: object) -> bool:
    """Whether ``pack`` lints as joint pack 3 and fits in a saved revision."""
    return not check_joint(pack) and len(canonical(pack)) <= PACK_BYTES


def _review(body: dict) -> JSONResponse:
    """The terms a person checks before saving, and the revision id the draft store would give these exact bytes."""
    try:
        if set(body) != {"pack"} or not _passes(body["pack"]):
            return _refused(*_INVALID_PACK)
        pack = body["pack"]
        event, terms = pack["event_contract"], pack["spot_input"]
        return _answer(
            {
                "status": "inspected",
                "revision_id": digest(pack),
                "id": pack["id"],
                "provider": event["market"]["provider"],
                "market_id": event["market"]["market_id"],
                "prior_yes": event["forecast"]["probability_yes"],
                "minimum_edge": event["minimum_edge"],
                "max_loss": event["risk"]["max_loss"],
                "rules_digest": pack["rules_digest"],
                "decision_ms": pack["decision_ms"],
                "as_of_ms": pack["as_of_ms"],
                **{key: terms[key] for key in _TERMS},
            }
        )
    except _DAMAGED:
        return _refused(*_INVALID_PACK)


def _saved(drafts: StrategyDraftService, revision: str) -> tuple[dict, str]:
    """The joint pack saved under ``revision`` and its state, exactly as stored. Raises `_Refusal`.

    With no revision file the revision is not saved. A file the system will not open or read is unavailable. Any
    other file that is not the canonical form of a pack that lints and hashes to the revision, or details that do not
    name an unarmed joint draft of that pack's own strategy, is a damaged or incomplete saved copy.
    """
    try:
        path = drafts.revision_path(revision)
        info = os.stat(path)
    except FileNotFoundError:
        raise _Refusal(_NOT_SAVED) from None
    except OSError:
        raise _Refusal(_UNAVAILABLE) from None
    if not stat.S_ISREG(info.st_mode) or info.st_size > PACK_BYTES:
        raise _Refusal(_COPY_DAMAGED)
    raw = _read_regular_file(path, PACK_BYTES)
    if raw is None:
        # A regular file of a size it could be, which the system would not open or read (no permission, an I/O error).
        raise _Refusal(_UNAVAILABLE)
    try:
        if hashlib.sha256(raw).hexdigest() != revision:
            raise _Refusal(_COPY_DAMAGED)
        pack = json.loads(raw)
        if not isinstance(pack, dict) or canonical(pack) != raw or check_joint(pack):
            raise _Refusal(_COPY_DAMAGED)
        draft = drafts.get(revision)
    except FileNotFoundError:
        # The revision file without its details.
        raise _Refusal(_COPY_DAMAGED) from None
    except OSError:
        raise _Refusal(_UNAVAILABLE) from None
    except _DAMAGED:
        raise _Refusal(_COPY_DAMAGED) from None
    if draft is None:
        # The revision file went away while it was read.
        raise _Refusal(_NOT_SAVED)
    if (
        draft["pack_format"] != "joint"
        or draft["state"] not in ("draft", "validated")
        or draft["strategy_id"] != pack["id"]
        or draft["pack"] != pack
        or draft["runnable"] is not False
    ):
        raise _Refusal(_COPY_DAMAGED)
    return pack, draft["state"]


def _save(drafts: StrategyDraftService, body: dict) -> JSONResponse:
    """Save the inspected revision as a draft, as the strategy routes do. Never validates, arms or deploys it."""
    try:
        if set(body) != {"revision_id", "pack"} or not _is_revision(body["revision_id"]) or not _passes(body["pack"]):
            return _refused(*_INVALID_PACK)
    except _DAMAGED:
        return _refused(*_INVALID_PACK)
    pack, revision = body["pack"], body["revision_id"]
    if digest(pack) != revision:
        return _refused(*_PACK_CHANGED)
    try:
        # A revision the store already holds is returned as it is, with its state. Whatever this raises (a copy that
        # is there but damaged, a disk that filled between the two files), the reads below say what the files hold.
        drafts.create(pack)
    except (OSError, *_DAMAGED):
        pass
    try:
        try:
            _, state = _saved(drafts, revision)
        except _Refusal as first:
            if first.refusal is _UNAVAILABLE:
                raise
            # Read once more before refusing: another save of this revision may have been between its two files.
            time.sleep(_SETTLE_SECONDS)
            _, state = _saved(drafts, revision)
    except _Refusal as refusal:
        # No revision file after a save: it could not be written or kept.
        return _refused(*(_UNAVAILABLE if refusal.refusal is _NOT_SAVED else refusal.refusal))
    # Both files read back as this draft, whatever the store call raised.
    return _answer({"status": "saved", "revision_id": revision, "state": state})


def _replay(drafts: StrategyDraftService, home, body: dict) -> JSONResponse:
    """One isolated paper decision of the saved revision on the inputs sent. Nothing is saved or armed."""
    if set(body) != {"revision_id", "inputs"} or not _is_revision(body["revision_id"]):
        return _refused(*_INVALID_INPUTS)
    try:
        pack, _ = _saved(drafts, body["revision_id"])
    except _Refusal as refusal:
        return _refused(*refusal.refusal)
    try:
        return _answer(joint_paper.replay(home, pack, body["inputs"]))
    except ExperimentRefused as exc:
        # The forecast records or holdout locks could not be read, so nothing shows what they hold back.
        message = _FORECASTS_UNAVAILABLE if exc.code == REGISTRY_UNAVAILABLE else _LOCKS_UNAVAILABLE
        return _refused(503, exc.code, message)
    except _DAMAGED as exc:
        text = str(exc) if str(exc) in _PUBLIC_MESSAGES else _INVALID_INPUTS[2]
        return _refused(_INVALID_INPUTS[0], _INVALID_INPUTS[1], text)
    except OSError:
        return _refused(*_UNAVAILABLE)


def register(app: FastAPI) -> None:
    from krellbot.api.app import _draft_service, _gate_state_change

    @app.post(_PATH + "inspect")
    async def joint_inspect(request: Request):
        denied = _gate_state_change(request, request.app.state.krellbot)
        if denied is not None:
            return denied
        body = await _payload(request, PACK_BYTES + _ENVELOPE)
        if isinstance(body, JSONResponse):
            return body
        return await run_in_threadpool(_review, body)

    @app.post(_PATH + "import")
    async def joint_import(request: Request):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        body = await _payload(request, PACK_BYTES + _ENVELOPE)
        if isinstance(body, JSONResponse):
            return body
        return await run_in_threadpool(_save, _draft_service(state), body)

    @app.post(_PATH + "replay")
    async def joint_replay(request: Request):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        # Inputs of the private replay's size: one event recording and one spot history.
        body = await _payload(request, MAX_BYTES + _ENVELOPE)
        if isinstance(body, JSONResponse):
            return body
        return await run_in_threadpool(_replay, _draft_service(state), state.home, body)
