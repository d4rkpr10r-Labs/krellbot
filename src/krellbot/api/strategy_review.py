"""Session-gated read and append routes for the strategy review log (``application.strategy_review``).

``GET /api/v1/paper/strategy-review?venue=&pair=`` takes the read gate. It
answers 200 whenever a paper run is armed there, with the history and, when
the comparison cannot run, ``evidence`` null and the comparison's own reason.
``POST`` takes the state-change gate (loopback origin, session, CSRF) before
its body is read, then at most ``BODY_MAX`` bytes of JSON with exactly
``venue``, ``pair``, ``review_key``, ``decision`` and ``reason``; it needs
evidence. Every answer is ``no-store``; a refusal is ``{schema_version, code,
message}`` whose message never repeats the request.
"""

from __future__ import annotations

import asyncio
import json

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from krellbot.application import strategy_review
from krellbot.application.paper_replay_compare import SCHEMA_VERSION

ROUTE = "/api/v1/paper/strategy-review"
BODY_MAX = 8192
_FIELDS = {"venue", "pair", "review_key", "decision", "reason"}
_HEADERS = {"Cache-Control": "no-store"}


def _refused(status_code: int, code: str, message: str) -> Response:
    return JSONResponse(
        {"schema_version": SCHEMA_VERSION, "code": code, "message": message},
        status_code=status_code,
        headers=_HEADERS,
    )


def _unique(pairs: list) -> dict:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError
    return data


def register(app: FastAPI) -> None:
    from krellbot.api.app import _PAPER_FILLS_PAIR, _gate_get, _gate_state_change, _state
    from krellbot.pack.venue_registry import paper_venues

    def market(venue: object, pair: object) -> Response | None:
        if not isinstance(venue, str) or venue not in paper_venues(2):
            return _refused(400, "invalid_venue", "venue must be a known venue id, e.g. coinbase")
        if not isinstance(pair, str) or _PAPER_FILLS_PAIR.fullmatch(pair) is None:
            return _refused(400, "invalid_pair", "pair must be a pair id such as ETH-USD or BTCUSDT")
        return None

    async def answer(call, s, venue: str, pair: str, **kwargs) -> Response:
        jobs = getattr(s, "jobs", None)
        try:
            # It reads the journal, the wallet, datasets and stored research runs, and replays a backtest.
            body = await asyncio.to_thread(
                call,
                s.home,
                venue,
                pair,
                read_runs=jobs.run_evidence if jobs is not None else None,
                read_history=jobs.stored_backtest if jobs is not None else None,
                **kwargs,
            )
        except strategy_review.ReviewRefused as exc:
            return _refused(exc.status, exc.code, exc.message)
        except Exception:  # noqa: BLE001 — any other failure reads "unavailable", never its text.
            return _refused(500, "review_unavailable", "Krellbot could not read or record this review.")
        return JSONResponse(body, status_code=200, headers=_HEADERS)

    @app.get(ROUTE)
    async def read_strategy_review(request: Request) -> Response:
        """The review of the paper run on one market: evidence, its key, and the decisions recorded."""
        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        query = request.query_params
        if sorted(key for key, _value in query.multi_items()) != ["pair", "venue"]:
            return _refused(400, "invalid_review_request", "Ask with one venue and one pair.")
        refused = market(query["venue"], query["pair"])
        if refused is not None:
            return refused
        return await answer(strategy_review.review, s, query["venue"], query["pair"])

    @app.post(ROUTE)
    async def record_strategy_review(request: Request) -> Response:
        """Append one decision to the review log. It changes nothing else."""
        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > BODY_MAX:
                return _refused(413, "review_too_large", "Send at most 8192 bytes.")
            raw.extend(chunk)
        invalid = _refused(
            400, "invalid_review_request", "Send JSON with venue, pair, review_key, decision and reason only."
        )
        try:
            data = json.loads(raw, object_pairs_hook=_unique)
        except (ValueError, TypeError, RecursionError):
            return invalid
        if (
            request.query_params
            or request.headers.get("content-type", "").split(";")[0].strip() != "application/json"
            or not isinstance(data, dict)
            or set(data) != _FIELDS
            or not all(isinstance(data[name], str) for name in _FIELDS)
        ):
            return invalid
        refused = market(data["venue"], data["pair"])
        if refused is not None:
            return refused
        return await answer(
            strategy_review.record,
            s,
            data["venue"],
            data["pair"],
            review_key=data["review_key"],
            decision=data["decision"],
            reason=data["reason"],
        )
