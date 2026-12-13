"""Session-gated, read-only simulation experiments for active paper runs."""

from functools import partial

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from krellbot.application.paper_replay_compare import REPLAY_VENUES, project_replay_compare
from krellbot.application.spot_variants import bar_sensitivity, stop_variant
from krellbot.backtest.engine import STOP_MODELS


def register(app: FastAPI) -> None:
    from krellbot.api.app import _PAPER_FILLS_PAIR, _gate_get

    @app.get("/api/v1/paper/stop-variant")
    def variant(request: Request):
        return simulate(request, stop_variant)

    @app.get("/api/v1/paper/bar-sensitivity")
    def sensitivity(request: Request):
        return simulate(request, bar_sensitivity)

    def simulate(request: Request, calculation):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        q = request.query_params
        headers = {"Cache-Control": "no-store"}
        venue, pair, model = q.get("venue", ""), q.get("pair", ""), q.get("stop_model", "")
        if (
            len(q.multi_items()) != 3
            or venue not in REPLAY_VENUES
            or not _PAPER_FILLS_PAIR.fullmatch(pair)
            or model not in STOP_MODELS
        ):
            return JSONResponse(
                {"code": "invalid_stop_variant", "message": "Select a supported market and stop rule."},
                status_code=400,
                headers=headers,
            )
        try:
            body = project_replay_compare(
                state.home,
                venue=venue,
                pair=pair,
                read_runs=state.jobs.run_evidence,
                variant=partial(calculation, stop_model=model),
            )
        except Exception:  # noqa: BLE001 — never return file paths or exception text.
            return JSONResponse(
                {"code": "variant_unavailable", "message": "The simulation could not be verified."},
                status_code=500,
                headers=headers,
            )
        if body is None:
            return JSONResponse(
                {"code": "no_paper_arm", "message": "No active paper run on this market."},
                status_code=404,
                headers=headers,
            )
        if body["status"] == "unavailable":
            body = {k: body[k] for k in ("schema_version", "status", "unavailable")}
        return JSONResponse(body, headers=headers)
