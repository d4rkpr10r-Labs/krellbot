"""Telemetry: opt-in fill reporting and checkout-funnel events.

Telemetry is off by default. `enable` prints an example payload and writes
the install only when the operator types `y` on stdin. `disable` flips it
off. Workstation consent uses `set_enabled` (same default-off gate).
`show` prints what is currently stored without sending. `maybe_send` is
the hook the engine calls after a paper fill; `maybe_send_funnel` covers
the paid-checkout funnel (view → checkout start → success/fail →
install/arm). Both return without calling the injected transport when
telemetry is disabled.

A fill payload has exactly eleven keys (see `PAYLOAD_KEYS`) and never
includes a balance, an API key, a license, an IP, or the raw quantity.
The quantity is bucketed: `qty_bucket` is `floor(log2(USD_notional))` so
the precise size of a trade never leaves the machine.

Funnel payloads carry only `FUNNEL_PAYLOAD_KEYS` — never keys, secrets,
session ids, or strategy source.

A funnel post never blocks or breaks checkout (M46.B7): the workstation
sends it after the checkout response, through a transport with a short
timeout (`FUNNEL_TIMEOUT_S`), and `maybe_send_funnel` swallows every
failure and logs it locally (the `krellbot.telemetry` logger: the event
name and the error's type, never the payload). Nothing is retried or queued.
The funnel's transport raises a network failure rather than hiding it, so
it is logged too; the fill transport stays best-effort. A consent file that
exists but cannot be read or parsed is logged and nothing is sent, while a
missing or disabled one is quietly off.
"""

from __future__ import annotations

import http.client
import json
import logging
import math
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Protocol

from krellbot import paths as kb_paths

DEFAULT_URL = "https://krellbot.dev/api/telemetry"
CONFIG_FILE = "telemetry.json"

# Seconds a funnel post may take before it is dropped (M46.B7).
FUNNEL_TIMEOUT_S = 2.0

_LOG = logging.getLogger("krellbot.telemetry")

PAYLOAD_KEYS: tuple[str, ...] = (
    "install_id",
    "pack_id",
    "pack_version",
    "venue",
    "pair",
    "side",
    "bar_ts",
    "modeled_px",
    "fill_px",
    "qty_bucket",
    "fee_bps",
)

# Closed funnel event names (M21.4). Order matches the paid checkout path.
FUNNEL_EVENTS: tuple[str, ...] = (
    "view",
    "checkout_start",
    "checkout_success",
    "checkout_fail",
    "install",
    "arm",
)

FUNNEL_PAYLOAD_KEYS: tuple[str, ...] = (
    "install_id",
    "kind",
    "event",
    "sku",
)

# Fields that must never appear on a funnel wire body.
FUNNEL_FORBIDDEN_KEYS: frozenset[str] = frozenset(
    {
        "key",
        "api_key",
        "secret",
        "password",
        "token",
        "license",
        "session_id",
        "strategy",
        "source",
        "pack_bytes",
        "balance",
        "qty",
    }
)


class Transport(Protocol):
    """HTTP-shaped transport for telemetry POSTs."""

    def post(self, url: str, body: bytes, headers: dict) -> object: ...


def _path(home: Path) -> Path:
    return Path(home) / CONFIG_FILE


def _load(home: Path) -> dict:
    p = _path(home)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _load_consent(home: Path) -> dict:
    """Read consent for a funnel post, telling off apart from unreadable.

    A missing file is consent off (``{}``). A file that exists but cannot be
    read, is not JSON, or is not an object raises, so the funnel sender logs
    it and sends nothing, instead of reading it as quietly off (M46.B7).
    """
    p = _path(home)
    if not p.exists():
        return {}
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise TypeError("telemetry consent is not a JSON object")
    return data


def _save(home: Path, data: dict) -> None:
    kb_paths.atomic_write(_path(home), (json.dumps(data, sort_keys=True) + "\n").encode("utf-8"))


def is_enabled(home: Path) -> bool:
    """True if telemetry is currently enabled on this install."""
    return bool(_load(home).get("enabled"))


