"""Session-protected review of backtest expectations and observed paper counts."""

import asyncio
import json
import math
import re

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from krellbot.api.jobs import compute_run_id, receipt_canonical_sha256
from krellbot.application.strategy_review import StaleReview, review, valid_decision, valid_market

_PATH = "/api/v1/paper/strategy-review"
_HEADERS = {"Cache-Control": "no-store"}


def _summary(runs, link):
    for row in reversed(runs):
        try:
            run, receipt = row["run"], row["receipt"]
            if (
                run["run_id"] == link["run_id"] == compute_run_id(**run["inputs"])
                and run["receipt_canonical_sha256"] == receipt_canonical_sha256(receipt)
                and receipt["pack_sha256"] == run["inputs"]["pack_sha256"]
                and receipt["data_manifest_sha256"] == link["data_manifest_sha256"]
                and all(re.fullmatch(r"\d{4}-\d\d-\d\d", receipt[k]) for k in ("from", "to"))
            ):
                metrics = receipt["metrics"]
                if (
                    type(metrics["trade_count"]) is int
                    and metrics["trade_count"] >= 0
                    and math.isfinite(metrics["total_return_pct"])
                    and math.isfinite(metrics["max_drawdown_pct"])
                ):
                    return {
                        "from": receipt["from"],
                        "to": receipt["to"],
                        "same_dataset": link["same_dataset"],
                        "trade_count": metrics["trade_count"],
                        "total_return_pct": metrics["total_return_pct"],
                        "max_drawdown_pct": metrics["max_drawdown_pct"],
                        "receipt_sha256": run["receipt_canonical_sha256"],
                    }
        except (KeyError, ValueError, ArithmeticError, TypeError, RecursionError):
            continue
    return None


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError
    return data


def _error(status: int, code: str):
    return JSONResponse({"code": code}, status_code=status, headers=_HEADERS)


def _perform(state, venue, pair, choice=None):
    try:
        data = review(state.home, venue, pair, state.jobs.run_evidence(), _summary, choice=choice)
        return JSONResponse(data, headers=_HEADERS)
    except StaleReview:
        return _error(409, "review_changed_or_unavailable")
    except Exception:  # noqa: BLE001 — never return local paths, notes or pack contents
        return _error(500, "review_unavailable")


def register(app: FastAPI) -> None:
    from krellbot.api.app import _gate_get, _gate_state_change

    @app.get(_PATH)
    def read_review(request: Request):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        q = request.query_params
        venue, pair = q.get("venue", ""), q.get("pair", "")
        if len(q.multi_items()) != 2 or not valid_market(venue, pair):
            return _error(400, "invalid_review_market")
        return _perform(state, venue, pair)

    @app.post(_PATH)
    async def record_review(request: Request):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 8192:
                return _error(413, "review_too_large")
            raw.extend(chunk)
        try:
            data = json.loads(raw, object_pairs_hook=_unique)
            if (
                request.query_params
                or request.headers.get("content-type", "").split(";")[0] != "application/json"
                or not isinstance(data, dict)
                or set(data) != {"venue", "pair", "review_key", "decision", "reason"}
                or not all(isinstance(v, str) for v in data.values())
            ):
                raise ValueError
            venue, pair = data.pop("venue"), data.pop("pair")
            if not valid_market(venue, pair) or not valid_decision(**data):
                raise ValueError
        except (ValueError, RecursionError):
            return _error(400, "invalid_review_request")
        return await asyncio.to_thread(_perform, state, venue, pair, data)
