"""Signed TradingView entry alerts from a paired session on this computer, for paper only.

Each route runs main's session gate first; the alert checks only add to it.
Registered only while Tailscale Serve is off. Every answer these routes give,
the gate's refusals included, is ``no-store``.
"""

import asyncio
import ipaddress
import math
import re
import secrets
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
_new_instance = secrets.token_hex  # tests replace it


class _Busy(Exception):
    """This app already has an alert job in the default thread pool."""


def _answer(status, code, message=None, extra=None):
    body = {"code": code, "mode": "paper"}
    if message is not None:
        body["message"] = message
    return JSONResponse(body, status_code=status, headers={**_HEADERS, **(extra or {})})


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
            and not request.scope["query_string"]
            and not any(
                name == "forwarded" or name.startswith(("x-forwarded-", "tailscale-")) for name in request.headers
            )
        )
    except ValueError:
        return False


def _status(home, allow_fake):
    return mapping(allow_injected_fake_backend=allow_fake), freeze_state(home)


def _receive(home, allow_fake, instance, signature, body, clock):
    route = mapping(allow_injected_fake_backend=allow_fake)
    if route is None:
        return refusal("alerts_disabled")
    return deliver(home, route, instance, signature, body, clock)


def register(app: FastAPI):
    from krellbot.api.app import _app_now, _gate_get, _gate_state_change

    attempts = deque()
    # New at each start, like the operations webhook's: a restart voids earlier
    # signatures, and two homes that share a key never accept each other's.
    instance = _new_instance(16)
    jobs = set()  # this app's alert job in the default thread pool, while its thread runs

    async def one_job(work, *args):
        """Run ``work`` in the default thread pool, or raise ``_Busy`` at once while this app has an alert job there.

        As ``_run_bundle_import`` does, admission is decided on the event loop,
        GET and POST together, so a keychain read that waits (a locked keyring,
        a macOS prompt) or the home lock holds one worker at most. The place
        is given back when the job's thread is done, whether it answered or
        raised. A cancelled request's job is shielded and keeps the place until
        then.
        """
        if jobs:
            raise _Busy
        job = asyncio.ensure_future(asyncio.to_thread(work, *args))
        jobs.add(job)

        def give_back(done):
            jobs.discard(done)
            if not done.cancelled():
                done.exception()  # seen: a cancelled request leaves no "never retrieved" warning

        job.add_done_callback(give_back)
        return await asyncio.shield(job)

    @app.get(PATH)
    async def status(request: Request):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return _no_store(denied)
        if not _local(request):
            return _refused("alerts_disabled")
        try:
            route, freeze = await one_job(_status, state.home, state.keys_allow_fake_backend)
        except _Busy:
            return _refused("alert_busy")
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
                "instance": instance,
            },
            headers={**_HEADERS, "X-Krellbot-Server-Time": str(_app_now(state))},
        )

    @app.post(PATH)
    async def receive(request: Request):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return _no_store(denied)
        if not _local(request):
            return _refused("alerts_disabled")
        # Each POST that passes the session and loopback checks counts, whatever its answer.
        now = _monotonic()
        while attempts and attempts[0] <= now - 60:
            attempts.popleft()
        if len(attempts) >= ATTEMPTS_PER_MINUTE:
            return _answer(*refusal("alert_rate_limit"), {"Retry-After": str(math.ceil(attempts[0] + 60 - now))})
        attempts.append(now)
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
            outcome = await one_job(
                _receive,
                state.home,
                state.keys_allow_fake_backend,
                instance,
                signatures[0],
                bytes(raw),
                lambda: _app_now(state),
            )
        except _Busy:
            return _refused("alert_busy")
        except Exception:  # noqa: BLE001 — no local state, paths, payloads or credentials in errors
            return _refused("check_paper_status")
        return _answer(*outcome)
