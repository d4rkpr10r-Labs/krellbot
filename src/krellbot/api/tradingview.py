"""Signed TradingView entry alerts from a paired session on this computer, for paper only.

Each route runs main's session gate first; the alert checks only add to it.
Registered only while Tailscale Serve is off.
"""

import asyncio
import ipaddress
import re
import time
from collections import deque

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from krellbot.application.live_gate import freeze_state
from krellbot.application.tradingview import MAX_ALERT_BYTES
from krellbot.application.tradingview_delivery import deliver, mapping, refusal

PATH = "/api/v1/alerts/tradingview"
ATTEMPTS_PER_MINUTE = 12
_HEADERS = {"Cache-Control": "no-store"}
_SIGNATURE = re.compile("[0-9a-f]{64}")
_monotonic = time.monotonic  # tests replace it: no wall-clock races


def _answer(status, code, message=None):
    body = {"code": code, "mode": "paper"}
    if message is not None:
        body["message"] = message
    return JSONResponse(body, status_code=status, headers=_HEADERS)


def _refused(code):
    return _answer(*refusal(code))


def _no_store(response):
    response.headers["Cache-Control"] = "no-store"
    return response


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

    attempts = deque()

    def _status(home, allow_fake):
        return mapping(allow_injected_fake_backend=allow_fake), freeze_state(home)

    @app.get(PATH)
    async def status(request: Request):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return _no_store(denied)
        if not _local(request):
            return _refused("alerts_disabled")
        try:
            route, freeze = await asyncio.to_thread(_status, state.home, state.keys_allow_fake_backend)
        except Exception:  # noqa: BLE001 — no paths, payloads or keychain text in answers
            return _refused("check_paper_status")
        if route is None:
            return _refused("alerts_disabled")
        return JSONResponse(
            {
                "mode": "paper",
                "revision_id": route.revision,
                "rule_id": route.rule,
                "starting_cash": route.balance,
                "generation": freeze.generation,
                "frozen": freeze.engaged,
            },
            headers=_HEADERS,
        )

    @app.post(PATH)
    async def receive(request: Request):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return _no_store(denied)
        if not _local(request):
            return _refused("alerts_disabled")
        # Every request past the session gate counts, accepted or refused.
        now = _monotonic()
        while attempts and attempts[0] <= now - 60:
            attempts.popleft()
        if len(attempts) >= ATTEMPTS_PER_MINUTE:
            return _refused("alert_rate_limit")
        attempts.append(now)
        try:
            route = await asyncio.to_thread(mapping, allow_injected_fake_backend=state.keys_allow_fake_backend)
        except Exception:  # noqa: BLE001
            return _refused("check_paper_status")
        if route is None:
            return _refused("alerts_disabled")
        signatures = request.headers.getlist("x-krellbot-signature")
        if len(signatures) != 1 or not _SIGNATURE.fullmatch(signatures[0]):
            return _refused("signature_required")
        if request.headers.getlist("content-type") != ["application/json"]:
            return _refused("expected_json")
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > MAX_ALERT_BYTES:
                return _refused("alert_too_large")
            raw.extend(chunk)
        try:
            outcome = await asyncio.to_thread(
                deliver, state.home, route, signatures[0], bytes(raw), lambda: _app_now(state)
            )
        except Exception:  # noqa: BLE001 — no local state, paths, payloads or credentials in errors
            return _refused("check_paper_status")
        return _answer(*outcome)
