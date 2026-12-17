"""Explicit, workstation-local transfer actions for frozen BTC studies."""

import json
from threading import Lock

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from krellbot.api.joint import owned_revision, require_digest
from krellbot.application import study_transfer
from krellbot.research.experiment_manifest import MAX_BYTES, _unique
from krellbot.research.holdout_locks import HoldoutLockRefusal


def _reply(body, status=200):
    return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store"})


def _operate(home, action, body):
    header, sep, data = body.partition(b"\n")
    if not sep or len(header) > 1024:
        raise ValueError
    info = json.loads(header.decode("utf-8"), object_pairs_hook=_unique)
    keys = {"draft_size", "index"} if action == "rerun" else {"draft_size"}
    if isinstance(info, dict) and "joint" in info and action != "inspect":
        keys.add("joint")
    if not isinstance(info, dict) or set(info) != keys:
        raise ValueError
    n = info["draft_size"]
    if type(n) is not int or not 0 <= n <= min(MAX_BYTES, len(data)) or len(data) - n > MAX_BYTES:
        raise ValueError
    joint = None
    if "joint" in info:
        ref = info["joint"]
        if not isinstance(ref, dict) or set(ref) != {"revision_id", "receipt_sha256"}:
            raise ValueError
        expected = require_digest(ref["receipt_sha256"])
        owned = owned_revision(home, ref["revision_id"])
        if owned is None:
            return _reply({"status": "unverifiable"}, 409)
        joint = owned["pack"], expected
    result = study_transfer.operate(
        home, action, draft=bytes(data[:n]) or None, cases=bytes(data[n:]) or None, index=info.get("index"), joint=joint
    )
    return _reply(result)


def register(app):
    from krellbot.api.app import _gate_state_change

    busy = Lock()

    @app.post("/api/v1/prediction-study/{action}")
    async def study_action(request: Request, action: str):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        if request.query_params or action not in {"compare", "export", "inspect", "verify", "rerun"}:
            return _reply({"status": "unverifiable"}, 400)
        if not busy.acquire(blocking=False):
            return _reply({"status": "busy"}, 409)
        try:
            limit = 1025 + MAX_BYTES * (1 if action in {"inspect", "compare", "export"} else 2)
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > limit:
                    return _reply({"status": "unverifiable"}, 413)
                body.extend(chunk)
            return await run_in_threadpool(_operate, state.home, action, body)
        except (HoldoutLockRefusal, OSError):
            return _reply({"status": "unverifiable"}, 409)
        except (ValueError, TypeError, ArithmeticError, RecursionError, KeyError, AttributeError):
            return _reply({"status": "unverifiable"}, 400)
        finally:
            busy.release()