def example_payload(install_id: str) -> dict:
    """Return an example fill payload with placeholder values.

    The placeholder values are empty strings or zero so an operator reading
    the example sees the exact eleven keys that ship in a real fill.
    """
    return {
        "install_id": install_id,
        "pack_id": "",
        "pack_version": "",
        "venue": "",
        "pair": "",
        "side": "buy",
        "bar_ts": 0,
        "modeled_px": "0",
        "fill_px": "0",
        "qty_bucket": 0,
        "fee_bps": 0,
    }


def enable(home: Path, *, stdin_fn=None) -> bool:
    """Print an example payload, ask the operator, enable only on `y`.

    `stdin_fn` defaults to the built-in `input` for the CLI; tests inject a
    callable that returns the answer string so the suite never blocks. The
    install_id is a UUID4 generated the first time and persisted so re-runs
    do not double-count.
    """
    if stdin_fn is None:
        stdin_fn = input
    kb_paths.ensure_layout()
    data = _load(home)
    install_id = data.get("install_id") or str(uuid.uuid4())
    print(json.dumps(example_payload(install_id), indent=2, sort_keys=True))
    try:
        answer = stdin_fn().strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    if answer != "y":
        return False
    data["enabled"] = True
    data["install_id"] = install_id
    data.setdefault("url", DEFAULT_URL)
    _save(home, data)
    return True


def disable(home: Path) -> None:
    """Turn telemetry off. Persists the flag so a future enable reuses the install_id."""
    data = _load(home)
    data["enabled"] = False
    _save(home, data)


def set_enabled(home: Path, enabled: bool) -> dict:
    """Persist opt-in from the workstation consent UI (no stdin prompt).

    Default remains off until an explicit ``True`` write. Reuses a prior
    ``install_id`` so enable/disable cycles do not double-count installs.
    """
    kb_paths.ensure_layout()
    data = _load(home)
    install_id = data.get("install_id") or str(uuid.uuid4())
    data["enabled"] = bool(enabled)
    data["install_id"] = install_id
    data.setdefault("url", DEFAULT_URL)
    _save(home, data)
    return status(home)


def status(home: Path) -> dict:
    """Closed-shape consent status for the workstation / API (no secrets)."""
    data = _load(home)
    return {
        "schema_version": "1",
        "enabled": bool(data.get("enabled")),
        "default_off": True,
        "install_id_present": bool(data.get("install_id")),
        "funnel_events": list(FUNNEL_EVENTS),
        "disclosure": (
            "Telemetry is opt-in and off by default. Funnel events cover "
            "catalogue view, checkout start/success/fail, install, and arm. "
            "Payloads never include keys, secrets, session ids, or strategy source."
        ),
    }


def show(home: Path) -> None:
    """Print what is currently stored. Does not send."""
    data = _load(home)
    print(json.dumps(data, indent=2, sort_keys=True))


def qty_bucket(usd_notional) -> int:
    """Floor of log2 of the USD notional.

    A $1 trade lands in bucket 0, a $2 trade in bucket 1, $4 in 2, $100 in 6,
    $1024 in 10. The raw quantity never leaves the machine: only the bucket.
    """
    try:
        n = float(usd_notional)
    except (TypeError, ValueError):
        return 0
    if n <= 0:
        return 0
    return math.floor(math.log2(n))


def resolve_transport(home: Path, transport: Transport | None) -> Transport | None:
    """Use the caller's transport. When omitted, send only if telemetry is on."""
    if transport is not None:
        return transport
    if not is_enabled(home):
        return None
    return UrllibTransport()


def resolve_funnel_transport(home: Path, transport: Transport | None) -> Transport | None:
    """Like `resolve_transport`, with the funnel's short timeout (`FUNNEL_TIMEOUT_S`).

    The transport raises a network failure instead of returning ``None``, so
    the funnel sender can log it. A consent file that cannot be read raises
    here too, and the caller logs it and sends nothing.
    """
    if transport is not None:
        return transport
    if not _load_consent(home).get("enabled"):
        return None
    return UrllibTransport(timeout=FUNNEL_TIMEOUT_S, raise_errors=True)


