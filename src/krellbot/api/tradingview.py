"""Signed paper activations from a paired session on this computer."""

import hmac
import ipaddress
import re
import time
from collections import deque

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from krellbot.application.live_gate import freeze_state
from krellbot.application.tradingview import MAX_ALERT_BYTES
from krellbot.application.tradingview_delivery import deliver, mapping

_PATH = "/api/v1/alerts/tradingview"
_HEADERS = {"Cache-Control": "no-store"}


def _answer(status, code):
    return JSONResponse({"code": code, "mode": "paper"}, status_code=status, headers=_HEADERS)


def _local(request):
    try:
        return (
            request.client is not None
            and ipaddress.ip_address(request.client.host).is_loopback
            and not request.query_params
            and not any(
                name == "forwarded" or name.startswith(("x-forwarded-", "tailscale-")) for name in request.headers
            )
        )
    except ValueError:
        return False


def register(app: FastAPI):
    from krellbot.api.app import _app_now, _gate_get, _gate_state_change

    route = mapping()
    attempts = deque()

    @app.get(_PATH)
    async def status(request: Request):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        if not _local(request) or not route:
            return _answer(403, "alerts_disabled")
        freeze = freeze_state(state.home)
        return JSONResponse(
            {
                "mode": "paper",
                "revision_id": route.revision,
                "rule_id": route.rule,
                "starting_cash": route.balance,
                "generation": freeze.generation,
                "server_time": _app_now(state),
                "frozen": freeze.engaged,
            },
            headers=_HEADERS,
        )

    @app.post(_PATH)
    async def receive(request: Request):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        if not _local(request) or not route:
            return _answer(403, "alerts_disabled")
        now = time.monotonic()
        while attempts and attempts[0] <= now - 60:
            attempts.popleft()
        if len(attempts) >= 12:
            return _answer(429, "alert_rate_limit")
        attempts.append(now)
        freeze = freeze_state(state.home)
        signatures = request.headers.getlist("x-krellbot-signature")
        if len(signatures) != 1 or not re.fullmatch("[a-f0-9]{64}", signatures[0]) or freeze.generation is None:
            return _answer(403, "signature_required")
        if request.headers.getlist("content-type") != ["application/json"]:
            return _answer(400, "expected_json")
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > MAX_ALERT_BYTES:
                return _answer(413, "alert_too_large")
            raw.extend(chunk)
        if not hmac.compare_digest(route.signature(freeze.generation, raw), signatures[0]):
            return _answer(403, "invalid_signature")
        try:
            return _answer(
                *await run_in_threadpool(
                    deliver,
                    state.home,
                    route,
                    None if freeze.engaged else freeze.generation,
                    bytes(raw),
                    lambda: _app_now(state),
                )
            )
        except Exception:  # noqa: BLE001 — no local state, paths, payloads or credentials in errors
            return _answer(503, "check_paper_status")
