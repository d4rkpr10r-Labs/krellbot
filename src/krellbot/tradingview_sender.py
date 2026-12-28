"""Send locally authenticated JSON lines over a paired, fixed-loopback connection."""

from __future__ import annotations

import getpass
import json
import re
import sys
import warnings
from datetime import datetime
from http.client import HTTPConnection, HTTPException

from krellbot.application.tradingview import MAX_ALERT_BYTES, preview_alert
from krellbot.application.tradingview_delivery import mapping

_PATH = "/api/v1/alerts/tradingview"
_LOOPBACK = "127.0.0.1"
_PAIR = re.compile(re.escape(f"http://{_LOOPBACK}") + r":([1-9][0-9]{0,4})/\?reconnect=([a-zA-Z0-9_-]{22})")


def _call(port, path, headers, raw=None, *, response_header=None):
    # Fixed IP and relative paths only. No redirects or environment proxies.
    conn = HTTPConnection(_LOOPBACK, port, timeout=10)
    try:
        conn.request("GET" if raw is None else "POST", path, body=raw, headers=headers)
        response = conn.getresponse()
        data = response.read(4097)
        if response.status != 200 or len(data) > 4096:
            raise ValueError
        return json.loads(data), response.getheader(response_header) if response_header else None
    finally:
        conn.close()


def _pair():
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        match = _PAIR.fullmatch(getpass.getpass("Paste the private reconnect URL from Settings: ").strip())
    if not match or (port := int(match[1])) > 65535:
        raise ValueError
    headers = {"Origin": f"http://{_LOOPBACK}:{port}", "Content-Type": "application/json"}
    response, cookie = _call(
        port,
        "/api/v1/session/reconnect/redeem",
        headers,
        json.dumps({"token": match[2]}).encode(),
        response_header="Set-Cookie",
    )
    session = (cookie or "").split(";", 1)[0]
    csrf = response["csrf_token"]
    if not re.fullmatch(r"krellbot_session=[a-zA-Z0-9_-]{43}", session) or not re.fullmatch("[a-zA-Z0-9_-]{43}", csrf):
        raise ValueError
    return port, {**headers, "Cookie": session, "X-Krellbot-CSRF": csrf}


def _stream(route):
    port, headers = _pair()
    state, clock = _call(port, _PATH, headers, response_header="X-Krellbot-Server-Time")
    if not clock or not re.fullmatch(r"[0-9]{1,15}", clock):
        raise ValueError
    since = int(clock)
    instance = state["instance"]
    generation = state["generation"]
    if (
        state["mode"] != "paper"
        or state["frozen"] is not False
        or not isinstance(instance, str)
        or not re.fullmatch(r"[0-9a-f]{32}", instance)
        or type(generation) is not int
        or generation < 0
        or state["revision_id"] != route.revision
        or state["rule_id"] != route.rule
        or state["starting_cash"] != route.balance
    ):
        raise ValueError
    print("Paired for paper only. Waiting for fresh entry alerts, one JSON object per line.", flush=True)
    # Never refresh this generation or retry after a refusal, freeze or lost response.
    while line := sys.stdin.buffer.readline(MAX_ALERT_BYTES + 3):
        raw = line.removesuffix(b"\n").removesuffix(b"\r")
        if len(raw) > MAX_ALERT_BYTES:
            raise ValueError
        alert = preview_alert(raw)
        if (
            alert["rule_id"] != route.rule
            or alert["signal"] != "entry"
            or datetime.fromisoformat(alert["occurred_at"].replace("Z", "+00:00")).timestamp() < since
        ):
            raise ValueError
        signed = {**headers, "X-Krellbot-Signature": route.signature(instance, generation, raw)}
        result, _ = _call(port, _PATH, signed, raw)
        if result != {"code": "armed", "mode": "paper"}:
            raise ValueError
        print("Paper strategy armed. Check the next tick for a decision.", flush=True)


def run():
    route = mapping()
    if route is None:
        print("Set the TradingView rule, paper revision, balance and signing key first.", file=sys.stderr)
        return 1
    try:
        _stream(route)
    except (
        OSError,
        HTTPException,
        ValueError,
        TypeError,
        KeyError,
        EOFError,
        ArithmeticError,
        getpass.GetPassWarning,
        AttributeError,
        RecursionError,
    ):
        print(
            "Sender stopped. Check the mapping, entry freeze and paper status before pairing again. No retry.",
            file=sys.stderr,
        )
        return 1
    return 0
