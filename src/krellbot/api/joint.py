"""Explicit draft inspection, import and isolated joint paper decisions."""

import hashlib
import json
import re
from threading import Lock

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from krellbot.application import joint_paper
from krellbot.application.strategy import StrategyDraftService, _read_regular_file
from krellbot.pack.joint import check_joint
from krellbot.research.experiment_manifest import MAX_BYTES, canonical, digest
from krellbot.research.holdout_locks import HoldoutLockRefusal

_MAX_PACK = 65536
_KEYS = {"inspect": {"pack"}, "import": {"pack", "revision_id"}, "replay": {"inputs", "revision_id"}}


def _response(data, status=200):
    return JSONResponse(data, status_code=status, headers={"Cache-Control": "no-store"})


def _inspection(pack):
    if len(canonical(pack)) > _MAX_PACK or check_joint(pack):
        raise ValueError
    event = pack["event_contract"]
    terms = pack["spot_input"]
    return {
        "status": "inspected",
        "revision_id": digest(pack),
        "id": pack["id"],
        **event["market"],
        "prior_yes": event["forecast"]["probability_yes"],
        "minimum_edge": event["minimum_edge"],
        "max_loss": event["risk"]["max_loss"],
        "rules_sha256": pack["rules_sha256"],
        "decision_ms": pack["decision_ms"],
        "as_of_ms": pack["as_of_ms"],
        **terms,
    }


def require_digest(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError
    return value


def _operate(home, action, body):
    if set(body) != _KEYS[action]:
        raise ValueError
    if action == "inspect":
        return _response(_inspection(body["pack"]))
    revision = body["revision_id"]
    if action == "import":
        pack = body["pack"]
        require_digest(revision)
        if _inspection(pack)["revision_id"] != revision:
            return _response({"code": "revision_changed"}, 409)
        StrategyDraftService(home).create(pack)
    owned = owned_revision(home, revision)
    if owned is None:
        return _response({"code": "revision_changed"}, 409)
    if action == "import":
        return _response({"revision_id": revision, "status": "saved", "state": owned["state"]})
    return _response(joint_paper.replay(home, owned["pack"], body["inputs"]))


def owned_revision(home, revision):
    """Read one exact, unarmed joint revision for the local replay and study routes."""
    require_digest(revision)
    drafts = StrategyDraftService(home)
    raw = _read_regular_file(drafts.revision_path(revision), _MAX_PACK)
    if not raw or hashlib.sha256(raw).hexdigest() != revision:
        return None
    pack = json.loads(raw)
    if canonical(pack) != raw or check_joint(pack):
        return None
    owned = drafts.get(revision)
    if (
        not owned
        or owned["pack_format"] != "joint"
        or owned["state"] not in {"draft", "validated"}
        or owned["strategy_id"] != pack["id"]
        or canonical(owned["pack"]) != raw
        or owned["runnable"]
    ):
        return None
    return owned


def register(app):
    from krellbot.api.app import _gate_state_change
    from krellbot.api.predictions import _payload

    busy = Lock()

    @app.post("/api/v1/prediction-joint/{action}")
    async def handle(request: Request, action: str):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        if request.query_params or action not in _KEYS:
            return _response({"code": "invalid_request"}, 400)
        if not busy.acquire(blocking=False):
            return _response({"code": "joint_busy"}, 409)
        try:
            data = await _payload(request, (MAX_BYTES if action == "replay" else _MAX_PACK) + 256)
            if isinstance(data, JSONResponse):
                return data
            return await run_in_threadpool(_operate, state.home, action, data)
        except (ValueError, TypeError, ArithmeticError, RecursionError, KeyError, AttributeError):
            return _response({"code": "invalid_inputs"}, 400)
        except (HoldoutLockRefusal, OSError):
            return _response({"code": "joint_unavailable"}, 409)
        finally:
            busy.release()