def _payload(fill: dict, install_id: str) -> dict | None:
    """Keep only the eleven allowed keys. Extra fields are dropped, not sent."""
    out = {"install_id": install_id}
    for key in PAYLOAD_KEYS:
        if key == "install_id":
            continue
        if key not in fill:
            return None
        out[key] = fill[key]
    return out


def maybe_send(home: Path, fill: dict, transport: Transport) -> None:
    """Send fill telemetry if enabled. Returns without touching `transport`
    when telemetry is off.

    `install_id` is injected from the install record if the caller did not
    set one. The URL is the stored URL or `DEFAULT_URL`. The transport is
    called only when telemetry is enabled, so a disabled install never
    makes an HTTP request.
    """
    data = _load(home)
    if not data.get("enabled"):
        return
    install_id = str(fill.get("install_id") or data.get("install_id") or "")
    body_obj = _payload(fill, install_id)
    if body_obj is None or not install_id:
        return
    url = str(data.get("url") or DEFAULT_URL)
    body = json.dumps(body_obj, sort_keys=True).encode("utf-8")
    headers = {"content-type": "application/json", "user-agent": "krellbot/0.1"}
    transport.post(url, body, headers)


def _funnel_payload(event: str, install_id: str, sku: str) -> dict | None:
    """Build a closed funnel body. Unknown events and empty install ids refuse."""
    if event not in FUNNEL_EVENTS or not install_id:
        return None
    safe_sku = sku if isinstance(sku, str) else ""
    # Catalogue SKU / pack id only — never a path, source blob, or secret.
    if any(ch in safe_sku for ch in ("/", "\\", "\n", "\r", "\0")):
        safe_sku = ""
    out = {
        "install_id": install_id,
        "kind": "funnel",
        "event": event,
        "sku": safe_sku,
    }
    if set(out) != set(FUNNEL_PAYLOAD_KEYS):
        return None
    if FUNNEL_FORBIDDEN_KEYS.intersection(out):
        return None
    return out


def maybe_send_funnel(
    home: Path,
    event: str,
    *,
    sku: str = "",
    transport: Transport,
) -> None:
    """Send a checkout-funnel event if enabled. No-op when consent is off.

    The transport is never touched while telemetry is disabled. The body
    carries only ``FUNNEL_PAYLOAD_KEYS`` — never keys, secrets, session
    ids, or strategy source.

    It never raises: a consent file that cannot be read, or a post that
    fails or times out, is logged locally (event name and error type only)
    and dropped.
    """
    try:
        data = _load_consent(home)
        if not data.get("enabled"):
            return
        install_id = str(data.get("install_id") or "")
        body_obj = _funnel_payload(event, install_id, sku)
        if body_obj is None:
            return
        url = str(data.get("url") or DEFAULT_URL)
        body = json.dumps(body_obj, sort_keys=True).encode("utf-8")
        headers = {"content-type": "application/json", "user-agent": "krellbot/0.1"}
        transport.post(url, body, headers)
    except Exception as exc:  # noqa: BLE001 - telemetry must never break checkout
        _LOG.warning("funnel telemetry %r not sent: %s", event, type(exc).__name__)


class UrllibTransport:
    """Default transport used by the CLI. Tests inject their own.

    By default a failed post returns ``None`` (the fill hook is best-effort).
    With ``raise_errors`` it raises instead, so the funnel sender can log the
    failure's type (M46.B7).
    """

    def __init__(self, *, timeout: float = 10.0, raise_errors: bool = False) -> None:
        self._timeout = timeout
        self._raise_errors = raise_errors

    def post(self, url: str, body: bytes, headers: dict) -> object:
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        from krellbot.tls import urlopen

        try:
            with urlopen(req, timeout=self._timeout) as res:
                return res.read()
        except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError):
            # Telemetry is best-effort. A failed or timed-out POST must not
            # crash the tick or hold up checkout. The funnel's sender catches
            # and logs what this re-raises.
            if self._raise_errors:
                raise
            return None
