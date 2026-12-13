"""Local paper exposure and risk controls."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from krellbot.application.exposure import paper_exposure

_NO_STORE = {"Cache-Control": "no-store"}


def register(app: FastAPI) -> None:
    from krellbot.api.app import _gate_get

    # The settings routes share the paper entry lock and use state-change authorization.
    from krellbot.api import paper_loss

    paper_loss.register(app)

    @app.get("/api/v1/paper/exposure")
    def exposure(request: Request):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        if request.query_params:
            return JSONResponse({"code": "unexpected_parameter"}, status_code=400, headers=_NO_STORE)
        return JSONResponse(paper_exposure(state.home), headers=_NO_STORE)
