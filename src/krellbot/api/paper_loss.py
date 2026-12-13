"""Local settings and read-only loss status."""

from fastapi import Request
from fastapi.responses import JSONResponse

from krellbot.api.predictions import _payload
from krellbot.application import global_loss, live_gate

_PATH = "/api/v1/paper/global-loss"
_HEADERS = {"Cache-Control": "no-store"}


def register(app):
    from krellbot.api.app import _gate_get, _gate_state_change

    @app.get(_PATH)
    def status(request: Request):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        return denied if denied is not None else _reply(state.home)

    @app.put(_PATH)
    async def settings(request: Request):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        data = await _payload(request, 4096)
        return _reply(state.home, data) if isinstance(data, dict) else data


def _reply(home, data=None):
    try:
        if data is not None:
            live_gate.check_paper_loss(home, update=data)
        return JSONResponse(
            {**global_loss.report(home), "frozen": live_gate.freeze_state(home).engaged}, headers=_HEADERS
        )
    except (ValueError, TypeError, OSError, ArithmeticError) as exc:
        status, code = 503, "paper_loss_unknown"
        if str(exc) == "loss_policy_changed":
            status, code = 409, "loss_policy_changed"
        elif (
            data is not None
            and isinstance(exc, (ValueError, TypeError))
            and str(exc) not in ("loss_policy_unknown", "freeze_lock_busy")
        ):
            status, code = 400, "invalid_loss_policy"
        return JSONResponse({"code": code}, status_code=status, headers=_HEADERS)
