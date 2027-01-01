"""Loopback HTTP API factory and routes."""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import hmac
import ipaddress
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import sysconfig
import threading
import time
import urllib.error
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlencode

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.background import BackgroundTask

from krellbot import config as kb_config
from krellbot import release_policy
from krellbot.agent import audit as agent_audit
from krellbot.api.jobs import (
    BATCH_UNAVAILABLE_MESSAGE,
    EQUITY_UNAVAILABLE_MESSAGE,
    EQUITY_UNREADABLE_MESSAGE,
    JOB_ERROR_ANALYTICS_UNAVAILABLE,
    JOB_ERROR_BATCH_UNAVAILABLE,
    JOB_ERROR_COSTS_UNAVAILABLE,
    JOB_ERROR_COVERAGE_UNAVAILABLE,
    JOB_ERROR_EQUITY_UNREADABLE,
    JOB_ERROR_FILLS_UNAVAILABLE,
    JOB_ERROR_LABEL_UNAVAILABLE,
    JOB_ERROR_NOT_A_BATCH,
    JOB_ERROR_NOT_A_PORTFOLIO,
    JOB_ERROR_NOT_A_SWEEP,
    JOB_ERROR_NOT_A_WALK_FORWARD,
    JOB_ERROR_NOT_FOUND,
    JOB_ERROR_PORTFOLIO_UNAVAILABLE,
    JOB_ERROR_RESULT_UNAVAILABLE,
    JOB_ERROR_RUN_UNAVAILABLE,
    JOB_ERROR_SWEEP_UNAVAILABLE,
    JOB_ERROR_UNSUPPORTED_KIND,
    JOB_ERROR_WALK_FORWARD_UNAVAILABLE,
    JOB_KIND_RESEARCH_BACKTEST,
    JOB_KIND_RESEARCH_BATCH,
    JOB_KIND_RESEARCH_PORTFOLIO,
    JOB_KIND_RESEARCH_SWEEP,
    JOB_KIND_RESEARCH_WALK_FORWARD,
    LABEL_UNAVAILABLE_MESSAGE,
    NOT_A_BATCH_MESSAGE,
    NOT_A_PORTFOLIO_MESSAGE,
    NOT_A_SWEEP_MESSAGE,
    NOT_A_WALK_FORWARD_MESSAGE,
    PORTFOLIO_UNAVAILABLE_MESSAGE,
    SUPPORTED_JOB_KINDS,
    SWEEP_UNAVAILABLE_MESSAGE,
    UNSUPPORTED_KIND_MESSAGE,
    WALK_FORWARD_UNAVAILABLE_MESSAGE,
    JobManager,
    QueueFull,
)
from krellbot.api.security import (
    ReconnectOffer,
    generate_csrf_token,
    generate_session_token,
    is_loopback_host,
    is_loopback_origin,
    issue_reconnect_offer,
    reconnect_offer_valid,
    reconnect_redeem_path,
)
from krellbot.api.tailnet import REMOTE_SCOPES, TailnetAccess, read_remote_scope, write_remote_scope
from krellbot.application import alerts as alerts_app
from krellbot.application import live_gate, live_guardrails, research_window
from krellbot.application import operations as operations_view_app
from krellbot.application import packs as app_packs
from krellbot.application import user_policy as user_policy_app
from krellbot.application.live_preflight import build_venue_preflight_transport
from krellbot.application.live_preflight import evaluate as live_preflight_evaluate
from krellbot.application.paper import (
    PaperChartMarketError,
    paper_run_stop_times,
    project_capital_commitments,
    project_forward_paper_ledger,
    project_left_in_place,
    project_owned_position,
    project_paper_assumptions,
    project_paper_pnl_position_chart,
    project_paper_run_fills,
    project_portfolio_history,
    read_paper_state,
    venue_mode_refusal,
)
from krellbot.application.research_batch import batch_request_refusal
from krellbot.application.research_portfolio import portfolio_request_refusal
from krellbot.application.research_sweep import optimizer_refusal, sweep_request_refusal
from krellbot.application.research_walk_forward import walk_forward_request_refusal
from krellbot.application.strategy import (
    MAX_REVISION_BYTES,
    NOT_A_SAVED_REVISION,
    REVISION_CHANGED,
    REVISION_TOO_LARGE_FOR_PAPER,
    REVISION_TOO_LARGE_FOR_PAPER_MESSAGE,
    REVISION_UNREADABLE,
    DraftNotRunnable,
    RevisionChanged,
    RevisionNotFound,
    RevisionUnreadable,
    StrategyDraftService,
    StrategyIdMismatch,
)
from krellbot.research.holdout_locks import (
    CODE_HOLDOUT_LOCKS_UNREADABLE,
    CODE_INVALID_HOLDOUT,
    HOLDOUT_LOCKS_UNREADABLE_MESSAGE,
    HOLDOUT_ORDER_MESSAGE,
    HoldoutLocksUnreadable,
    holdout_locks_for_strategy,
)
from krellbot.research.window_pins import CODE_INVALID_PIN_ID, INVALID_PIN_ID_MESSAGE, is_valid_pin_id
from krellbot.trust import trust_snapshot
from krellbot.venues.paper import PaperWalletUnreadable

SCHEMA_VERSION = "1"
SESSION_COOKIE = "krellbot_session"
CSRF_HEADER = "X-Krellbot-CSRF"

# A strategy id as the pack schema writes it (``pack/schema.json`` ``id``).
_STRATEGY_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")


def _now_seconds() -> int:
    return int(time.time())


PAPER_COMMANDS = (
    "paper.arm",
    "paper.disarm",
    "paper.pause_entries",
    "paper.resume_entries",
    "paper.raise_stop",
    "paper.export",
)


@dataclass
class _AppState:
    home: Path
    port: int
    bootstrap_token: str
    bootstrap_used: bool = False
    sessions: dict[str, str] = field(default_factory=dict)
    # At most one outstanding short-lived reconnect offer (second browser).
    reconnect_offer: ReconnectOffer | None = None
    # Tests inject a fake clock; production uses wall time via `_now_seconds`.
    clock: Callable[[], int] | None = None
    jobs: JobManager = field(default=None)  # type: ignore[assignment]
    draft_service: object = field(default=None)  # StrategyDraftService singleton per home
    paper_service: object = field(default=None)  # PaperService singleton per home
    rehearsal_service: object = field(default=None)
    live_transport: object = field(default=None)  # test spy override for live.preflight
    # Test hook for ``positions.close`` and ``operations.settle_stop_cancel``:
    # ``armed_list -> (venue_obj, reader)``; None builds the scheduler's own
    # venue (``cli.venue_for_tick``).
    close_venue_opener: object = field(default=None)
    prediction_transport: object = None  # injectable public GET transport for prediction markets
    keys_transport: object = field(default=None)  # injectable venue transport for keys routes
    catalogue_transport: object = field(default=None)  # injectable signed-catalogue fetch
    checkout_transport: object = field(default=None)  # injectable payment transport (fake in CI)
    community_transport: object = field(default=None)  # injectable community index/pack bytes
    telemetry_transport: object = field(default=None)  # injectable telemetry POST (spy in CI)
    keys_allow_fake_backend: bool = False  # tests-only FakeKeyring opt-in
    scheduler_supervisor: object = None  # PlatformSupervisor; tests inject FakeSupervisor
    scheduler_write_root: Path | None = None  # defaults to Path.home()
    scheduler_executable: str | None = None  # override the current installation's launcher
    alert_notifier: object = None  # Notifier; tests inject FakeNotifier
    referral_transport: object = None  # referral.Transport; tests inject FakeTransport
    ai_transport: object = None  # ai.http.HttpTransport; tests inject FakeAiTransport
    # Sign-in flows (ai.oauth.SigninRegistry), in engine memory only; built on first use.
    ai_signins: object = None
    ai_signin_listener_factory: object = None  # ai.oauth.ListenerFactory; tests inject a socket-free fake
    # Krell (M38.15), built once per app on first use: her agent tool core, the
    # engine's confirm ledger (same clock), a () -> KrellLoop factory, and a lock
    # so one Krell stream (or a clear) runs at a time on the shared conversation.
    krell_core: object = None  # agent.core.AgentToolCore
    krell_ledger: object = None  # agent.confirm.ConfirmLedger
    krell_loop_factory: object = None  # Callable[[], agent.krell_loop.KrellLoop]
    krell_lock: object = None  # threading.Lock
    # True while one strategy-file review or commit of this app is in the
    # default thread pool (M31.4). Read and set only on the event loop.
    bundle_import_running: bool = False
    # True while one ``live.preflight`` of this app runs on its own thread.
    # Read and set only on the event loop.
    live_preflight_running: bool = False
    # Set when the workstation starts to stop. An open Operations status
    # stream then ends, so the server can finish its requests and shut down.
    closing: threading.Event = field(default_factory=threading.Event)


def _app_now(s: _AppState) -> int:
    """Return the app clock in unix seconds (injectable for reconnect TTL tests)."""

    if s.clock is not None:
        return int(s.clock())
    return _now_seconds()


def _state(app: FastAPI) -> _AppState:
    return app.state.krellbot


def _draft_service(s: _AppState) -> StrategyDraftService:
    """Lazily build the strategy-draft service bound to the app's home."""

    if s.draft_service is None:
        s.draft_service = StrategyDraftService(home=s.home)
    return s.draft_service


def _revision_changed(exc: RevisionChanged) -> JSONResponse:
    """409 for a saved revision whose file no longer holds the bytes its id names (``RevisionChanged``)."""

    return JSONResponse(
        {"schema_version": SCHEMA_VERSION, "code": REVISION_CHANGED, "message": exc.message},
        status_code=409,
    )


def _revision_unreadable(exc: RevisionUnreadable) -> JSONResponse:
    """409 for a saved revision whose file is there but cannot be read (``RevisionUnreadable``)."""

    return JSONResponse(
        {"schema_version": SCHEMA_VERSION, "code": REVISION_UNREADABLE, "message": exc.message},
        status_code=409,
    )


# A paper start whose copy of the checked revision bytes could not be written (``snapshot_pack``).
PACK_COPY_FAILED = "pack_copy_failed"


def _pack_copy_failed_message(revision_id: str) -> str:
    """Why a paper start stopped when its copy of the checked bytes, named by the revision id, could not be saved."""

    return (
        "Krellbot couldn't save the copy of this revision that a paper run starts from, so nothing was started. "
        f"If the agent-packs folder in the Krellbot home holds {revision_id}.json, move it out of that folder. "
        "Check that the folder can be written to, then start again."
    )


def _arm_refused(status: int, code: str, message: str) -> JSONResponse:
    """A ``paper.arm`` refusal before any config byte changes, in that command's refusal shape."""

    return JSONResponse(
        {
            "schema_version": SCHEMA_VERSION,
            "code": code,
            "ok": False,
            "message": message,
            "effect": "refused",
            "revision_before": None,
            "revision_after": None,
        },
        status_code=status,
    )


def _paper_service(s: _AppState):
    """Lazily build the paper service bound to the app's home."""

    if s.paper_service is None:
        from krellbot.application.paper import PaperService

        s.paper_service = PaperService(home=s.home)
    return s.paper_service


def _rehearsal_service(s: _AppState):
    if s.rehearsal_service is None:
        from krellbot.application.rehearsal import RehearsalService

        s.rehearsal_service = RehearsalService(home=s.home)
    return s.rehearsal_service


def _rehearsal_unavailable() -> JSONResponse:
    return JSONResponse(
        {"detail": "The rehearsal wallet cannot be read. Repair the saved wallet before continuing."},
        status_code=503,
        headers={"Cache-Control": "no-store"},
    )


def _rehearsal_wire(body: dict) -> dict:
    """Adapt durable service truth to the existing rehearsalClient contract."""
    # `exited` describes the trading outcome, not a terminal Stop. The
    # existing UI disables Stop for `exited`; expose its true paused control
    # phase so the user can explicitly Stop after the rule closes ownership.
    return {
        **body,
        "position": body["position"]["qty"],
        "status": "paused" if body["status"] == "exited" else body["status"],
        "outcome": "exited" if body["status"] == "exited" else None,
    }


def _live_transport(s: _AppState, *, venue: str = "kraken"):
    """Resolve the live-preflight transport for ``venue``.

    Tests may pre-set ``s.live_transport`` to a spy. Production builds a
    venue-backed adapter over the injectable ``keys_transport`` (or the
    real HTTP transport) — never the legacy zero-USD ``SandboxTransport``.
    """

    if s.live_transport is not None:
        return s.live_transport
    return build_venue_preflight_transport(venue=venue, http_transport=s.keys_transport)


def _freeze_refusal(exc: live_gate.EntryFrozen, message: str) -> JSONResponse:
    # Only the known lock contention case is retryable. Never expose exception text.
    code = "freeze_lock_busy" if exc.args == ("freeze_lock_busy",) else "freeze_generation_unavailable"
    return JSONResponse(
        {
            "schema_version": SCHEMA_VERSION,
            "code": code,
            "ok": False,
            "effect": "refused",
            "message": message,
        }
    )


def _live_arm_gate_refusal(
    result: live_gate.LiveGateResult,
    *,
    home: Path | None = None,
    venue: str = "kraken",
    pair: str | None = None,
    pack_id: str = "-",
) -> JSONResponse:
    """Honest 403 body for a refused web ``live.arm`` gate check.

    When ``home`` is provided, journal the refusal with a closed reason
    code so the Deploy guardrails / journal surfaces can show it.
    """
    if home is not None and result.code:
        live_guardrails.journal_refusal(
            home,
            venue=venue,
            pack_id=pack_id,
            pair=pair,
            code=result.code,
            message=result.message,
            now=_now_seconds(),
        )
    return JSONResponse(
        {
            "schema_version": SCHEMA_VERSION,
            "code": result.code,
            "ok": False,
            "effect": "refused",
            "message": result.message,
            "detail": result.message,
        },
        status_code=403,
    )


# Typed web ``live.arm`` refusals for non-trade-only keys (M20.2).
# Distinct from the opaque ``live_arm_refused`` catch-all used for other
# arm_pack failures (missing stop/cap, etc.).
CODE_LIVE_ARM_KEY_WITHDRAW_CAPABLE = "live_arm_key_withdraw_capable"
CODE_LIVE_ARM_KEY_UNKNOWN_PERMISSION = "live_arm_key_unknown_permission"
CODE_LIVE_ARM_KEY_TRADE_OFF = "live_arm_key_trade_off"
CODE_LIVE_ARM_KEY_INVALID = "live_arm_key_invalid"
CODE_LIVE_ARM_KEY_MALFORMED = "live_arm_key_malformed"
CODE_LIVE_ARM_KEY_UNREACHABLE = "live_arm_key_unreachable"
CODE_LIVE_ARM_KEY_MISSING = "live_arm_key_missing"

_LIVE_ARM_KEY_REFUSALS: dict[str, tuple[str, str]] = {
    "withdraw_capable": (
        CODE_LIVE_ARM_KEY_WITHDRAW_CAPABLE,
        "key has withdraw rights; trade-only keys refused",
    ),
    "unknown_permission": (
        CODE_LIVE_ARM_KEY_UNKNOWN_PERMISSION,
        "key grants unrecognized permission; refused",
    ),
    "trade_off": (
        CODE_LIVE_ARM_KEY_TRADE_OFF,
        "key lacks required trade permission; refused",
    ),
    "invalid": (
        CODE_LIVE_ARM_KEY_INVALID,
        "key cannot be verified; refused",
    ),
    "malformed": (
        CODE_LIVE_ARM_KEY_MALFORMED,
        "venue response shape unknown; refused",
    ),
    "unreachable": (
        CODE_LIVE_ARM_KEY_UNREACHABLE,
        "venue unreachable; cannot verify key",
    ),
}


def _live_arm_key_probe(s: _AppState, venue: str) -> object | None:
    """Probe the stored key for ``venue`` via the injectable transport.

    Returns a ``KeyProbeResult`` when a key pair is readable, or ``None``
    when no usable key is stored. Never echoes credentials.
    """
    from krellbot import secrets as kb_secrets
    from krellbot.cli_keys import _probe

    try:
        api_key, api_secret = kb_secrets.get(venue)
    except (FileNotFoundError, ValueError, PermissionError):
        return None
    return _probe(venue, api_key, api_secret, transport=s.keys_transport)


def _live_arm_key_refusal(
    *,
    venue: str,
    pair: str,
    correlation_id: str,
    probe: object | None,
) -> JSONResponse | None:
    """Return a typed 403 when the live-arm key probe is not trade-only."""
    from krellbot.venues.base import KeyProbeResult

    if probe is None:
        msg = f"no key stored for {venue}"
        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "correlation_id": correlation_id,
                "code": CODE_LIVE_ARM_KEY_MISSING,
                "ok": False,
                "effect": "refused",
                "message": msg,
                "detail": msg,
                "venue": venue,
                "pair": pair,
            },
            status_code=403,
        )
    if not isinstance(probe, KeyProbeResult):
        msg = "key check failed; refused"
        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "correlation_id": correlation_id,
                "code": CODE_LIVE_ARM_KEY_MALFORMED,
                "ok": False,
                "effect": "refused",
                "message": msg,
                "detail": msg,
                "venue": venue,
                "pair": pair,
            },
            status_code=403,
        )
    if probe.is_trade_only:
        return None
    code, message = _LIVE_ARM_KEY_REFUSALS.get(
        probe.outcome,
        (CODE_LIVE_ARM_KEY_MALFORMED, "key refused"),
    )
    return JSONResponse(
        {
            "schema_version": SCHEMA_VERSION,
            "correlation_id": correlation_id,
            "code": code,
            "ok": False,
            "effect": "refused",
            "message": message,
            "detail": message,
            "venue": venue,
            "pair": pair,
        },
        status_code=403,
    )


def _live_arm_key_check(s: _AppState) -> Callable[[str], object]:
    """Build a key_check callable that uses the injectable keys transport.

    Defense-in-depth for ``arm_pack`` after the typed API probe. Returns
    ``KeyPerms`` (or ``None`` when no key is stored).
    """
    from krellbot.venues.base import KeyProbeResult

    def key_check(venue_arg: str) -> object:
        probe = _live_arm_key_probe(s, venue_arg)
        if probe is None:
            return None
        if isinstance(probe, KeyProbeResult):
            return probe.to_key_perms()
        return None

    return key_check


def _client_pack_basename(pack_path: str) -> str | None:
    """Return a safe ``*.json`` basename from a client pack_path, or None.

    Uses ``os.path.basename`` so directory components never reach a path
    expression; the name is joined only onto the trusted data home.
    """
    import os.path

    if type(pack_path) is not str or not pack_path:
        return None
    # CodeQL-recognized sanitizer: basename strips directory components.
    name = os.path.basename(pack_path)
    if not name or name in {".", ".."}:
        return None
    if not name.endswith(".json") or name.startswith("."):
        return None
    if os.path.basename(name) != name:
        return None
    return name


def _pair_from_pack_data(pack_data: object, venue: str) -> str | None:
    """Return the market pair for ``venue`` from an in-memory pack object."""
    if type(pack_data) is not dict:
        return None
    markets = pack_data.get("markets") or []
    if type(markets) is not list:
        return None
    for market in markets:
        if type(market) is dict and market.get("venue") == venue:
            pair = market.get("pair")
            if type(pair) is str and pair:
                return pair
    return None


def _scheduler_supervisor(s: _AppState):
    """Return the platform supervisor, creating the production default.

    Tests pre-set ``s.scheduler_supervisor`` to a ``FakeSupervisor`` so
    no ``systemctl`` / ``launchctl`` / ``schtasks`` process is spawned.
    """

    if s.scheduler_supervisor is None:
        from krellbot.service import supervise as kb_supervise

        s.scheduler_supervisor = kb_supervise.platform_supervisor()
    return s.scheduler_supervisor


def _scheduler_write_root(s: _AppState) -> Path:
    """Where unit files are written; defaults to the process user home."""

    if s.scheduler_write_root is None:
        return Path.home()
    return Path(s.scheduler_write_root)


def _emit_funnel(s: _AppState, event: str, *, sku: str = "") -> None:
    """Best-effort opt-in funnel telemetry. No-op when consent is off.

    It never raises into its caller (the catalogue view, a pack install, an
    arm, or checkout's background task). Anything that goes wrong, such as a
    consent file that cannot be read, is logged locally (event name and error
    type) and nothing is sent (M46.B7).
    """
    import logging

    from krellbot import telemetry as kb_telemetry

    try:
        transport = s.telemetry_transport
        if transport is None:
            transport = kb_telemetry.resolve_funnel_transport(s.home, None)
        if transport is None:
            return
        kb_telemetry.maybe_send_funnel(s.home, event, sku=sku, transport=transport)
    except Exception as exc:  # noqa: BLE001 - telemetry must never break its caller
        logging.getLogger("krellbot.telemetry").warning("funnel telemetry %r not sent: %s", event, type(exc).__name__)


def _funnel_after_response(s: _AppState, events: list[tuple[str, str]]) -> BackgroundTask:
    """Send ``(event, sku)`` funnel events, in order, after the response (M46.B7).

    The person's response never waits for telemetry. Each event is sent on
    its own: `_emit_funnel` never raises, so one failure never drops the next,
    and nothing reaches the request. A failure is logged locally (event name
    and error type).
    """

    def send() -> None:
        for event, sku in events:
            _emit_funnel(s, event, sku=sku)

    return BackgroundTask(send)


def _scheduler_executable(s: _AppState) -> str | None:
    """Use this installation for both scheduled commands, independent of PATH.

    Units append ``tick`` or ``service heartbeat`` to a single executable.
    A source install needs its console script because Python would interpret
    the first argument as a file name.
    """

    if s.scheduler_executable:
        return s.scheduler_executable
    if getattr(sys, "frozen", False):
        return sys.executable
    script = _interpreter_krellbot_script()
    if script and os.access(script, os.X_OK):
        return os.path.abspath(script)
    return None


def _mcp_launch() -> tuple[str, list[str]]:
    """How an MCP client starts ``krellbot mcp`` on this computer.

    A frozen build runs its own executable. A source install runs the
    ``krellbot`` script installed beside this interpreter, so the client runs
    the same install as the engine; else the ``krellbot`` script on PATH;
    else this interpreter with the CLI module.
    """

    if getattr(sys, "frozen", False):
        return sys.executable, ["mcp"]
    script = _interpreter_krellbot_script() or shutil.which("krellbot")
    if script:
        return os.path.abspath(script), ["mcp"]
    return sys.executable, ["-m", "krellbot.cli", "mcp"]


def _interpreter_krellbot_script() -> str | None:
    """The ``krellbot`` script in the running interpreter's scripts folder, if installed there."""

    scripts = sysconfig.get_path("scripts")
    if not scripts:
        return None
    script = os.path.join(scripts, "krellbot.exe" if sys.platform == "win32" else "krellbot")
    return script if os.path.isfile(script) else None


def _windows_quoted(value: str) -> str:
    """``value`` always in double quotes, escaped the way Windows programs split their arguments.

    ``subprocess.list2cmdline`` quotes only on whitespace, which leaves ``&``
    and the like bare for cmd to act on. A backslash run before a quote, or at
    the end, is doubled so it stays literal.
    """

    out: list[str] = []
    backslashes = 0
    for char in value:
        if char == "\\":
            backslashes += 1
            continue
        if char == '"':
            out.append("\\" * (backslashes * 2 + 1) + '"')
        else:
            out.append("\\" * backslashes + char)
        backslashes = 0
    out.append("\\" * (backslashes * 2))
    return '"' + "".join(out) + '"'


def _claude_code_line(command: str, args: list[str], home: str, *, windows: bool) -> str:
    """The ``claude mcp add`` line, quoted for this computer's shell so it survives a paste.

    On Windows the command and the ``--env`` value are always double-quoted;
    elsewhere ``shlex`` quotes only what needs it.
    """

    env = f"KRELLBOT_HOME={home}"
    if not windows:
        return shlex.join(["claude", "mcp", "add", "krellbot", "--env", env, "--", command, *args])
    return " ".join(
        [
            "claude mcp add krellbot --env",
            _windows_quoted(env),
            "--",
            _windows_quoted(command),
            *([subprocess.list2cmdline(args)] if args else []),
        ]
    )


def _stored_deployment_mode(home: Path) -> str | None:
    """Return the mode of the first armed pack, or None when no record exists.

    Used by ``live.preflight`` to honor the symmetric stored-live
    refusal (``stored_mode_not_sandbox``). The full-mode-only check is
    a deliberate read of the existing config bytes; the helper never
    mutates the config.
    """

    config = kb_config.load_config(home)
    if not config.armed:
        return None
    return config.armed[0].mode


def _resolve_dist_dir(dist_dir: Path | None) -> Path:
    """Resolve the frontend ``dist`` directory.

    Resolution order:

    1. An explicit ``dist_dir`` wins; callers (tests, operators) get
       exactly what they passed.
    2. A frozen process always resolves ``<sys._MEIPASS>/frontend/dist``.
       A missing ``index.html`` stays missing so the static route returns
       ``shell_not_built``. It does not fall back to a checkout, which
       would hide a bundle that omitted the shell.
    3. A non-frozen run returns the checkout ``<repo>/frontend/dist``.
       A missing build is handled by the existing static route. The
       resolver never synthesises HTML.
    """

    if dist_dir is not None:
        return Path(dist_dir)
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None) or ""
        return Path(meipass) / "frontend" / "dist"
    repo_root = Path(__file__).resolve().parent.parent.parent.parent
    return repo_root / "frontend" / "dist"


def _gate_state_change(request: Request, s: _AppState) -> Response | None:
    """Apply the session-cookie + CSRF + loopback-origin gate for state changes."""

    origin = request.headers.get("origin", "")
    if not is_loopback_origin(origin, port=s.port):
        return JSONResponse({"detail": "origin not loopback"}, status_code=403)

    session_id = request.cookies.get(SESSION_COOKIE)
    if not session_id:
        return JSONResponse({"detail": "session required"}, status_code=403)
    expected_csrf = s.sessions.get(session_id)
    presented_csrf = request.headers.get(CSRF_HEADER, "")
    if not expected_csrf or not hmac.compare_digest(expected_csrf, presented_csrf):
        return JSONResponse({"detail": "csrf required"}, status_code=403)

    return None


def _gate_get(request: Request, s: _AppState) -> Response | None:
    """Apply the session-cookie + loopback-origin gate for read endpoints.

    The cookie must be a key in ``s.sessions``: presence alone is not
    sufficient. A missing or invented cookie, or one that has been
    revoked (popped from the map) is 403 with body
    ``{"detail": "session required"}``. Browsers do not send ``Origin``
    on same-origin GET, so a missing ``Origin`` with a loopback ``Host``
    is allowed; a present non-loopback ``Origin`` is still 403.

    POST routes use ``_gate_state_change`` instead, which keeps the
    loopback-Origin + cookie-present + CSRF triad unchanged.
    """

    origin = request.headers.get("origin", "")
    if origin and not is_loopback_origin(origin, port=s.port):
        # A missing Origin is accepted (same-origin GETs ship without
        # one). A present non-loopback Origin is the only Origin case
        # we refuse; a present loopback Origin still passes through.
        return JSONResponse({"detail": "origin not loopback"}, status_code=403)
    session_id = request.cookies.get(SESSION_COOKIE)
    if not session_id or session_id not in s.sessions:
        return JSONResponse({"detail": "session required"}, status_code=403)
    return None


def _measured_bind(request: Request) -> str | None:
    """Return the local address this request actually arrived on.

    Read from the ASGI ``server`` tuple, which uvicorn fills from the
    accepted socket's own address, so it is measured rather than the
    literal ``trust.bind``. Behind Tailscale Serve it is still the
    loopback listener. Anything that is not an IP literal (a test
    client's placeholder, a Unix socket path, no tuple) is ``None``.
    """

    server = request.scope.get("server")
    if not server:
        return None
    try:
        return str(ipaddress.ip_address(str(server[0])))
    except (ValueError, IndexError, TypeError):
        return None


def _remote_access_view(tailnet_access: TailnetAccess | None) -> dict[str, object]:
    """Describe opt-in Tailscale Serve access; never the owner login."""

    if tailnet_access is None:
        return {"mode": "off", "origin": None}
    return {"mode": "tailscale_serve", "origin": tailnet_access.origin}


def _paper_details_decimal(value: object) -> str | None:
    """Render a finite Decimal without exponent, padding, or precision loss."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    if not number.is_finite():
        return None
    if number.is_zero():
        return "0"
    text = format(number, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _select_armed_for_request(
    config: kb_config.Config,
    request: Request,
) -> tuple[kb_config.ArmedPack | None, int]:
    """Pick the armed record a paper GET should project, with multi-deploy clarity.

    Without ``venue``+``pair`` query params, returns the first armed record
    (legacy single-projection behaviour) together with ``armed_count`` so
    the workstation can say when several deployments are armed. With both
    params, returns that exact record or ``None`` when it is not armed.
    A partial selector (only one of venue/pair) never guesses — returns
    ``None`` with the real count.
    """

    count = len(config.armed)
    if count == 0:
        return None, 0
    venue = (request.query_params.get("venue") or "").strip()
    pair = (request.query_params.get("pair") or "").strip()
    if venue and pair:
        return kb_config.find_armed(config, venue, pair), count
    if venue or pair:
        return None, count
    return config.armed[0], count


# The optional per-arm daily loss limit, a percent of the arm's starting cash
# (run/daily_loss.py). ``pct`` is a plain decimal string in (0, 100], or null
# to turn the limit off. It only ever holds new entries, so paper and live arms
# may both carry one.
DAILY_LOSS_LIMIT_COMMAND = "risk.set_daily_loss_limit"
_LOSS_LIMIT_MESSAGES = {
    "bad_input": "Send venue, pair and pct: a percent as text, or null to turn the limit off.",
    "invalid_loss_limit": "Enter the daily loss limit as a plain percent above 0 and at most 100, e.g. 5 or 2.5.",
    "not_armed": "No strategy is armed on this venue and pair.",
    "starting_cash_unknown": "This run has no starting cash to take a percent of.",
    "config_busy": "Another command is updating this run. Try again in a moment.",
}


def _set_daily_loss_limit(s: _AppState, inner: dict) -> Response:
    """Handle ``risk.set_daily_loss_limit``; refusals are 200 bodies with ``ok: false``."""

    from krellbot.run import daily_loss as kb_daily_loss

    venue, pair, raw = inner.get("venue"), inner.get("pair"), inner.get("pct")
    pct: Decimal | None = None
    if not isinstance(venue, str) or not venue or not isinstance(pair, str) or not pair or "pct" not in inner:
        code = "bad_input"
    else:
        # The paper service checks the percent, makes the change and leaves its receipt.
        outcome = _paper_service(s).set_daily_loss_limit(venue=venue, pair=pair, pct=raw)
        code = {"busy": "config_busy"}.get(outcome, outcome)
        if code in ("changed", "unchanged") and raw is not None:
            pct = Decimal(raw)
    if code in ("changed", "unchanged"):
        shown = None if pct is None else kb_daily_loss.plain(pct)
        message = (
            f"daily loss limit off: {venue} {pair}"
            if shown is None
            else f"daily loss limit set: {venue} {pair} -> {shown}% of starting cash"
        )
        body = {
            "code": "daily_loss_limit_off" if pct is None else "daily_loss_limit_set",
            "ok": True,
            "effect": code,
            "message": message,
            "daily_loss_limit_pct": shown,
        }
    else:
        body = {
            "code": code,
            "ok": False,
            "effect": "refused",
            "message": _LOSS_LIMIT_MESSAGES.get(code, code),
            "daily_loss_limit_pct": None,
        }
    return JSONResponse(
        {
            "schema_version": SCHEMA_VERSION,
            **body,
            "venue": venue if isinstance(venue, str) else None,
            "pair": pair if isinstance(pair, str) else None,
        },
        status_code=200,
        headers={"Cache-Control": "no-store"},
    )


def _with_armed_count(body: dict, armed_count: int) -> dict:
    """Attach ``armed_count`` only when more than one pack is armed.

    Single-armed and unarmed closed shapes stay byte-compatible with
    existing clients; multi-deploy clarity appears only when it matters.
    """

    if armed_count > 1:
        body["armed_count"] = armed_count
    return body


# ---- paper history projection (read-only) ---------------------------------

PAPER_HISTORY_MAX_RUNS = 20
PAPER_HISTORY_MAX_FILLS = 50
# A pair id the paper fills read accepts: 3 to 24 upper-case letters, digits or
# hyphens, starting with a letter or digit (ETH-USD, BTCUSDT, XXBTZUSD).
_PAPER_FILLS_PAIR = re.compile(r"[A-Z0-9][A-Z0-9-]{2,23}")

# ---- M30.5: ``GET /api/v1/paper/size-preview`` request checks ----------------
# A strategy revision id is the sha256 of its canonical pack (application/strategy.py).
_SIZE_PREVIEW_REVISION = re.compile(r"[0-9a-f]{64}")
# A paper balance as the arm form sends it: a plain decimal, no sign or exponent.
_SIZE_PREVIEW_BALANCE = re.compile(r"(?:0|[1-9][0-9]{0,17})(?:\.[0-9]{1,18})?")
_SIZE_PREVIEW_BAD_SHAPE = "invalid_request"
_SIZE_PREVIEW_SHAPE_DETAIL = (
    "send venue and pair for an armed run, or venue, revision_id and paper_balance for a strategy not armed yet"
)


# Paper health's journal reader lives in ``alerts``, so the Operations status
# reads the same records.
_read_journal_records = alerts_app.read_journal_records


# Closed feed failure codes the tick journals (cli.FEED_FAILURE_CODES).
_FEED_FAILURE_CODES = frozenset(
    {"timeout", "dns_or_network", "tls", "region_or_permission", "rate_limited", "venue_error"}
)


def _feed_failure_code(detail: dict) -> str | None:
    """Return the stored feed failure code if it is in the closed set."""
    value = detail.get("failure_code")
    return value if isinstance(value, str) and value in _FEED_FAILURE_CODES else None


# Paper health's refusal reading and deliberate holds live beside its state
# rule in ``alerts``, so the Operations status reads a run the same way.
_tick_refusal_code = alerts_app.tick_refusal_code
_DELIBERATE_HOLD_CODES = alerts_app.DELIBERATE_HOLD_CODES


# ---- diagnostic Operations section (M28.15) --------------------------------

_DIAGNOSTIC_STORE_CODES = frozenset({"store_error", "store_busy", "store_corrupt", "store_full"})

# The closed alert vocabulary of the diagnostic Operations section. Each kind
# maps to the codes it may export; any other code exports as "other". ``None``
# marks a kind whose code is an identifier or free text (a client order id, a
# scheduler error message), so its code is never exported. ``live_refused`` is
# left out on purpose: live events stay out until a privacy review (D20).
_DIAGNOSTIC_ALERT_CODES: dict[str, frozenset[str] | None] = {
    "kill_switch": frozenset({"kill_switch_engaged"}),
    "restore_fence": frozenset({"restore_fence_engaged"}),
    "store_fault": _DIAGNOSTIC_STORE_CODES,
    "store_refused": _DIAGNOSTIC_STORE_CODES,
    "intent_refused": _DIAGNOSTIC_STORE_CODES | {"ownership_ambiguous"},
    "metadata_refusal": frozenset(
        {"metadata_unavailable", "metadata_stale", "metadata_symbol_mismatch", "metadata_invalid", "minimum_not_met"}
    ),
    "scheduler_stale": frozenset({"tick_stale"}),
    "feed_stale": frozenset({"candle_stale"}),
    "needs_reconcile": None,
    "unresolved_order_aging": None,
    "tick_failure": None,
}
_DIAGNOSTIC_ALERT_ID = re.compile(r"[0-9a-f]{16}")
_DIAGNOSTIC_PAIR = re.compile(r"[A-Z0-9-]{3,24}")
_DIAGNOSTIC_PACK_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
_DIAGNOSTIC_PACK_VERSION = re.compile(r"[0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9}")
_DIAGNOSTIC_ROW_LIMIT = 100
_UNAVAILABLE = "unavailable"


def _diagnostic_paper_scope(
    armed: list[kb_config.ArmedPack], records: list[dict]
) -> tuple[set[str], set[tuple[str, str]]]:
    """Return the venues with a paper arm and the feeds with paper-only evidence.

    A feed (venue, pair) is paper-only when a paper arm or a paper tick names
    it and no other arm or tick does. Ticks without a mode prove nothing.
    """

    paper_feeds = {(record.venue, record.pair) for record in armed if record.mode == "paper"}
    other_feeds = {(record.venue, record.pair) for record in armed if record.mode != "paper"}
    for record in records:
        venue = record.get("venue")
        detail = record.get("detail")
        if record.get("kind") != "tick" or not isinstance(venue, str) or not isinstance(detail, dict):
            continue
        pair = detail.get("pair")
        mode = detail.get("mode")
        if not isinstance(pair, str) or mode is None:
            continue
        (paper_feeds if mode == "paper" else other_feeds).add((venue, pair))
    paper_venues = {record.venue for record in armed if record.mode == "paper"}
    return paper_venues, paper_feeds - other_feeds


def _diagnostic_alerts(home: Path, *, now: int, armed: list[kb_config.ArmedPack] | None) -> list[dict] | str:
    """Project current alerts onto the closed diagnostic alert row.

    An alert tied to a feed or venue is kept only when that feed has
    paper-only evidence or the venue has a paper arm; without a readable
    config no such alert is kept.
    """

    from krellbot import secrets as kb_secrets

    try:
        collected = alerts_app.collect(home, now=now, read_license_cache=False)
    except Exception:  # noqa: BLE001 — diagnostics must survive an unreadable source.
        return _UNAVAILABLE
    paper_venues, paper_feeds = _diagnostic_paper_scope(armed or [], _read_journal_records(home))
    rows: list[dict] = []
    for alert in collected:
        if alert.kind not in _DIAGNOSTIC_ALERT_CODES:
            continue
        if alert.pair is not None or alert.venue is not None:
            if armed is None or alert.venue not in kb_secrets.VENUES:
                continue
            if alert.pair is not None and (alert.venue, alert.pair) not in paper_feeds:
                continue
            if alert.pair is None and alert.venue not in paper_venues:
                continue
        if not isinstance(alert.id, str) or _DIAGNOSTIC_ALERT_ID.fullmatch(alert.id) is None:
            continue
        if alert.severity not in {"critical", "warning"}:
            continue
        numbers = (alert.count, alert.first_ts, alert.last_ts)
        if any(type(value) is not int or value < 0 for value in numbers):
            continue
        allowed = _DIAGNOSTIC_ALERT_CODES[alert.kind]
        if allowed is None or not alert.code:
            code = None
        else:
            code = alert.code if alert.code in allowed else "other"
        rows.append(
            {
                "id": alert.id,
                "kind": alert.kind,
                "severity": alert.severity,
                "code": code,
                "count": alert.count,
                "first_ts": alert.first_ts,
                "last_ts": alert.last_ts,
            }
        )
    return rows[:_DIAGNOSTIC_ROW_LIMIT]


def _diagnostic_unresolved_orders(home: Path, *, now: int) -> dict | str:
    """Return how many orders await reconcile and their ages, oldest first."""

    try:
        rows = operations_view_app.list_unresolved_orders(home, now=now)
    except Exception:  # noqa: BLE001 — a store failure reads "unavailable", never its text.
        return _UNAVAILABLE
    ages = []
    for row in rows:
        age = row.get("age_seconds")
        ages.append(age if type(age) is int and age >= 0 else None)
    return {"count": len(rows), "ages_seconds": ages[:_DIAGNOSTIC_ROW_LIMIT]}


def _diagnostic_paper_runs(armed: list[kb_config.ArmedPack] | None) -> list[dict] | str:
    """Return pack id, version and mode of every paper arm, per venue and pair."""

    from krellbot import secrets as kb_secrets

    if armed is None:
        return _UNAVAILABLE
    rows = []
    for record in armed:
        if record.mode != "paper" or record.venue not in kb_secrets.VENUES:
            continue
        if _DIAGNOSTIC_PAIR.fullmatch(record.pair) is None:
            continue
        rows.append(
            {
                "venue": record.venue,
                "pair": record.pair,
                "pack_id": record.pack_id if _DIAGNOSTIC_PACK_ID.fullmatch(record.pack_id) else None,
                "pack_version": record.pack_version
                if _DIAGNOSTIC_PACK_VERSION.fullmatch(record.pack_version)
                else None,
                "mode": "paper",
            }
        )
    rows.sort(key=lambda row: (row["venue"], row["pair"]))
    return rows[:_DIAGNOSTIC_ROW_LIMIT]


def _diagnostic_operations_section(home: Path, *, now: int) -> dict:
    """Build the allowlisted Operations section of a diagnostic report.

    Only named fields with closed value sets are copied: no keys, balances,
    quantities, paths, client order ids, free text or live events. Each part
    that cannot be read is the string ``"unavailable"``.
    """

    try:
        armed: list[kb_config.ArmedPack] | None = kb_config.load_config(home).armed
    except Exception:  # noqa: BLE001 — an unreadable config reads "unavailable".
        armed = None
    return {
        "schema_version": SCHEMA_VERSION,
        "alerts": _diagnostic_alerts(home, now=now, armed=armed),
        "unresolved_orders": _diagnostic_unresolved_orders(home, now=now),
        "paper_runs": _diagnostic_paper_runs(armed),
    }


def _paper_state_fills(home: Path, venue: str) -> list[dict]:
    """Return the paper state's ``recent_fills`` for ``venue``, with pair.

    The returned items are internal: they keep ``pair`` so the caller can
    bucket them per run. Exposure rule for the wire: only ``coid``,
    ``side`` and ``ts_ms`` survive the projection — fill ``qty``/``price``
    belong to the money plane the brief keeps off the wire, and the state
    file's balances (owned cash) are never read here at all.
    """

    raw = read_paper_state(home, venue)
    fills_raw = raw.get("recent_fills")
    if not isinstance(fills_raw, list):
        return []
    fills: list[dict] = []
    for item in fills_raw:
        if not isinstance(item, dict):
            continue
        pair = item.get("pair")
        if not isinstance(pair, str) or not pair:
            continue
        try:
            ts_ms = int(item.get("ts_ms", 0) or 0)
        except (ValueError, TypeError, OverflowError):
            # History keeps the fill identity with the same unknown time as Run.
            ts_ms = 0
        fills.append(
            {
                "coid": str(item.get("coid", "")),
                "side": str(item.get("side", "")),
                "pair": pair,
                "ts_ms": ts_ms,
            }
        )
    return fills


def _paper_position_run_id(home: Path, venue: str, pair: str) -> str | None:
    """Return the most recent journal run id for ``(venue, pair)``, or ``None``.

    A run id is the ``"<venue>:<pack>:<pair>"`` triple of the latest tick
    record the journal holds for the pair — the same run identity
    ``_paper_history_view`` keys its runs by. ``None`` means the journal
    has no tick record for the pair: the engine has never evaluated it,
    so the persisted paper state cannot yet carry engine-produced money.
    """

    best: tuple[int, str] | None = None
    for record in _read_journal_records(home):
        if record.get("kind") != "tick":
            continue
        if record.get("venue") != venue:
            continue
        detail = record.get("detail")
        if not isinstance(detail, dict) or detail.get("pair") != pair:
            continue
        pack_id = record.get("pack")
        if not isinstance(pack_id, str) or not pack_id:
            continue
        ts = record.get("ts")
        ts_value = int(ts) if isinstance(ts, (int, float)) else 0
        if best is None or ts_value >= best[0]:
            best = (ts_value, f"{venue}:{pack_id}:{pair}")
    return best[1] if best is not None else None


def _paper_history_view(home: Path) -> dict:
    """Build the closed-shape read-only paper history body.

    A "run" is the journal's evidence for one ``(venue, pack, pair)``
    triple — the identity the tick journal actually records. Runs sort
    most-recent-first and cap at ``PAPER_HISTORY_MAX_RUNS``. ``status``
    is ``"active"`` when the config still arms that triple, else
    ``"closed"``. ``ended_ts_ms`` is when a closed run was stopped, from
    its stop's journal receipt; ``None`` while it runs, and when no stop
    was recorded after its last check (a run stopped before receipts
    existed), so no end time is made up. No cash, quantity, stop, cap,
    pack path, or pack digest is read into or returned by this view.
    """

    home = Path(home)
    runs: dict[tuple[str, str, str], dict] = {}
    records = _read_journal_records(home)
    stopped_at = paper_run_stop_times(records)
    for record in records:
        if record.get("kind") != "tick":
            continue
        venue = record.get("venue")
        pack_id = record.get("pack")
        if not isinstance(venue, str) or not isinstance(pack_id, str):
            continue
        detail = record.get("detail")
        pair = detail.get("pair") if isinstance(detail, dict) else None
        if not isinstance(pair, str) or not pair:
            continue
        ts = record.get("ts")
        ts_ms = int(ts) * 1000 if isinstance(ts, (int, float)) else 0
        key = (venue, pack_id, pair)
        run = runs.setdefault(
            key,
            {
                "venue": venue,
                "pair": pair,
                "pack_id": pack_id,
                "pack_version": None,
                "first_ts_ms": ts_ms,
                "last_ts_ms": ts_ms,
                "ticks_total": 0,
                "last_refusal_code": None,
                "mode": "paper",
                "status": "closed",
                "summary": "",
                "recent_fills": [],
                "_refusals": [],
            },
        )
        run["first_ts_ms"] = min(run["first_ts_ms"], ts_ms)
        run["last_ts_ms"] = max(run["last_ts_ms"], ts_ms)
        run["ticks_total"] += 1
        refusal = _tick_refusal_code(record)
        if refusal is not None:
            run["_refusals"].append((ts_ms, refusal))

    try:
        config = kb_config.load_config(home)
    except (OSError, ValueError):
        config = None
    if config is not None:
        for armed in config.armed:
            key = (armed.venue, armed.pack_id, armed.pair)
            run = runs.get(key)
            if run is not None:
                run["status"] = "active"
                run["mode"] = armed.mode
                run["pack_version"] = armed.pack_version

    venue_fills: dict[str, list[dict]] = {}
    body_runs: list[dict] = []
    for run in runs.values():
        # Paper fills carry no pack id; the state file is per venue, so
        # bucket the venue's fills by pair and hand this run its bucket.
        if run["venue"] not in venue_fills:
            venue_fills[run["venue"]] = _paper_state_fills(home, run["venue"])
        run_fills = [fill for fill in venue_fills[run["venue"]] if fill["pair"] == run["pair"]]
        refusal_code = None
        if run["_refusals"]:
            refusal_code = max(run["_refusals"], key=lambda item: item[0])[1]
        parts = [
            f"{run['ticks_total']} tick{'s' if run['ticks_total'] != 1 else ''}",
            f"{len(run_fills)} fill{'s' if len(run_fills) != 1 else ''}",
        ]
        if refusal_code is not None:
            parts.append(f"last refusal {refusal_code}")
        else:
            parts.append("no refusal")
        parts.append(run["status"])
        ended_ts_ms = None
        stop_ts = stopped_at.get((run["venue"], run["pack_id"], run["pair"]))
        if run["status"] == "closed" and stop_ts is not None and stop_ts * 1000 >= run["last_ts_ms"]:
            ended_ts_ms = stop_ts * 1000
        exposed_run: dict = {
            "venue": run["venue"],
            "pair": run["pair"],
            "pack_id": run["pack_id"],
            "first_ts_ms": run["first_ts_ms"],
            "last_ts_ms": run["last_ts_ms"],
            "ended_ts_ms": ended_ts_ms,
            "ticks_total": run["ticks_total"],
            "last_refusal_code": refusal_code,
            "mode": run["mode"],
            "status": run["status"],
            "summary": ", ".join(parts),
            "recent_fills": [
                {
                    "coid": fill["coid"],
                    "side": fill["side"],
                    "ts_ms": fill["ts_ms"],
                }
                for fill in run_fills[-PAPER_HISTORY_MAX_FILLS:]
            ],
        }
        if run["pack_version"]:
            exposed_run["pack_version"] = run["pack_version"]
        body_runs.append(exposed_run)

    body_runs.sort(key=lambda run: run["last_ts_ms"], reverse=True)
    return {
        "schema_version": SCHEMA_VERSION,
        "runs": body_runs[:PAPER_HISTORY_MAX_RUNS],
    }


def _fleet_tick_index(home: Path) -> dict[tuple[str, str, str], dict]:
    """Index the journal's latest tick evidence per ``(venue, pack, pair)``.

    Used by the armed-fleet management view so each armed row can carry
    last-tick time/result without inventing cash, quantity, stop, or cap.
    Malformed journal lines are skipped the same way as paper history.
    """

    ticks: dict[tuple[str, str, str], dict] = {}
    for record in _read_journal_records(home):
        if record.get("kind") != "tick":
            continue
        venue = record.get("venue")
        pack_id = record.get("pack")
        if not isinstance(venue, str) or not isinstance(pack_id, str):
            continue
        detail = record.get("detail")
        pair = detail.get("pair") if isinstance(detail, dict) else None
        if not isinstance(pair, str) or not pair:
            continue
        ts = record.get("ts")
        # Keep the historical count but never let a broken clock outrank
        # a real tick. The arm window uses Unix seconds, not milliseconds.
        valid_ts = isinstance(ts, (int, float)) and not isinstance(ts, bool) and 0 < ts < 1_000_000_000_000
        ts_ms = int(ts) * 1000 if valid_ts else 0
        key = (venue, pack_id, pair)
        entry = ticks.setdefault(
            key,
            {
                "last_tick_ts_ms": ts_ms,
                "ticks_total": 0,
                "_refusals": [],
            },
        )
        if ts_ms >= entry["last_tick_ts_ms"]:
            # In the same second, the later journal line wins. This is
            # evidence of a hold, not an attempted order or a current verdict.
            entry["last_tick_ts_ms"] = ts_ms
            held = detail.get("mode") == "live" and detail.get("entries_blocked") is True
            entry["license_hold"] = record if held else None
        entry["ticks_total"] += 1
        refusal = _tick_refusal_code(record)
        if refusal is not None:
            entry["_refusals"].append((ts_ms, refusal))
    return ticks


def _fleet_last_tick_result(*, ticks_total: int, last_refusal_code: str | None, license_held: bool) -> str:
    """Closed last-tick result sentence for one armed fleet row."""

    parts = [
        f"{ticks_total} tick{'s' if ticks_total != 1 else ''}",
    ]
    if last_refusal_code is not None:
        parts.append(f"last refusal {last_refusal_code}")
    if license_held:
        parts.append("the last licence check held new live buys")
    elif last_refusal_code is None:
        parts.append("no refusal")
    return ", ".join(parts)


def _fleet_detail_href(*, venue: str, pair: str) -> str:
    """Relative deep link into the Workstation status detail for one market."""

    return "/?" + urlencode({"view": "workstation", "venue": venue, "pair": pair})


def _fleet_revision_id(home: Path, record: kb_config.ArmedPack) -> str | None:
    """The saved library revision an armed record runs, by exact content.

    ``StrategyDraftService.running_revision_id`` decides: the record's
    hash must name a stored revision whose bytes still hash to it, and the
    armed file must still hold those bytes. Any other pack (a different
    file armed by path, or an armed file that is missing, unreadable or
    changed since, or either file not a regular file of at most
    ``MAX_REVISION_BYTES``) is ``None``. The id is one the library already
    lists, so the row discloses nothing new. It reads files: the route
    builds the fleet view off the event loop.
    """

    return StrategyDraftService(home=home).running_revision_id(record.pack_path, record.pack_sha256)


def _fleet_row_for_record(record: kb_config.ArmedPack, tick_index: dict, *, home: Path) -> dict:
    """Closed fleet row for one armed record + optional journal tick evidence."""

    key = (record.venue, record.pack_id, record.pair)
    tick = tick_index.get(key)
    if tick is None:
        last_tick_ts_ms = None
        last_refusal_code = None
        last_tick_result = "no tick yet"
    else:
        last_tick_ts_ms = int(tick["last_tick_ts_ms"])
        last_refusal_code = None
        if tick["_refusals"]:
            last_refusal_code = max(tick["_refusals"], key=lambda item: item[0])[1]
        last_tick_result = _fleet_last_tick_result(
            ticks_total=int(tick["ticks_total"]),
            license_held=record.mode == "live" and bool(alerts_app.current_arm_ticks([tick["license_hold"]], record)),
            last_refusal_code=last_refusal_code,
        )
    return {
        "venue": record.venue,
        "pair": record.pair,
        "mode": record.mode,
        "pack_id": record.pack_id,
        "entries_paused": kb_config.entries_held(record),
        "last_tick_ts_ms": last_tick_ts_ms,
        "last_tick_result": last_tick_result,
        "last_refusal_code": last_refusal_code,
        "detail_href": _fleet_detail_href(venue=record.venue, pair=record.pair),
        "revision_id": _fleet_revision_id(home, record),
    }


def _fleet_group_rows(deployments: list[dict]) -> list[dict]:
    """Group fleet rows by ``(venue, pair)`` for multi-pair supervision.

    One-pack-per-(venue,pair) means each group normally has a single
    deployment; the grouping still surfaces pair/venue as the fleet's
    primary axis so the UI never collapses to ``armed[0]``.
    """

    buckets: dict[tuple[str, str], list[dict]] = {}
    order: list[tuple[str, str]] = []
    for row in deployments:
        key = (str(row["venue"]), str(row["pair"]))
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(row)
    return [
        {
            "venue": venue,
            "pair": pair,
            "deployments": buckets[(venue, pair)],
        }
        for venue, pair in order
    ]


def _fleet_armed_view(
    home: Path,
    *,
    venue: str | None = None,
    pair: str | None = None,
) -> dict:
    """Build the closed-shape armed fleet list with last tick time/result.

    Every armed config record becomes one row. Last-tick fields come from
    the journal when evidence exists; an armed market that has never
    ticked reports ``last_tick_ts_ms: null`` and
    ``last_tick_result: "no tick yet"``. ``detail_href`` is the relative
    deep link the workstation uses to open that market's status detail.
    ``revision_id`` names the saved library revision the record runs when
    its armed file still holds exactly that revision's bytes, and is
    ``null`` otherwise.
    Cash, quantity, stop, cap, and pack path stay off the wire.

    Optional ``venue`` / ``pair`` filters narrow ``deployments`` and
    ``groups`` without collapsing the fleet to ``armed[0]``.
    ``armed_count`` always reports the unfiltered armed total so a
    filtered miss still discloses that other markets are armed.
    """

    home = Path(home)
    venue_filter = (venue or "").strip() or None
    pair_filter = (pair or "").strip() or None
    try:
        config = kb_config.load_config(home)
    except (OSError, ValueError):
        return {
            "schema_version": SCHEMA_VERSION,
            "armed": False,
            "armed_count": 0,
            "deployments": [],
            "groups": [],
        }

    armed_count = len(config.armed)
    tick_index = _fleet_tick_index(home) if config.armed else {}
    deployments: list[dict] = []
    for record in config.armed:
        if venue_filter is not None and record.venue != venue_filter:
            continue
        if pair_filter is not None and record.pair != pair_filter:
            continue
        deployments.append(_fleet_row_for_record(record, tick_index, home=home))

    return {
        "schema_version": SCHEMA_VERSION,
        "armed": bool(deployments),
        "armed_count": armed_count,
        "deployments": deployments,
        "groups": _fleet_group_rows(deployments),
    }


def _fleet_freshness_view(home: Path) -> dict:
    """Candle evidence for every armed feed, one closed row per record.

    Each row is read from the current arm's latest tick with the stale rule
    ``/api/v1/paper/health`` uses (``alerts.candle_is_fresh``):
    ``last_bar_ts_ms`` is the candle that tick read, ``candle_age_s`` its
    age when read, and ``candle_stale`` whether it was older than two
    timeframes. Missing evidence is ``null``. The fleet row stays closed;
    the workstation joins the two on ``(venue, pack_id, pair)``.
    """

    try:
        config = kb_config.load_config(Path(home))
    except (OSError, ValueError):
        return {"schema_version": SCHEMA_VERSION, "feeds": []}
    records = _read_journal_records(Path(home)) if config.armed else []
    feeds: list[dict] = []
    for record in config.armed:
        freshness = alerts_app.feed_freshness(
            alerts_app.current_arm_ticks(records, record),
            timeframe_seconds=alerts_app.pack_timeframe_seconds(record.pack_path),
        )
        feeds.append(
            {
                "venue": record.venue,
                "pack_id": record.pack_id,
                "pair": record.pair,
                "last_bar_ts_ms": freshness.last_bar_ts_ms,
                "candle_age_s": freshness.candle_age_s,
                "candle_stale": freshness.candle_stale,
            }
        )
    return {"schema_version": SCHEMA_VERSION, "feeds": feeds}


# Settings 'Trust & billing' copy for ``GET /api/v1/entitlements`` (M28.14,
# decision D10). Each key states what the code enforces today and is checked
# against it in tests/test_entitlement_disclosure_matches_gate.py.
# EntryGate checks saved paid status, resolved paths and matching content
# before applying the local license cache. Paid installation checks SKU
# entitlements separately. Export and diagnostics do not read the license.
_ENTITLEMENT_RULES: tuple[tuple[str, str, str], ...] = (
    (
        "paid_catalogue_entries_need_license",
        "gated",
        (
            "Paid catalogue packs need a license to open new positions. This includes runs marked as paid "
            "and matching copies that Krellbot can identify from installed packs or verified records. "
            "Saving a paid pack as a draft does not make it free."
        ),
    ),
    (
        "grace_keeps_entries",
        "gated",
        (
            "While the license is active or past due, those packs keep opening positions until the grace date "
            "last verified on this computer. The tick does not go online to check."
        ),
    ),
    (
        "after_grace_entries_stop",
        "gated",
        (
            "After that grace date, or if the license has any other status or was never verified on this "
            "computer, paid catalogue packs open no new positions."
        ),
    ),
    (
        "exits_and_stops_continue",
        "continues",
        "Exits and protective stops keep running for every pack, paid catalogue packs included.",
    ),
    (
        "nothing_force_closed",
        "continues",
        (
            "A lapse never closes a position. Positions are sold only by the pack's exit rule or its stop "
            "protection, as before the lapse."
        ),
    ),
    (
        "export_continues",
        "continues",
        "Export does not read the license. Home export and the journal keep working after a lapse.",
    ),
    (
        "diagnostics_continue",
        "continues",
        "Diagnostics do not read the license. The diagnostic report keeps working after a lapse.",
    ),
    (
        "own_and_community_packs_never_gated",
        "never_gated",
        "Your original packs need no license. Community packs need none unless the run is already marked as paid.",
    ),
    (
        "paid_install_needs_sku_entitlement",
        "records",
        ("Paid packs are not sold individually. A paid catalogue install requires a SKU entitlement on this computer."),
    ),
    (
        "records_can_disagree",
        "records",
        (
            "The license status decides new entries. The SKU entitlements decide paid installs. They are "
            "separate records on this computer and can disagree. A refund removes the SKU entitlement but does "
            "not change the license status, so a refunded pack that is already running keeps opening new "
            "positions until the license lapses."
        ),
    ),
)


def _entitlements_body(home: Path, *, now: int) -> dict:
    """Read-only entitlement disclosure, read through the one entitlement service."""

    from krellbot.application import entitlements as kb_entitlements

    snap = kb_entitlements.snapshot(home, now=int(now))
    return {
        "schema_version": SCHEMA_VERSION,
        "license": {
            "status": snap.license.status,
            "period_end": snap.license.period_end,
            "grace_until": snap.license.grace_until,
            "paid_catalogue_entries_allowed": snap.license.paid_catalogue_entries_allowed,
        },
        "license_gated_packs": list(snap.license_gated_packs),
        "sku_entitlements": list(snap.sku_entitlements),
        "records_can_disagree": True,
        "rules": [{"key": key, "group": group, "text": text} for key, group, text in _ENTITLEMENT_RULES],
    }


def _format_sse(event_id: str, event_name: str, data_payload: dict) -> bytes:
    """Render a single SSE frame. JSON-encode the payload as ``data:``."""

    data = json.dumps(data_payload, sort_keys=True, separators=(",", ":"))
    lines = [
        f"id: {event_id}",
        f"event: {event_name}",
        f"data: {data}",
        "",
        "",
    ]
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")


def _format_resync_marker(last_event_id: str) -> bytes:
    """Render a ``resync_required`` SSE marker with no body."""

    lines = ["event: resync_required", f"id: {last_event_id}", "data: ", "", ""]
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")


def create_app(
    home: Path,
    *,
    port: int,
    bootstrap_token: str,
    runner: Callable | None = None,
    dist_dir: Path | None = None,
    tailnet_access: TailnetAccess | None = None,
) -> FastAPI:
    state = _AppState(
        home=Path(home),
        port=port,
        bootstrap_token=bootstrap_token,
        jobs=JobManager(home=Path(home), runner=runner),
    )

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        from krellbot.application.rehearsal import DRIVER_CADENCE_SECONDS

        async def drive_rehearsal():
            while True:
                await asyncio.sleep(DRIVER_CADENCE_SECONDS)
                # Deliberately synchronous on the API event loop. Commands,
                # reads and driving cannot interleave inside the engine's
                # scoped environment override; no thread executor is used.
                # Keep the driver alive for the next cadence after wallet repair.
                with contextlib.suppress(PaperWalletUnreadable):
                    _rehearsal_service(state).drive()

        task = asyncio.create_task(drive_rehearsal())
        print(
            f"Synthetic rehearsal cadence: one bar every {DRIVER_CADENCE_SECONDS:g}s while running; paused/stopped do not evaluate",
            flush=True,
        )
        try:
            yield
        finally:
            try:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            finally:
                # Sign-in listeners close even if the rehearsal task ended with an error.
                if state.ai_signins is not None:
                    state.ai_signins.close_all()  # type: ignore[attr-defined]

    app = FastAPI(
        title="krellbot.api",
        version=SCHEMA_VERSION,
        lifespan=lifespan,
    )
    app.state.krellbot = state

    from krellbot.api import experiments as _experiments
    from krellbot.api import grid as _grid
    from krellbot.api import predictions as _predictions
    from krellbot.api import spot_variants as _spot_variants
    from krellbot.api import static as _static
    from krellbot.api import strategy_review as _strategy_review

    _experiments.register(app)
    _grid.register(app)
    _predictions.register(app)
    _spot_variants.register(app)
    _strategy_review.register(app)

    _static.register(
        app,
        _resolve_dist_dir(dist_dir),
        bootstrap_token=lambda: None if state.bootstrap_used or tailnet_access else bootstrap_token,
    )

    @app.middleware("http")
    async def _enforce_loopback_host(request: Request, call_next):
        host = request.headers.get("host", "")
        if not is_loopback_host(host, port=port):
            return JSONResponse({"detail": "loopback only"}, status_code=403)
        return await call_next(request)

    if tailnet_access is not None:
        tailnet_access.install(
            app,
            state.sessions,
            port=port,
            dist_dir=_resolve_dist_dir(dist_dir),
            home=state.home,
        )
    else:
        from krellbot.api import tradingview

        tradingview.register(app)

    @app.post("/api/v1/session/bootstrap")
    async def bootstrap(request: Request) -> Response:
        s = _state(request.app)
        origin = request.headers.get("origin", "")
        if not is_loopback_origin(origin, port=s.port):
            return JSONResponse({"detail": "origin not loopback"}, status_code=403)

        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"detail": "invalid body"}, status_code=400)

        submitted = payload.get("token", "")
        if not isinstance(submitted, str) or not hmac.compare_digest(submitted, s.bootstrap_token):
            return JSONResponse({"detail": "wrong token"}, status_code=403)
        if s.bootstrap_used:
            return JSONResponse({"detail": "token already redeemed"}, status_code=403)
        s.bootstrap_used = True

        session_id = generate_session_token()
        csrf_token = generate_csrf_token()
        s.sessions[session_id] = csrf_token

        body = {"schema_version": SCHEMA_VERSION, "csrf_token": csrf_token}
        response = JSONResponse(body, status_code=200)
        response.set_cookie(
            key=SESSION_COOKIE,
            value=session_id,
            httponly=True,
            samesite="strict",
            path="/",
        )
        return response

    @app.get("/api/v1/session/csrf")
    async def session_csrf(request: Request) -> Response:
        """Return the CSRF token for the caller's existing session.

        A page reload loses the module-memory CSRF while the session
        cookie stays valid; this read endpoint lets the reloaded shell
        recover the token. It runs ``_gate_get`` (session membership
        plus the loopback Origin/Host checks), never mints a session,
        and never returns the bootstrap token.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        session_id = request.cookies.get(SESSION_COOKIE)
        csrf_token = s.sessions[session_id]
        return JSONResponse(
            {"schema_version": SCHEMA_VERSION, "csrf_token": csrf_token},
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/v1/session/reconnect/issue")
    async def reconnect_issue(request: Request) -> Response:
        """Issue a short-lived reconnect token for a second browser/profile.

        Local re-pair: an already-authenticated session (cookie + CSRF +
        loopback Origin) mints a one-time token the primary UI (or a
        terminal that holds the same session) can show as text or QR.
        The outstanding offer is replaced on each successful issue.
        Host middleware still refuses non-loopback Host headers.
        """

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        now = _app_now(s)
        offer = issue_reconnect_offer(now=now)
        s.reconnect_offer = offer
        path = reconnect_redeem_path(offer.token)
        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "token": offer.token,
                "expires_at": offer.expires_at,
                "expires_in": max(0, offer.expires_at - now),
                "redeem_path": path,
                "qr_payload": f"http://127.0.0.1:{s.port}{path}",
            },
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/v1/session/reconnect/redeem")
    async def reconnect_redeem(request: Request) -> Response:
        """Redeem a reconnect token into a new authenticated session.

        Same loopback-Origin gate as bootstrap (no prior session required).
        A matching unexpired token is single-use: the offer is cleared
        before the new session cookie is set. Expired, wrong, or already-
        spent tokens are 403. Does not revive the one-time bootstrap
        token and does not weaken Host/Origin/CSRF checks for later
        state changes.
        """

        s = _state(request.app)
        origin = request.headers.get("origin", "")
        if not is_loopback_origin(origin, port=s.port):
            return JSONResponse({"detail": "origin not loopback"}, status_code=403)

        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"detail": "invalid body"}, status_code=400)

        submitted = payload.get("token", "")
        now = _app_now(s)
        offer = s.reconnect_offer
        if not reconnect_offer_valid(offer, submitted=submitted if isinstance(submitted, str) else "", now=now):
            detail = "token expired" if offer is not None and int(now) >= int(offer.expires_at) else "wrong token"
            # Clear a spent/expired offer so a stale QR cannot be retried
            # after the clock advances past expiry (wrong token leaves a
            # still-valid offer for the rightful redeem).
            if offer is not None and int(now) >= int(offer.expires_at):
                s.reconnect_offer = None
            return JSONResponse({"detail": detail}, status_code=403)

        s.reconnect_offer = None
        session_id = generate_session_token()
        csrf_token = generate_csrf_token()
        s.sessions[session_id] = csrf_token

        body = {"schema_version": SCHEMA_VERSION, "csrf_token": csrf_token}
        response = JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})
        response.set_cookie(
            key=SESSION_COOKIE,
            value=session_id,
            httponly=True,
            samesite="strict",
            path="/",
        )
        return response

    @app.post("/api/v1/commands")
    async def commands(request: Request) -> Response:
        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"detail": "invalid body"}, status_code=400)

        command = payload.get("command", "")
        inner = payload.get("payload") or {}
        if not isinstance(command, str) or not isinstance(inner, dict):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        correlation_id = payload.get("correlation_id") or ""

        if command.startswith("rehearsal."):
            from krellbot.application.rehearsal import COMMANDS

            if inner.get("mode") == "live" or payload.get("mode") == "live":
                return JSONResponse({"detail": "live orders are disabled"}, status_code=403)
            if command not in COMMANDS:
                return JSONResponse({"detail": f"unknown command {command}"}, status_code=403)
            if inner:
                return JSONResponse({"detail": "invalid body"}, status_code=400)
            try:
                result = _rehearsal_service(s).handle(command, inner)
            except PaperWalletUnreadable:
                return _rehearsal_unavailable()
            # Keep the durable service envelope and supply the actual UI
            # client's `status` readback. No synthetic success or fills.
            return JSONResponse({**result, "status": _rehearsal_wire(result["rehearsal"])}, status_code=200)

        if command == "live.guardrails":
            # Deploy preflight surface: active rails before arm + journal
            # refusals. Never places an order. Optional revision_id loads
            # pack risk (stop / max_account_pct) from the draft store.
            venue = inner.get("venue") or "kraken"
            revision_id = inner.get("revision_id")
            journal_flag = inner.get("journal", True)
            if not isinstance(venue, str):
                return JSONResponse({"detail": "invalid body"}, status_code=400)
            if revision_id is not None and not isinstance(revision_id, str):
                return JSONResponse({"detail": "invalid body"}, status_code=400)
            if not isinstance(journal_flag, bool):
                return JSONResponse({"detail": "invalid body"}, status_code=400)
            pack_for_rails = None
            if revision_id:
                try:
                    _trusted, pack_for_rails = _draft_service(s).pack_for_arm(revision_id)
                except RevisionChanged as exc:
                    return JSONResponse(
                        {
                            "schema_version": SCHEMA_VERSION,
                            "code": REVISION_CHANGED,
                            "ok": False,
                            "effect": "refused",
                            "message": exc.message,
                        },
                        status_code=409,
                    )
                except RevisionNotFound:
                    return JSONResponse(
                        {
                            "schema_version": SCHEMA_VERSION,
                            "code": "draft_not_found",
                            "ok": False,
                            "effect": "refused",
                            "message": f"draft {revision_id} not found",
                        },
                        status_code=404,
                    )
                except DraftNotRunnable:
                    msg = f"draft {revision_id} is not runnable"
                    return JSONResponse(
                        {
                            "schema_version": SCHEMA_VERSION,
                            "code": "draft_not_runnable",
                            "ok": False,
                            "effect": "refused",
                            "message": msg,
                        },
                        status_code=403,
                    )
            body = live_guardrails.evaluate(
                s.home,
                venue=venue,
                pack_data=pack_for_rails,
                journal=journal_flag,
                now=_now_seconds(),
            )
            return JSONResponse(body, status_code=200)
        if command == "live.preflight":
            # ``live.preflight`` is the single carve-out from the prefix
            # gate: a sandbox-mode dry-run against the injectable venue
            # transport that never sends an order. Every other ``live.*``
            # command still returns 403 below; the ``mode == "live"``
            # payload refusal remains in force for non-preflight commands.
            if live_gate.kill_state(s.home).engaged:
                return JSONResponse(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "code": "kill_switch_engaged",
                        "ok": False,
                        "effect": "refused",
                        "message": "kill switch engaged",
                    },
                    status_code=200,
                )
            venue = inner.get("venue") or "kraken"
            account_id = inner.get("account_id") or venue
            revision_id = inner.get("revision_id")
            mode = inner.get("mode")
            if (
                not isinstance(venue, str)
                or not isinstance(account_id, str)
                or not isinstance(revision_id, str)
                or not isinstance(mode, str)
            ):
                return JSONResponse({"detail": "invalid body"}, status_code=400)
            # The check can wait on the exchange for minutes (Kraken's rate
            # limit sleeps 300 s, then 600 s), so it runs on a thread of its
            # own and this loop keeps answering, the freeze included. Not the
            # default thread pool: ``asyncio.to_thread`` commands share it,
            # and the process does not exit until its threads are done. A
            # daemon thread is left behind at exit, like the server's own.
            # One preflight of this app at a time: two would race on
            # Kraken's nonce file, so another is refused at once, after the
            # refusals above and before it reads the keyring or calls the
            # exchange. A request that goes away keeps the place until its
            # check is done, as ``_run_bundle_import`` does.
            if s.live_preflight_running:
                return JSONResponse(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "code": "preflight_in_progress",
                        "ok": False,
                        "effect": "refused",
                        "message": "Another preflight is still running. Try again when it finishes.",
                    },
                    status_code=200,
                )
            stored_mode = _stored_deployment_mode(s.home)
            # Built here, on the loop: the keyring is read and the adapter
            # takes its nonce file from the home now, never from a thread.
            transport = _live_transport(s, venue=venue)
            drafts = _draft_service(s)

            def preflight_pack(revision: str) -> dict | None:
                from krellbot.application.live_preflight import PreflightBlockedError

                # Only a canonical draft ID can enter the filesystem reader.
                # Older account checks use a free-form label instead.
                if len(revision) != 64 or any(c not in "0123456789abcdef" for c in revision):
                    return None
                try:
                    return drafts.pack_for_arm(revision)[1]
                except RevisionChanged as exc:
                    raise PreflightBlockedError(exc.message) from None
                except (RevisionNotFound, DraftNotRunnable):
                    raise PreflightBlockedError(
                        "Select a saved, validated strategy revision to check this order."
                    ) from None

            # The revision is read here, on the loop, where ``paper.arm`` reads
            # and marks drafts too, so the check's thread opens no draft file
            # while it waits on the exchange. The check receives what reading
            # it gave, or raised, when it asks for it, so its answers and
            # their order stay the same.
            try:
                stored_revision: tuple = (preflight_pack(revision_id), None)
            except Exception as exc:  # noqa: BLE001 - raised again where the check reads the revision
                stored_revision = (None, exc)

            def stored_pack(_revision: str) -> dict | None:
                pack, failure = stored_revision
                if failure is not None:
                    raise failure
                return pack

            def preflight_bars(exchange: str, pair: str, timeframe: str):
                from krellbot.data.scheduled_venues import fetch_public_candles
                from krellbot.data.spot_public import public_transport_for

                return fetch_public_candles(
                    exchange, pair, timeframe, public_transport_for(exchange), include_forming=False
                )

            loop = asyncio.get_running_loop()
            job: asyncio.Future = loop.create_future()
            context = contextvars.copy_context()

            def deliver(outcome: tuple) -> None:
                if not job.done():
                    job.set_result(outcome)

            def check() -> None:
                try:
                    outcome = (
                        context.run(
                            live_preflight_evaluate,
                            read_pack=stored_pack,
                            read_bars=preflight_bars,
                            account_id=account_id,
                            revision_id=revision_id,
                            mode=mode,
                            transport=transport,
                            stored_mode=stored_mode,
                        ),
                        None,
                    )
                except BaseException as exc:  # noqa: BLE001 - raised again in the request, as asyncio.to_thread does
                    outcome = (None, exc)
                # A closed loop has no request left to answer.
                with contextlib.suppress(RuntimeError):
                    loop.call_soon_threadsafe(deliver, outcome)

            threading.Thread(target=check, name="krellbot-live-preflight", daemon=True).start()
            s.live_preflight_running = True

            def give_back(_job: asyncio.Future) -> None:
                s.live_preflight_running = False

            job.add_done_callback(give_back)
            result, failure = await asyncio.shield(job)
            if failure is not None:
                raise failure
            return JSONResponse(result.to_dict(), status_code=200)
        if command == "live.promote":
            venue = inner.get("venue")
            pair = inner.get("pair")
            revision_id = inner.get("revision_id")
            if not isinstance(venue, str) or not isinstance(pair, str) or not isinstance(revision_id, str):
                return JSONResponse({"detail": "invalid body"}, status_code=400)
            promote = live_gate.check_promotion(
                s.home,
                venue=venue,
                pair=pair,
                revision_id=revision_id,
            )
            body_promote = {
                "schema_version": SCHEMA_VERSION,
                "code": promote.code,
                "ok": False,
                "message": promote.message,
                "effect": "refused",
                "venue": venue,
                "pair": pair,
            }
            return JSONResponse(body_promote, status_code=200)
        if command == "operations.kill":
            reason = inner.get("reason")
            if not isinstance(reason, str):
                return JSONResponse(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "code": "bad_input",
                        "ok": False,
                        "effect": "refused",
                        "message": "reason must be a string",
                    },
                    status_code=200,
                )
            try:
                state = live_gate.engage_kill(s.home, reason=reason, now=_now_seconds())
            except live_gate.EntryFrozen as exc:
                return _freeze_refusal(exc, "Cannot confirm the freeze. Check the workstation state.")
            except ValueError as exc:
                return JSONResponse(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "code": "bad_input",
                        "ok": False,
                        "effect": "refused",
                        "message": str(exc),
                    },
                    status_code=200,
                )
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": "kill_switch_engaged",
                    "ok": True,
                    "effect": "changed",
                    "kill_switch": state.to_dict(),
                },
                status_code=200,
            )
        if command == "operations.release_kill":
            try:
                state = live_gate.release_kill(s.home)
            except live_gate.EntryFrozen as exc:
                return _freeze_refusal(exc, "Cannot safely release the freeze. Check the workstation state.")
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": "kill_switch_released",
                    "ok": True,
                    "effect": "changed",
                    "kill_switch": state.to_dict(),
                },
                status_code=200,
            )
        if command == "operations.resolve_order":
            # Retire one unresolved order from recorded venue evidence, or on
            # the operator's assertion with the client order id typed back.
            # Never sends an order; the engine takes the venue's tick lock.
            from krellbot.run import OperatorResolveResult, resolve_order_by_operator

            client_order_id = inner.get("client_order_id")
            outcome = inner.get("outcome")
            if not isinstance(client_order_id, str) or (outcome is not None and not isinstance(outcome, str)):
                resolved = OperatorResolveResult(code="bad_input")
            else:
                resolved = resolve_order_by_operator(
                    home=s.home,
                    coid=client_order_id,
                    outcome=outcome,
                    executed_qty=inner.get("executed_qty"),
                    confirmation=inner.get("confirmation"),
                )
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": resolved.code,
                    "ok": resolved.ok,
                    "effect": resolved.effect,
                    "message": resolved.message,
                    "client_order_id": client_order_id if isinstance(client_order_id, str) else None,
                    "outcome": resolved.outcome,
                    "filled_qty": None if resolved.filled_qty is None else str(resolved.filled_qty),
                    "evidence": resolved.evidence,
                    "attributed": resolved.attributed,
                },
                status_code=200,
                headers={"Cache-Control": "no-store"},
            )
        if command == "operations.settle_stop_cancel":
            # Settle one run's stop cancel record from the venue's answer
            # only: the engine runs the tick's own read of the stop's order
            # record under the venue's tick lock. Never sends, places,
            # cancels or sells; without an answer the hold stays. A failure
            # the engine does not name answers ``check_failed`` in fixed
            # words, never its text, and the screen reads its lists again.
            from krellbot.run import StopCancelSettleResult, settle_stop_cancel_by_operator

            venue = inner.get("venue")
            pair = inner.get("pair")
            if not isinstance(venue, str) or not isinstance(pair, str):
                settled = StopCancelSettleResult(code="bad_input")
            else:
                try:
                    settled = await asyncio.to_thread(
                        settle_stop_cancel_by_operator,
                        venue=venue,
                        pair=pair,
                        open_venue=s.close_venue_opener,
                        home=s.home,
                    )
                except Exception as exc:  # noqa: BLE001 — any failure answers in fixed words, never its text.
                    import logging

                    logging.getLogger("krellbot.api").warning("stop check failed: %s", type(exc).__name__)
                    settled = StopCancelSettleResult(code="check_failed", effect="unknown")
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "correlation_id": correlation_id,
                    "code": settled.code,
                    "ok": settled.ok,
                    "effect": settled.effect,
                    "message": settled.message,
                    "venue": venue if isinstance(venue, str) else None,
                    "pair": pair if isinstance(pair, str) else None,
                    "mode": settled.mode,
                },
                status_code=200,
                headers={"Cache-Control": "no-store"},
            )
        if command == "positions.close":
            # Sell exactly the strategy-owned quantity of one arm (paper or
            # live) on the operator's word, with the pair typed back. The
            # engine runs the tick's exit under the venue's tick lock: it
            # cancels the stop, sells, journals what executed and holds new
            # entries. A refusal sends nothing; on paper it can keep the one
            # installment record the next tick would have written (see
            # run.close_position). The paper panel also sends the arm number
            # its status showed (``arm_id``), and the engine refuses a close
            # of any other run; a request without one closes the run armed now.
            from krellbot.run import ClosePositionResult, close_position

            venue = inner.get("venue")
            pair = inner.get("pair")
            confirmation = inner.get("confirmation")
            arm_id = inner.get("arm_id")
            if (
                not isinstance(venue, str)
                or not isinstance(pair, str)
                or (confirmation is not None and not isinstance(confirmation, str))
                or (arm_id is not None and not isinstance(arm_id, str))
            ):
                closed = ClosePositionResult(code="bad_input")
            else:
                closed = await asyncio.to_thread(
                    close_position,
                    venue=venue,
                    pair=pair,
                    confirmation=confirmation,
                    arm_id=arm_id,
                    open_venue=s.close_venue_opener,
                    home=s.home,
                )
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "correlation_id": correlation_id,
                    "code": closed.code,
                    "ok": closed.ok,
                    "effect": closed.effect,
                    "message": closed.message,
                    "venue": venue if isinstance(venue, str) else None,
                    "pair": pair if isinstance(pair, str) else None,
                    "mode": closed.mode,
                    "client_order_id": closed.client_order_id,
                    "requested_qty": None if closed.requested_qty is None else str(closed.requested_qty),
                    "sold_qty": None if closed.sold_qty is None else str(closed.sold_qty),
                },
                status_code=200,
                headers={"Cache-Control": "no-store"},
            )
        if command == "alerts.ack":
            alert_id = inner.get("alert_id")
            if not isinstance(alert_id, str):
                return JSONResponse({"detail": "invalid body"}, status_code=400)
            try:
                acked = alerts_app.acknowledge(s.home, alert_id, now=_now_seconds())
            except KeyError:
                return JSONResponse(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "code": "alert_not_found",
                        "ok": False,
                    },
                    status_code=404,
                )
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": "acknowledged",
                    "ok": True,
                    "alert": acked.to_dict(),
                },
                status_code=200,
            )
        if command == DAILY_LOSS_LIMIT_COMMAND:
            return _set_daily_loss_limit(s, inner)
        if command == "live.arm":
            # Web live arm behind the existing gate. While PAPER_ONLY_RELEASE
            # is active, refuse with an honest structured 403 before any
            # pack/key/transport work. When live is re-enabled, authorize via
            # grant + kill switch + env and skip stdin Type LIVE (grant
            # already required typed LIVE). Deploy/Operations confirm sends
            # typed LIVE again on the arm payload; a wrong confirmation is
            # refused before pack/key work. The venue must be a qualified
            # live venue (live_gate.WEB_LIVE_ARM_VENUES). Operator
            # user-policy deny-live still applies after the release gate so
            # a future flip cannot bypass a local deny.
            if release_policy.paper_only_release_active():
                paper_only = live_gate.check_web_live_arm(
                    s.home,
                    venue="kraken",
                    pair="unused",
                )
                return _live_arm_gate_refusal(paper_only, home=s.home, venue="kraken")
            live_policy = user_policy_app.ensure_allowed(s.home, user_policy_app.ACTION_LIVE)
            if not live_policy.ok:
                return JSONResponse(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "code": live_policy.code,
                        "ok": False,
                        "effect": "refused",
                        "message": live_policy.message,
                        "detail": live_policy.message,
                        "action": user_policy_app.ACTION_LIVE,
                    },
                    status_code=403,
                )

            venue = inner.get("venue")
            pack_path_raw = inner.get("pack_path")
            revision_id = inner.get("revision_id")
            confirmation = inner.get("confirmation")
            if not isinstance(venue, str) or not venue:
                return JSONResponse({"detail": "invalid body"}, status_code=400)
            venue_refusal = live_gate.check_web_live_arm_venue(venue)
            if venue_refusal is not None:
                return _live_arm_gate_refusal(venue_refusal, home=s.home, venue=venue)
            confirm_refusal = live_gate.validate_web_live_arm_confirmation(confirmation)
            if confirm_refusal is not None:
                return _live_arm_gate_refusal(confirm_refusal, home=s.home, venue=venue)
            if not pack_path_raw and not revision_id:
                return JSONResponse({"detail": "invalid body"}, status_code=400)

            trusted_pack: Path | None = None
            pack_data: object | None = None
            if revision_id:
                if not isinstance(revision_id, str):
                    return JSONResponse({"detail": "invalid body"}, status_code=400)
                try:
                    draft = _draft_service(s)
                    # Server-owned draft path + pack bytes; never from client path.
                    trusted_pack, pack_data = draft.pack_for_arm(revision_id)
                except RevisionChanged as exc:
                    return JSONResponse(
                        {
                            "schema_version": SCHEMA_VERSION,
                            "code": REVISION_CHANGED,
                            "ok": False,
                            "message": exc.message,
                            "effect": "refused",
                            "detail": exc.message,
                        },
                        status_code=409,
                    )
                except RevisionNotFound:
                    return JSONResponse(
                        {
                            "schema_version": SCHEMA_VERSION,
                            "code": "draft_not_found",
                            "ok": False,
                            "message": f"draft {revision_id} not found",
                            "effect": "refused",
                            "detail": f"draft {revision_id} not found",
                        },
                        status_code=404,
                    )
                except DraftNotRunnable:
                    msg = f"draft {revision_id} is not runnable"
                    return JSONResponse(
                        {
                            "schema_version": SCHEMA_VERSION,
                            "code": "draft_not_runnable",
                            "ok": False,
                            "message": msg,
                            "effect": "refused",
                            "detail": msg,
                        },
                        status_code=403,
                    )
            else:
                if not isinstance(pack_path_raw, str):
                    return JSONResponse({"detail": "invalid body"}, status_code=400)
                basename = _client_pack_basename(pack_path_raw)
                if basename is None:
                    return JSONResponse({"detail": "invalid body"}, status_code=400)
                # Path is home + sanitized basename only (no user directories).
                trusted_pack = s.home / basename
                try:
                    pack_data = json.loads(trusted_pack.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                    return JSONResponse(
                        {
                            "schema_version": SCHEMA_VERSION,
                            "code": "pack_has_no_market",
                            "ok": False,
                            "effect": "refused",
                            "message": f"pack has no market for {venue}",
                            "detail": f"pack has no market for {venue}",
                        },
                        status_code=400,
                    )

            if trusted_pack is None:
                return JSONResponse({"detail": "invalid body"}, status_code=400)

            pair = _pair_from_pack_data(pack_data, venue)
            if pair is None:
                return JSONResponse(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "code": "pack_has_no_market",
                        "ok": False,
                        "effect": "refused",
                        "message": f"pack has no market for {venue}",
                        "detail": f"pack has no market for {venue}",
                    },
                    status_code=400,
                )

            # Surface pack risk rails before arm_pack so refusals carry
            # closed reason codes in the journal (M20.3) without widening
            # the run/ arm path.
            pack_risk = live_guardrails.inspect_pack_risk(pack_data)
            pack_id = pack_risk.pack_id if pack_risk is not None else "-"
            if pack_risk is not None and not pack_risk.stop_ok:
                live_guardrails.journal_refusal(
                    s.home,
                    venue=venue,
                    pack_id=pack_id,
                    pair=pair,
                    code=live_guardrails.CODE_STOP_REQUIRED,
                    message="live arm requires a stop",
                    now=_now_seconds(),
                )
                return JSONResponse(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "code": live_guardrails.CODE_STOP_REQUIRED,
                        "ok": False,
                        "effect": "refused",
                        "message": "live arm requires a stop",
                        "detail": "live arm requires a stop",
                        "venue": venue,
                        "pair": pair,
                    },
                    status_code=403,
                )
            if pack_risk is not None and not pack_risk.max_account_pct_ok:
                live_guardrails.journal_refusal(
                    s.home,
                    venue=venue,
                    pack_id=pack_id,
                    pair=pair,
                    code=live_guardrails.CODE_MAX_ACCOUNT_PCT,
                    message="live arm requires max_account_pct > 0",
                    now=_now_seconds(),
                )
                return JSONResponse(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "code": live_guardrails.CODE_MAX_ACCOUNT_PCT,
                        "ok": False,
                        "effect": "refused",
                        "message": "live arm requires max_account_pct > 0",
                        "detail": "live arm requires max_account_pct > 0",
                        "venue": venue,
                        "pair": pair,
                    },
                    status_code=403,
                )

            gate = live_gate.check_web_live_arm(s.home, venue=venue, pair=pair)
            if not gate.ok:
                return _live_arm_gate_refusal(
                    gate,
                    home=s.home,
                    venue=venue,
                    pair=pair,
                    pack_id=pack_id,
                )
            # Successful gate ⇒ grant already collected typed LIVE; skip stdin
            # (see live_gate.web_arm_skips_stdin_confirmation).

            def arm_refused(message: str) -> JSONResponse:
                return JSONResponse(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "correlation_id": correlation_id,
                        "code": "live_arm_refused",
                        "ok": False,
                        "effect": "refused",
                        "message": message,
                        "detail": message,
                        "venue": venue,
                        "pair": pair,
                    },
                    status_code=403,
                )

            conflict = venue_mode_refusal(s.home, venue, "live")
            if conflict:
                return arm_refused(conflict)

            # Probe the stored key before arm_pack so withdraw-capable and
            # unknown-permission keys get typed 403s (M20.2 / SECURITY.md).
            # arm_pack still re-checks via key_check as defense in depth.
            key_refusal = _live_arm_key_refusal(
                venue=venue,
                pair=pair,
                correlation_id=correlation_id,
                probe=_live_arm_key_probe(s, venue),
            )
            if key_refusal is not None:
                return key_refusal

            from krellbot.run import arm_pack, daily_loss

            basis = None

            def read_loss_basis(confirmed_venue: str, confirmed_pair: str) -> Decimal | None:
                nonlocal basis
                if (confirmed_venue, confirmed_pair) == (venue, pair):
                    basis = daily_loss.live_basis(_live_transport(s, venue=venue), venue, pair)
                return basis

            rc = await asyncio.to_thread(
                arm_pack,
                trusted_pack,
                venue=venue,
                mode="live",
                home=s.home,
                skip_confirm=True,
                key_check=_live_arm_key_check(s),
                read_loss_basis=read_loss_basis,
            )
            if rc == 0:
                _emit_funnel(s, "arm", sku=trusted_pack.stem)
                if revision_id:
                    try:
                        _draft_service(s).mark_deployed(revision_id)
                    except (RevisionNotFound, DraftNotRunnable):
                        pass
                return JSONResponse(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "correlation_id": correlation_id,
                        "code": "armed",
                        "ok": True,
                        "effect": "changed",
                        "message": (
                            f"armed on {venue} {pair}"
                            if basis is not None
                            else f"armed on {venue} {pair}. New entries are held because the free quote balance could not be verified. Check the balance and re-arm."
                        ),
                        "venue": venue,
                        "pair": pair,
                    },
                    status_code=200,
                )
            return arm_refused(venue_mode_refusal(s.home, venue, "live") or "live arm refused")
        if command in {"live.pause_entries", "live.resume_entries"}:
            from krellbot.application.live_pause import set_live_pause

            venue, pair, run_ref = inner.get("venue"), inner.get("pair"), inner.get("live_run_ref")
            if (
                not isinstance(venue, str)
                or not venue
                or not isinstance(pair, str)
                or not pair
                or not isinstance(run_ref, str)
                or re.fullmatch(r"[0-9a-f]{64}", run_ref) is None
            ):
                return JSONResponse({"detail": "invalid body"}, status_code=400)
            changed = await asyncio.to_thread(
                set_live_pause,
                s.home,
                venue=venue,
                pair=pair,
                expected_run_ref=run_ref,
                paused=command == "live.pause_entries",
                correlation_id=correlation_id if isinstance(correlation_id, str) else "",
            )
            return JSONResponse(changed.to_dict(), status_code=200, headers={"Cache-Control": "no-store"})
        if command == "live.disarm":
            # Run's Stop on a live arm: the engine removes the stored live
            # record as ``run.disarm_pack`` does, under the venue's tick lock,
            # and sends nothing to the venue. The stored record's mode decides;
            # the payload's ``mode`` is never read. Not gated by the release
            # policy or the kill switch: stopping trades nothing, and a build
            # that cannot manage the home's live state refuses in the engine.
            from krellbot.application.paper import stop_live_run

            venue = inner.get("venue")
            pair = inner.get("pair")
            if not isinstance(venue, str) or not venue or not isinstance(pair, str) or not pair:
                return JSONResponse({"detail": "invalid body"}, status_code=400)
            stopped = await asyncio.to_thread(
                stop_live_run,
                s.home,
                venue=venue,
                pair=pair,
                correlation_id=correlation_id if isinstance(correlation_id, str) else "",
            )
            return JSONResponse(stopped.to_dict(), status_code=200, headers={"Cache-Control": "no-store"})
        if command.startswith("live."):
            return JSONResponse({"detail": "live orders are disabled"}, status_code=403)
        if inner.get("mode") == "live":
            return JSONResponse({"detail": "live orders are disabled"}, status_code=403)
        if command not in PAPER_COMMANDS:
            return JSONResponse({"detail": f"unknown command {command}"}, status_code=403)

        service = _paper_service(s)

        if command == "paper.arm":
            # ``paper.arm`` may be addressed by ``pack_path`` (legacy) or
            # by ``revision_id`` for a draft (NS08a). Draft addressing
            # resolves the on-disk draft bytes without rewriting the
            # file. A non-runnable draft is refused before any config
            # byte changes.
            pack_path = inner.get("pack_path")
            revision_id = inner.get("revision_id")
            source_path: Path | None = None
            if not pack_path and not revision_id:
                return JSONResponse({"detail": "invalid body"}, status_code=400)
            if revision_id:
                try:
                    if not isinstance(revision_id, str) or _SIZE_PREVIEW_REVISION.fullmatch(revision_id) is None:
                        # Only a digest names a saved revision: no path is built from any other id.
                        raise RevisionNotFound(revision_id)
                    draft = _draft_service(s)
                    source_path, _pack = draft.pack_for_arm(revision_id)
                    # The arm reads a content-addressed copy of the bytes checked against the id, as Krell's and
                    # TradingView's arms do, so a draft file replaced after this check is never what arms.
                    from krellbot.agent.arm_registry import snapshot_pack

                    checked = draft.checked_revision(revision_id)[1]
                    if len(checked) > MAX_REVISION_BYTES:
                        # A paper run could not read it back (run.arm_pack refuses it); say why, as a refusal.
                        return _arm_refused(200, REVISION_TOO_LARGE_FOR_PAPER, REVISION_TOO_LARGE_FOR_PAPER_MESSAGE)
                    try:
                        pack_path = snapshot_pack(s.home, checked)
                    except OSError:
                        return _arm_refused(409, PACK_COPY_FAILED, _pack_copy_failed_message(revision_id))
                except RevisionChanged as exc:
                    return _arm_refused(409, REVISION_CHANGED, exc.message)
                except RevisionUnreadable as exc:
                    return _arm_refused(409, REVISION_UNREADABLE, exc.message)
                except RevisionNotFound:
                    return JSONResponse(
                        {
                            "schema_version": SCHEMA_VERSION,
                            "code": "draft_not_found",
                            "ok": False,
                            "message": f"draft {revision_id} not found",
                            "effect": "refused",
                            "revision_before": None,
                            "revision_after": None,
                        },
                        status_code=404,
                    )
                except DraftNotRunnable as exc:
                    return JSONResponse(
                        {
                            "schema_version": SCHEMA_VERSION,
                            "code": "draft_not_runnable",
                            "ok": False,
                            "message": str(exc),
                            "effect": "refused",
                            "revision_before": None,
                            "revision_after": None,
                        },
                        status_code=403,
                    )
            else:
                # Trusted resolve under home packs / packs/community only —
                # never join a client-supplied directory (CodeQL). Same
                # basename confinement as live.arm; community installs live
                # under packs/community/.
                if not isinstance(pack_path, str):
                    return JSONResponse({"detail": "invalid body"}, status_code=400)
                basename = _client_pack_basename(pack_path)
                if basename is None:
                    return JSONResponse({"detail": "invalid body"}, status_code=400)
                candidates = (
                    s.home / "packs" / basename,
                    s.home / "packs" / "community" / basename,
                    s.home / "packs" / "catalog" / basename,
                )
                resolved = next((path for path in candidates if path.is_file()), None)
                if resolved is None:
                    return JSONResponse(
                        {
                            "schema_version": SCHEMA_VERSION,
                            "code": "pack_not_found",
                            "ok": False,
                            "message": "pack not found",
                            "effect": "refused",
                            "revision_before": None,
                            "revision_after": None,
                        },
                        status_code=404,
                    )
                pack_path = resolved
            result = service.arm(
                Path(pack_path),
                venue=inner["venue"],
                mode=inner.get("mode", "paper"),
                paper_balance=Decimal(inner["paper_balance"]),
                correlation_id=correlation_id,
                source_path=source_path,
            )
            if result.ok:
                # Funnel arm event: pack id stem only — never strategy source.
                arm_sku = Path(pack_path).stem if pack_path is not None else ""
                _emit_funnel(s, "arm", sku=arm_sku)
            if revision_id and result.ok:
                try:
                    _draft_service(s).mark_deployed(revision_id)
                except (RevisionNotFound, DraftNotRunnable):
                    pass
        elif command == "paper.disarm":
            result = service.disarm(
                venue=inner["venue"],
                pair=inner["pair"],
                correlation_id=correlation_id,
            )
        elif command == "paper.pause_entries":
            result = service.pause_entries(
                venue=inner["venue"],
                pair=inner["pair"],
                correlation_id=correlation_id,
            )
        elif command == "paper.resume_entries":
            result = service.resume_entries(
                venue=inner["venue"],
                pair=inner["pair"],
                correlation_id=correlation_id,
            )
        elif command == "paper.raise_stop":
            if "new_stop" not in inner:
                return JSONResponse({"detail": "invalid stop", "code": "invalid_stop"}, status_code=400)
            try:
                new_stop_value = Decimal(str(inner["new_stop"]))
                if not new_stop_value.is_finite():
                    return JSONResponse({"detail": "invalid stop", "code": "invalid_stop"}, status_code=400)
            except (InvalidOperation, ValueError, TypeError):
                return JSONResponse({"detail": "invalid stop", "code": "invalid_stop"}, status_code=400)
            result = service.raise_stop(
                venue=inner["venue"],
                pair=inner["pair"],
                new_stop=new_stop_value,
                correlation_id=correlation_id,
            )
        elif command == "paper.export":
            result = service.export(
                venue=inner["venue"],
                pair=inner["pair"],
                correlation_id=correlation_id,
            )
        else:
            return JSONResponse({"detail": f"unknown command {command}"}, status_code=403)

        return JSONResponse(result.to_dict(), status_code=200)

    @app.get("/api/v1/research/capacity")
    async def research_capacity(request: Request) -> Response:
        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        return JSONResponse(s.jobs.capacity())

    @app.post("/api/v1/research/jobs")
    async def research_jobs(request: Request) -> Response:
        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"detail": "invalid body"}, status_code=400)

        kind = payload.get("kind", JOB_KIND_RESEARCH_BACKTEST)
        if not isinstance(kind, str):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        # Only a kind with a handler runs; any other (``export.reproducibility``
        # included) is refused before a job exists, in fixed words.
        if kind not in SUPPORTED_JOB_KINDS:
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": JOB_ERROR_UNSUPPORTED_KIND,
                    "message": UNSUPPORTED_KIND_MESSAGE,
                },
                status_code=400,
            )
        correlation_id = payload.get("correlation_id")
        if not isinstance(correlation_id, str):
            correlation_id = ""

        # F4 — refuse an ambiguous pack source: both a non-empty
        # ``pack_path`` and a non-empty ``revision_id``. The default
        # runner prefers ``pack_path`` over ``revision_id``, so a
        # payload that sets both would silently run the typed path
        # instead of the revision the UI showed. Surface the refusal
        # before ``jobs.submit`` so no job is created.
        pack_path_raw = payload.get("pack_path")
        revision_id_raw = payload.get("revision_id")
        pack_path_filled = isinstance(pack_path_raw, str) and pack_path_raw != ""
        revision_id_filled = isinstance(revision_id_raw, str) and revision_id_raw != ""
        if pack_path_filled and revision_id_filled:
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": "ambiguous_pack_source",
                    "message": ("request sets both pack_path and revision_id; pick one"),
                },
                status_code=400,
            )

        # A window pin id is a key in the persisted pin store; a malformed one
        # is refused before a job exists. A null pin id runs unpinned.
        pin_id = payload.get("pin_id")
        if pin_id is not None and not is_valid_pin_id(pin_id):
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": CODE_INVALID_PIN_ID,
                    "message": INVALID_PIN_ID_MESSAGE,
                },
                status_code=400,
            )

        # Swapped holdout bounds would lock a holdout that guards nothing; they
        # are refused before a job exists, so no lock is ever written for them.
        # Bounds that are not a pair of ints stay the run's own refusal.
        holdout_from_ms = payload.get("holdout_from_ms")
        holdout_to_ms = payload.get("holdout_to_ms")
        if type(holdout_from_ms) is int and type(holdout_to_ms) is int and holdout_from_ms > holdout_to_ms:
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": CODE_INVALID_HOLDOUT,
                    "message": HOLDOUT_ORDER_MESSAGE,
                },
                status_code=400,
            )

        # Only ``true`` asks to score a locked holdout; anything but a boolean
        # (or null, which runs as ``false``) is refused before a job exists.
        confirmation = payload.get("confirmation")
        if confirmation is not None and type(confirmation) is not bool:
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": "invalid_confirmation",
                    "message": "confirmation must be true or false",
                },
                status_code=400,
            )

        # Bayesian search (``optimizer``) is a research.sweep option only. Any
        # other kind that carries one, or a malformed one, is refused before a
        # job exists, so no job runs without the search it asked for.
        optimizer_refused = optimizer_refusal(payload)
        if optimizer_refused is not None:
            return JSONResponse({"schema_version": SCHEMA_VERSION, **optimizer_refused}, status_code=400)

        # A malformed batch (no strategy, no members or more than eight, a
        # missing field, a window that starts after it ends, a venue outside
        # the research whitelist) is refused before a job exists.
        if kind == JOB_KIND_RESEARCH_BATCH:
            batch_refusal = batch_request_refusal(payload)
            if batch_refusal is not None:
                return JSONResponse({"schema_version": SCHEMA_VERSION, **batch_refusal}, status_code=400)

        # A malformed sweep (no strategy or two, no selection metric or one that
        # is not a receipt metric, bad cost scenarios), one whose pack cannot be
        # read as a JSON object, or one whose pack's grid times its cost
        # scenarios makes more than 64 trials, is refused before a job exists,
        # in fixed words. The pack is read off the event loop.
        if kind == JOB_KIND_RESEARCH_SWEEP:
            sweep_refusal = sweep_request_refusal(payload)
            if sweep_refusal is None:
                sweep_refusal = await asyncio.to_thread(s.jobs.sweep_submit_refusal, payload)
            if sweep_refusal is not None:
                return JSONResponse({"schema_version": SCHEMA_VERSION, **sweep_refusal}, status_code=400)

        # A malformed walk-forward (a sweep's checks, plus fold lengths that are
        # not whole bars from 1 up), one whose pack cannot be read, one whose
        # fold grid passes 64 trials, one whose window holds no fold or more
        # than eight, and one with a fold window over the locked holdout or the
        # declared bounds, is refused before a job exists, in fixed words. The
        # pack and the dataset are read off the event loop.
        if kind == JOB_KIND_RESEARCH_WALK_FORWARD:
            walk_forward_refusal = walk_forward_request_refusal(payload)
            if walk_forward_refusal is None:
                walk_forward_refusal = await asyncio.to_thread(s.jobs.walk_forward_submit_refusal, payload)
            if walk_forward_refusal is not None:
                return JSONResponse({"schema_version": SCHEMA_VERSION, **walk_forward_refusal}, status_code=400)

        # --- research.portfolio (M30.8) ---------------------------------------
        # A malformed portfolio (a field it does not take, no packs or more than
        # eight, a capital outside its range, a window that is not two whole
        # milliseconds in order, costs outside their ranges) is refused before a
        # job exists, and so is one whose packs cannot share one ledger: another
        # venue or quote asset, one market twice however it is spelled, another
        # timeframe, a venue outside the research whitelist, or series whose bars
        # differ inside the window. The revisions and datasets are read off the
        # event loop; every refusal is fixed words chosen by code.
        if kind == JOB_KIND_RESEARCH_PORTFOLIO:
            portfolio_refusal = portfolio_request_refusal(payload)
            if portfolio_refusal is None:
                portfolio_refusal = await asyncio.to_thread(s.jobs.portfolio_submit_refusal, payload)
            if portfolio_refusal is not None:
                return JSONResponse({"schema_version": SCHEMA_VERSION, **portfolio_refusal}, status_code=400)

        try:
            job = s.jobs.submit(kind=kind, correlation_id=correlation_id, request=payload)
        except QueueFull as qf:
            return JSONResponse(
                {"code": qf.code, "message": qf.message, "schema_version": SCHEMA_VERSION},
                status_code=429,
            )

        return JSONResponse(job.to_dict(), status_code=200)

    @app.get("/api/v1/jobs")
    async def list_jobs(request: Request) -> Response:
        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        rows = [job.to_dict() for job in s.jobs.list_jobs()]
        return JSONResponse({"schema_version": SCHEMA_VERSION, "jobs": rows}, status_code=200)

    @app.get("/api/v1/jobs/{job_id}")
    async def get_job(request: Request, job_id: str) -> Response:
        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        snap = s.jobs.get(job_id)
        if snap is None:
            return JSONResponse(
                {"code": JOB_ERROR_NOT_FOUND, "message": "job not found"},
                status_code=404,
            )
        return JSONResponse(snap.to_dict(), status_code=200)

    @app.post("/api/v1/jobs/{job_id}/cancel")
    async def cancel_job(request: Request, job_id: str) -> Response:
        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        try:
            await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            pass

        snap = s.jobs.cancel(job_id)
        if snap is None:
            return JSONResponse(
                {"code": JOB_ERROR_NOT_FOUND, "message": "job not found"},
                status_code=404,
            )
        return JSONResponse(snap.to_dict(), status_code=200)

    async def _fill_models(request: Request, s: _AppState, job_id: str) -> dict:
        if request.headers.get("X-Krellbot-Fill-Models") != "1":
            return {}
        return {"fill_models": await asyncio.to_thread(s.jobs.fill_models_for, job_id)}

    @app.get("/api/v1/jobs/{job_id}/result")
    async def get_job_result(request: Request, job_id: str) -> Response:
        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        snap = s.jobs.get(job_id)
        if snap is None:
            return JSONResponse(
                {"code": JOB_ERROR_NOT_FOUND, "message": "job not found"},
                status_code=404,
            )
        render = s.jobs.result_renderer_for(job_id)
        if render is None:
            # The job is known and not succeeded: running, cancelling,
            # cancelled, queued, or failed. Per the contract the result
            # route is unavailable in those states.
            return JSONResponse(
                {"code": JOB_ERROR_RESULT_UNAVAILABLE},
                status_code=404,
            )
        return render(await _fill_models(request, s, job_id), {"Cache-Control": "no-store"})

    @app.get("/api/v1/jobs/{job_id}/fills")
    async def get_job_fills(request: Request, job_id: str) -> Response:
        """Return a succeeded research job's simulated fills keyed by ``bar_ts``.

        Same session gate as the result route (``_gate_get``). The fills
        come from the job's side-car, never from the stored
        ``{legacy_receipt, trace}`` result, which stays unchanged. Each leg
        is ``{side, price, qty, fee, is_stop}`` with exact decimal strings.
        They are backtest fills, not venue fills. A run that recorded no
        fills is 404 ``fills_unavailable``; nothing is reconstructed here.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        snap = s.jobs.get(job_id)
        if snap is None:
            return JSONResponse(
                {"code": JOB_ERROR_NOT_FOUND, "message": "job not found"},
                status_code=404,
            )
        if snap.state != "succeeded":
            return JSONResponse({"code": JOB_ERROR_RESULT_UNAVAILABLE}, status_code=404)
        fills = s.jobs.fills_for(job_id)
        if fills is None:
            return JSONResponse(
                {"code": JOB_ERROR_FILLS_UNAVAILABLE, "message": "this run has no recorded fills"},
                status_code=404,
            )
        return JSONResponse(
            {"schema_version": SCHEMA_VERSION, "job_id": job_id, "fills": fills},
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/jobs/{job_id}/costs")
    async def get_job_costs(request: Request, job_id: str) -> Response:
        """Serve a succeeded research job's cost assumptions side-car.

        Same session gate as the result route; the stored result and the
        receipt are untouched. A job without a side-car (not succeeded, or
        run before costs were recorded) is 404 ``costs_unavailable``.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        snap = s.jobs.get(job_id)
        if snap is None:
            return JSONResponse(
                {"code": JOB_ERROR_NOT_FOUND, "message": "job not found"},
                status_code=404,
            )
        costs = s.jobs.costs_for(job_id)
        if costs is None:
            return JSONResponse({"code": JOB_ERROR_COSTS_UNAVAILABLE}, status_code=404)
        return JSONResponse(costs, status_code=200, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/jobs/{job_id}/run")
    async def get_job_run(request: Request, job_id: str) -> Response:
        """Serve a finished research job's run record and its variants-tried count.

        Same session gate as the result route (``_gate_get``); read-only. The
        record names the run id and the inputs it hashes; the stored
        ``{legacy_receipt, trace}`` result is untouched. A job that has not
        ended, or that was stored before run records were kept, is 404
        ``run_unavailable``.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        snap = s.jobs.get(job_id)
        if snap is None:
            return JSONResponse(
                {"code": JOB_ERROR_NOT_FOUND, "message": "job not found"},
                status_code=404,
            )
        run = s.jobs.run_for(job_id)
        if run is None:
            return JSONResponse({"code": JOB_ERROR_RUN_UNAVAILABLE}, status_code=404)
        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "job_id": job_id,
                "run": run["run"],
                "variants_tried": run["variants_tried"],
            },
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    # One per-bar equity read and render at a time: at the 1,000,000-row cap
    # each holds about 0.5 to 0.8 GB in a worker of the default thread pool.
    # Other equity reads wait for their turn on the event loop, in no worker;
    # no other route waits for it. A turn ends when its worker is done,
    # whether it answered or raised. The server does not cancel a request
    # whose client has gone, so an abandoned read still waits, takes its turn
    # and finishes. Only a cancelled request takes none: cancelled while it
    # waits, it never reads; cancelled while it reads, it keeps its turn until
    # its worker is done.
    equity_turn = asyncio.Semaphore(1)

    @app.get("/api/v1/jobs/{job_id}/equity")
    async def get_job_equity(request: Request, job_id: str) -> Response:
        """Serve a succeeded research.backtest's per-bar equity and buy-and-hold marks (ADR 0814).

        Same session gate as the result route (``_gate_get``); read-only. Each
        row is ``[bar_ts, equity, buy_and_hold, drawdown_pct]`` in trace order,
        with the UTC monthly returns beside them; the stored result and the
        receipt are untouched. These are backtest figures, not market
        performance. A run with no side-car is 404 ``equity_unavailable``; one
        whose side-car cannot be read or does not match the job, its run, its
        receipt or its bars is 404 ``equity_unreadable``. Neither names a path.
        One series is read and rendered at a time (``equity_turn``).
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        if s.jobs.get(job_id) is None:
            return JSONResponse(
                {"code": JOB_ERROR_NOT_FOUND, "message": "job not found"},
                status_code=404,
            )

        def read_and_render() -> Response:
            no_store = {"Cache-Control": "no-store"}
            series, code = s.jobs.equity_for(job_id)
            if series is None:
                unreadable = code == JOB_ERROR_EQUITY_UNREADABLE
                message = EQUITY_UNREADABLE_MESSAGE if unreadable else EQUITY_UNAVAILABLE_MESSAGE
                return JSONResponse({"code": code, "message": message}, status_code=404, headers=no_store)
            return JSONResponse(series, headers=no_store)

        def end_turn(done: asyncio.Future) -> None:
            equity_turn.release()
            # Mark a failure seen: the request may have been cancelled and no
            # longer await it, which would log "exception was never retrieved".
            if not done.cancelled():
                done.exception()

        await equity_turn.acquire()
        try:
            work = asyncio.ensure_future(asyncio.to_thread(read_and_render))
        except BaseException:
            equity_turn.release()
            raise
        work.add_done_callback(end_turn)
        # Shielded: a request cancelled while its read runs keeps the turn until the worker is done.
        return await asyncio.shield(work)

    # One revision comparison at a time (V-09, ADR 0809), in a worker thread.
    # Another comparison asked for while one runs is refused at once and takes
    # no worker, so no comparison ever waits. The turn ends when the worker is
    # done, also for a request cancelled meanwhile. Comparisons read no per-bar
    # file and never take ``equity_turn``.
    comparison_turn = asyncio.Semaphore(1)

    @app.get("/api/v1/jobs/{job_id}/revision-comparison")
    async def get_revision_comparison(request: Request, job_id: str) -> Response:
        """Put the saved revisions of a result's strategy side by side on its conditions (V-09).

        Same session gate as the result route (``_gate_get``); read-only, and
        it starts no run. ``krellbot.api.revision_comparison`` decides the
        columns and the reasons the other revisions are left out. A result
        that cannot be compared is 409 ``comparison_unavailable`` with its
        ``reason``; a second comparison while one runs is 429
        ``comparison_busy``. These are backtest figures, not market
        performance, and nothing is ranked.
        """

        from krellbot.api.revision_comparison import compare

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        no_store = {"Cache-Control": "no-store"}
        if s.jobs.get(job_id) is None:
            return JSONResponse(
                {"code": JOB_ERROR_NOT_FOUND, "message": "job not found"}, status_code=404, headers=no_store
            )
        if comparison_turn.locked():
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": "comparison_busy",
                    "message": "Another comparison is still being worked out. Try again when it finishes.",
                },
                status_code=429,
                headers=no_store,
            )

        def compare_and_render() -> Response:
            body, reason = compare(s.home, s.jobs, job_id)
            if body is None:
                refusal = {
                    "schema_version": SCHEMA_VERSION,
                    "code": "comparison_unavailable",
                    "reason": reason,
                    "message": "This result cannot be compared with other saved revisions.",
                }
                return JSONResponse(refusal, status_code=409, headers=no_store)
            return JSONResponse(body, headers=no_store)

        def end_turn(done: asyncio.Future) -> None:
            comparison_turn.release()
            if not done.cancelled():
                done.exception()

        # Never waits: it was free just above, on this loop, with nothing awaited since.
        await comparison_turn.acquire()
        try:
            work = asyncio.ensure_future(asyncio.to_thread(compare_and_render))
        except BaseException:
            comparison_turn.release()
            raise
        work.add_done_callback(end_turn)
        # Shielded: a request cancelled while it compares keeps the turn until the worker is done.
        return await asyncio.shield(work)

    @app.get("/api/v1/jobs/{job_id}/analytics")
    async def get_job_analytics(request: Request, job_id: str) -> Response:
        """Serve a succeeded research job's trade list and risk metrics side-car.

        Same session gate as the result route (``_gate_get``); read-only. The
        side-car names the job's run id and the receipt it describes; the
        stored ``{legacy_receipt, trace}`` result and the receipt metrics are
        untouched. These are backtest figures, not market performance. A job
        without a side-car (not succeeded, or run before analytics were
        recorded) is 404 ``analytics_unavailable``.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        snap = s.jobs.get(job_id)
        if snap is None:
            return JSONResponse(
                {"code": JOB_ERROR_NOT_FOUND, "message": "job not found"},
                status_code=404,
            )
        analytics = s.jobs.analytics_for(job_id)
        if analytics is None:
            return JSONResponse(
                {"code": JOB_ERROR_ANALYTICS_UNAVAILABLE, "message": "this run has no recorded trades or risk metrics"},
                status_code=404,
            )
        return JSONResponse(analytics, status_code=200, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/jobs/{job_id}/statistics/{seed}")
    async def research_statistics(request: Request, job_id: str, seed: str) -> Response:
        from krellbot.api.research_statistics import study

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        if not re.fullmatch(r"[0-9]{1,10}", seed) or int(seed) >= 2**32:
            return JSONResponse({"code": "invalid_statistics_seed"}, status_code=400)
        report = await asyncio.to_thread(study, s.jobs, job_id, int(seed))
        if report is None:
            return JSONResponse({"code": "statistics_unavailable"}, status_code=404)
        return JSONResponse(report, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/jobs/{job_id}/coverage")
    async def get_job_coverage(request: Request, job_id: str) -> Response:
        """Serve the coverage manifest of a finished research job's scored window.

        Same session gate as the result route (``_gate_get``); read-only.
        Coverage describes the data, not the result: a failed or cancelled
        run that resolved its window keeps it. The stored ``{legacy_receipt,
        trace}`` result is untouched. A job that has not ended, never
        resolved its window, or was stored before coverage was kept is 404
        ``coverage_unavailable``.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        snap = s.jobs.get(job_id)
        if snap is None:
            return JSONResponse(
                {"code": JOB_ERROR_NOT_FOUND, "message": "job not found"},
                status_code=404,
            )
        coverage = s.jobs.coverage_for(job_id)
        if coverage is None:
            return JSONResponse({"code": JOB_ERROR_COVERAGE_UNAVAILABLE}, status_code=404)
        return JSONResponse(
            {"schema_version": SCHEMA_VERSION, "job_id": job_id, "coverage": coverage},
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    # --- M31.7: fetch public candle history (a data job) ----------------------
    # Decision 19: a web job the user starts, limited to the public candle
    # hosts the scheduled tick already contacts (kraken, coinbase) and
    # disclosed in docs/telemetry.md. No CLI command. The job layer and the
    # fetch live in api/jobs.py (``data.fetch_history``) and
    # application/history_fetch.py.

    def _history_refusal(code: str, message: str) -> JSONResponse:
        return JSONResponse({"schema_version": SCHEMA_VERSION, "code": code, "message": message}, status_code=400)

    @app.post("/api/v1/data/jobs")
    async def data_jobs(request: Request) -> Response:
        """Start a data.fetch_history job: one bounded window of public closed candles.

        Behind the state-change gate (session, CSRF, loopback origin). A body
        that is not a JSON object, a kind other than ``data.fetch_history``,
        a venue the tick does not fetch or research does not take, a symbol
        or timeframe it cannot serve, or an unbounded or absurd window is a
        400 in the house shape, in fixed words, before a job exists: nothing
        is fetched. The job stores only the validated fields.
        """

        from krellbot.api import jobs as kb_jobs
        from krellbot.application import history_fetch

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            payload = None
        if not isinstance(payload, dict):
            return _history_refusal(history_fetch.CODE_INVALID_REQUEST, history_fetch.INVALID_REQUEST_MESSAGE)
        kind = payload.get("kind", kb_jobs.JOB_KIND_DATA_FETCH_HISTORY)
        if not isinstance(kind, str):
            return _history_refusal(history_fetch.CODE_INVALID_REQUEST, history_fetch.INVALID_REQUEST_MESSAGE)
        if kind not in kb_jobs.DATA_JOB_KINDS:
            return _history_refusal(JOB_ERROR_UNSUPPORTED_KIND, kb_jobs.DATA_UNSUPPORTED_KIND_MESSAGE)
        fetch, refusal = history_fetch.parse_history_request(payload, now=history_fetch.now_ms())
        if refusal is not None or fetch is None:
            refusal = refusal or {
                "code": history_fetch.CODE_INVALID_REQUEST,
                "message": history_fetch.INVALID_REQUEST_MESSAGE,
            }
            return _history_refusal(refusal["code"], refusal["message"])
        correlation_id = payload.get("correlation_id")
        try:
            job = s.jobs.submit(
                kind=kind,
                correlation_id=correlation_id if isinstance(correlation_id, str) else "",
                request=fetch.to_payload(),
            )
        except QueueFull as qf:
            return JSONResponse(
                {"code": qf.code, "message": qf.message, "schema_version": SCHEMA_VERSION},
                status_code=429,
            )
        return JSONResponse(job.to_dict(), status_code=200)

    @app.get("/api/v1/jobs/{job_id}/dataset")
    async def get_job_dataset(request: Request, job_id: str) -> Response:
        """Serve the dataset a succeeded data.fetch_history job stored, read-only.

        Same session gate as the result route (``_gate_get``). Names the
        ``dataset_id``, the content-addressed CSV ``datasets.json`` maps it
        to, the market, the public host it came from and the stored row
        count; the coverage is at ``/coverage``. An unknown job is 404
        ``not_found``; any other job, or a dataset no longer on record, is
        404 ``dataset_unavailable``.
        """

        from krellbot.api import jobs as kb_jobs

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        if s.jobs.get(job_id) is None:
            return JSONResponse({"code": JOB_ERROR_NOT_FOUND, "message": "job not found"}, status_code=404)
        dataset = await asyncio.to_thread(s.jobs.dataset_for, job_id)
        if dataset is None:
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": kb_jobs.JOB_ERROR_DATASET_UNAVAILABLE,
                    "message": kb_jobs.DATASET_UNAVAILABLE_MESSAGE,
                },
                status_code=404,
            )
        return JSONResponse(
            {"schema_version": SCHEMA_VERSION, "job_id": job_id, **dataset},
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    # --- end M31.7 -----------------------------------------------------------

    @app.get("/api/v1/jobs/{job_id}/batch")
    async def get_job_batch(request: Request, job_id: str) -> Response:
        """Serve a research.batch job's members, read-only.

        Same session gate as the result route (``_gate_get``). Every member
        is listed, ``ok`` with its receipt, ``refused`` with its code, or
        ``not_run``, each with its run record and coverage when its run
        resolved them; ``state`` is the job's own state now. The batch file
        names no path, and refusals carry fixed words chosen by code. These
        are backtest figures, never market performance. An unknown job is
        404 ``not_found``, a job of another kind 404 ``not_a_batch``.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        snap = s.jobs.get(job_id)
        if snap is None:
            return JSONResponse(
                {"code": JOB_ERROR_NOT_FOUND, "message": "job not found"},
                status_code=404,
            )
        if snap.kind != JOB_KIND_RESEARCH_BATCH:
            return JSONResponse({"code": JOB_ERROR_NOT_A_BATCH, "message": NOT_A_BATCH_MESSAGE}, status_code=404)
        batch = s.jobs.batch_for(snap.id)
        if batch is None:
            return JSONResponse(
                {"code": JOB_ERROR_BATCH_UNAVAILABLE, "message": BATCH_UNAVAILABLE_MESSAGE},
                status_code=404,
            )
        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "job_id": snap.id,
                "state": batch["state"],
                "batch": batch["batch"],
                **await _fill_models(request, s, snap.id),
            },
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/jobs/{job_id}/sweep")
    async def get_job_sweep(request: Request, job_id: str) -> Response:
        """Serve a research.sweep job's trials, read-only.

        Same session gate as the result route (``_gate_get``). Every trial is
        listed in run order, ``succeeded`` with its receipt metrics,
        ``failed`` with its code or ``cancelled``, each with its run record and
        label; then the total trial count beside the best trial, the trials
        one declared step away from the best on each parameter, the best
        parameters under each cost scenario, the holdout scored once for the
        best trial (or why not), and the trial ledger's records. ``state`` is
        the job's own state now. Nothing here names a path, and refusals
        carry fixed words chosen by code. These are backtest figures,
        simulated, never market performance. An unknown job is 404
        ``not_found``, a job of another kind 404 ``not_a_sweep``.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        snap = s.jobs.get(job_id)
        if snap is None:
            return JSONResponse(
                {"code": JOB_ERROR_NOT_FOUND, "message": "job not found"},
                status_code=404,
            )
        if snap.kind != JOB_KIND_RESEARCH_SWEEP:
            return JSONResponse({"code": JOB_ERROR_NOT_A_SWEEP, "message": NOT_A_SWEEP_MESSAGE}, status_code=404)
        sweep = await asyncio.to_thread(s.jobs.sweep_for, snap.id)
        if sweep is None:
            return JSONResponse(
                {"code": JOB_ERROR_SWEEP_UNAVAILABLE, "message": SWEEP_UNAVAILABLE_MESSAGE},
                status_code=404,
            )
        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "job_id": snap.id,
                "state": sweep["state"],
                "sweep": sweep["sweep"],
                **await _fill_models(request, s, snap.id),
            },
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/jobs/{job_id}/walk-forward")
    async def get_job_walk_forward(request: Request, job_id: str) -> Response:
        """Serve a research.walk_forward job's folds, read-only.

        Same session gate as the result route (``_gate_get``). Every fold is
        listed in order with its in-sample and out-of-sample windows, the
        variant its in-sample sweep chose, that variant's in-sample metrics,
        its walk-forward out-of-sample run (simulated, labelled, never a
        holdout confirmation), the gap between them and the fold's whole
        in-sample sweep; then the aggregate over every fold and the trial
        ledger. ``state`` is the job's own state now. Nothing here names a
        path, refusals carry fixed words chosen by code, and the gap and
        aggregate are exact decimal text. These are backtest figures,
        simulated, never market performance. An unknown job is 404
        ``not_found``, a job of another kind 404 ``not_a_walk_forward``.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        snap = s.jobs.get(job_id)
        if snap is None:
            return JSONResponse(
                {"code": JOB_ERROR_NOT_FOUND, "message": "job not found"},
                status_code=404,
            )
        if snap.kind != JOB_KIND_RESEARCH_WALK_FORWARD:
            return JSONResponse(
                {"code": JOB_ERROR_NOT_A_WALK_FORWARD, "message": NOT_A_WALK_FORWARD_MESSAGE}, status_code=404
            )
        walk_forward = await asyncio.to_thread(s.jobs.walk_forward_for, snap.id)
        if walk_forward is None:
            return JSONResponse(
                {"code": JOB_ERROR_WALK_FORWARD_UNAVAILABLE, "message": WALK_FORWARD_UNAVAILABLE_MESSAGE},
                status_code=404,
            )
        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "job_id": snap.id,
                "state": walk_forward["state"],
                "walk_forward": walk_forward["walk_forward"],
                **await _fill_models(request, s, snap.id),
            },
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    # --- research.portfolio (M30.8) -------------------------------------------

    @app.get("/api/v1/jobs/{job_id}/portfolio")
    async def get_job_portfolio(request: Request, job_id: str) -> Response:
        """Serve a research.portfolio job's shared-capital result, read-only.

        Same session gate as the result route (``_gate_get``). The body names
        the declared order (each pack's revision, what it resolved to and the
        bytes it read), the run id over that order, the starting capital,
        costs, window and engine version, and, once the job succeeded, every
        pack's attempts, fills and ``insufficient_cash`` refusals, the equity
        line in brief (lowest and highest close) and the return against total
        starting capital, all exact plain decimal text. The per-bar equity
        curve stays in the side-car and is not served; each pack's attempts,
        fills and refusals are cut to their first ``list_cap`` entries, and
        ``pack_counts`` and ``refusal_count`` count them all. ``state`` is the job's own state now and ``label`` its
        run label (development). Nothing here names a path, and refusals
        carry fixed words chosen by code. These are backtest figures,
        simulated, never market performance. An unknown job is 404
        ``not_found``, a job of another kind 404 ``not_a_portfolio``.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        snap = s.jobs.get(job_id)
        if snap is None:
            return JSONResponse(
                {"code": JOB_ERROR_NOT_FOUND, "message": "job not found"},
                status_code=404,
            )
        if snap.kind != JOB_KIND_RESEARCH_PORTFOLIO:
            return JSONResponse(
                {"code": JOB_ERROR_NOT_A_PORTFOLIO, "message": NOT_A_PORTFOLIO_MESSAGE}, status_code=404
            )
        portfolio = await asyncio.to_thread(s.jobs.portfolio_for, snap.id)
        if portfolio is None:
            return JSONResponse(
                {"code": JOB_ERROR_PORTFOLIO_UNAVAILABLE, "message": PORTFOLIO_UNAVAILABLE_MESSAGE},
                status_code=404,
            )
        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "job_id": snap.id,
                "state": portfolio["state"],
                "label": portfolio["label"],
                "portfolio": portfolio["portfolio"],
                **await _fill_models(request, s, snap.id),
            },
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/jobs/{job_id}/label")
    async def get_job_label(request: Request, job_id: str) -> Response:
        """Serve whether a finished research job is development or a recorded confirmation.

        Same session gate as the run route (``_gate_get``); read-only. The
        label is derived from the job's stored run record on every read
        (``research.run_label``) and never written: the run record, its
        ``run_id`` and the stored result are untouched. A research.batch job
        also lists each member's label; a research.sweep job reads its holdout
        run's label, or ``development`` when it made no holdout run. An
        unknown job is 404 ``not_found``;
        one that has not ended, or was stored before run records were kept,
        is 404 ``label_unavailable``.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        snap = s.jobs.get(job_id)
        if snap is None:
            return JSONResponse(
                {"code": JOB_ERROR_NOT_FOUND, "message": "job not found"},
                status_code=404,
            )
        labelled = s.jobs.label_for(snap.id)
        if labelled is None:
            return JSONResponse(
                {"code": JOB_ERROR_LABEL_UNAVAILABLE, "message": LABEL_UNAVAILABLE_MESSAGE},
                status_code=404,
            )
        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "job_id": snap.id,
                "label": labelled["label"],
                "members": labelled["members"],
            },
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/research/holdout-locks/{strategy_id}")
    async def get_holdout_locks(request: Request, strategy_id: str) -> Response:
        """Serve a strategy's locked holdouts and every reveal of them, read-only.

        Same session gate as the job read routes (``_gate_get``). One lock per
        venue, pair and timeframe, with its reveal count and each reveal (when,
        who, which job and run). No lock carries a score: a confirmation run's
        backtest result is read from its own job. A strategy with no lock is
        an empty list; a lock file that cannot be read, or was changed outside
        Krellbot, is 409 ``holdout_locks_unreadable``.

        Each confirmation job's own record keeps its reveal count too. Each
        lock names the highest such count (``job_record_reveal_count``);
        ``missing_locks`` lists markets whose jobs recorded reveals but that
        have no lock, and ``reveals_missing`` is true when the lock file shows
        fewer reveals than the job records. That shows a cut reveal, or a
        lost lock of a market that had a confirmation run; it refuses no run.
        A lock that was never revealed has no copy on the jobs, so its loss
        does not show here. The 409 message is fixed text: never a path,
        never the exception's.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        if _STRATEGY_ID.fullmatch(strategy_id) is None:
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": "invalid_strategy_id",
                    "message": "strategy id must be a pack id: lowercase letters, digits and '-'",
                },
                status_code=400,
            )
        # The job records first, then the lock file: a confirmation job writes
        # its reveal before its record, so every reveal these records count is
        # already in the file, and a job that ends between the two reads
        # cannot show as a lost reveal.
        on_jobs = s.jobs.recorded_holdout_reveals(strategy_id)
        try:
            locks = await asyncio.to_thread(holdout_locks_for_strategy, s.home, strategy_id)
        except HoldoutLocksUnreadable:
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": CODE_HOLDOUT_LOCKS_UNREADABLE,
                    "message": HOLDOUT_LOCKS_UNREADABLE_MESSAGE,
                },
                status_code=409,
                headers={"Cache-Control": "no-store"},
            )
        rows = []
        for lock in locks:
            recorded = on_jobs.pop((lock.key.venue, lock.key.pair, lock.key.tf), 0)
            rows.append({**lock.to_dict(), "reveal_count": lock.reveal_count, "job_record_reveal_count": recorded})
        missing = [
            {"venue": venue, "pair": pair, "tf": tf, "job_record_reveal_count": count}
            for (venue, pair, tf), count in sorted(on_jobs.items())
        ]
        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "strategy_id": strategy_id,
                "locks": rows,
                "missing_locks": missing,
                "reveals_missing": bool(missing)
                or any(row["job_record_reveal_count"] > row["reveal_count"] for row in rows),
            },
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/events")
    async def events(request: Request) -> Response:
        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        buffer = s.jobs.event_buffer()
        last_event_id_raw = request.headers.get("Last-Event-ID") or None
        last_event_id: int | None
        if last_event_id_raw is None:
            last_event_id = None
        else:
            try:
                last_event_id = int(last_event_id_raw)
            except (TypeError, ValueError):
                return JSONResponse({"detail": "bad last event id"}, status_code=400)

        gap = last_event_id is not None and buffer.is_gap(last_event_id)
        to_replay = [] if gap else buffer.replay(last_event_id)

        async def _emit():
            if gap:
                yield _format_resync_marker(str(last_event_id))
                return
            for event in to_replay:
                yield _format_sse(
                    event_id=event.event_id,
                    event_name=event.kind,
                    data_payload=event.to_dict(),
                )

        headers = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
        return StreamingResponse(_emit(), media_type="text/event-stream", headers=headers)

    @app.get("/api/v1/operations/entry-freeze/committed")
    def entry_freeze_committed(request: Request) -> Response:
        import sqlite3

        from krellbot.application.freeze_report import committed
        from krellbot.storage.database import StoreError

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        try:
            summary = committed(s.home)
        except live_gate.EntryFrozen:
            return JSONResponse({"code": "freeze_changed"}, status_code=409)
        except (OSError, ValueError, ArithmeticError, TypeError, KeyError, AttributeError, sqlite3.Error, StoreError):
            return JSONResponse({"code": "freeze_report_unavailable"}, status_code=503)
        return JSONResponse(summary, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/operations/entry-freeze")
    def entry_freeze(request: Request) -> Response:
        """Report the local freeze without disclosing the operator's private reason."""
        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        snapshot = live_gate.freeze_state(s.home)
        return JSONResponse(
            {"schema_version": "1", "generation": snapshot.generation, "engaged": snapshot.engaged},
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/operations")
    async def operations(request: Request) -> Response:
        """Return the closed-shape operations view (M3-GUI).

        Same session gate as ``GET /api/v1/paper/status`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF
        required. The body aggregates ``live_gate.live_status`` (with the
        app's actual ``env`` so ``KRELLBOT_ENABLE_LIVE`` is honored), the
        per-deployment projection (mode verbatim, promotion refusal code),
        and the deduped, severity-sorted alert list. No ``cap``,
        ``stop``, ``starting_cash``, ``owned_qty``, ``pack_path``,
        ``pack_sha256``, balance, or key material appears in the body.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        now = _now_seconds()
        body = operations_view_app.operations_view(s.home, now=now)
        # Opt-in alert notifications (desktop/email). Separate from telemetry.
        # FakeNotifier is injected by tests; production builds the default.
        # Each occurrence notifies once; a notifier failure is recorded for
        # GET /api/v1/notifications/delivery and never fails this read.
        from krellbot import notifications as kb_notifications

        await asyncio.to_thread(
            kb_notifications.maybe_notify,
            s.home,
            body.get("alerts") or [],
            notifier=s.alert_notifier,
            now=now,
        )
        return JSONResponse(body, status_code=200)

    @app.get("/api/v1/notifications")
    async def notifications_settings_get(request: Request) -> Response:
        """Return closed-shape notification settings (M9.4).

        Same session gate as ``GET /api/v1/operations`` (``_gate_get``).
        The body never carries an SMTP password or any secret — password
        is supplied only via ``KRELLBOT_SMTP_PASSWORD`` at send time.
        Telemetry remains a separate opt-in.
        """

        from krellbot import notifications as kb_notifications

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        body = kb_notifications.get_settings(s.home)
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/notifications/delivery")
    async def notifications_delivery_get(request: Request) -> Response:
        """Return each channel's real delivery record (M28.1).

        Same session gate as ``GET /api/v1/notifications`` (``_gate_get``).
        Per channel: enabled, last successful send, occurrences still
        waiting, and the last failure as a fixed code and message. Never
        carries exception text, an SMTP password or any other secret.
        """

        from krellbot import notifications as kb_notifications

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        body = kb_notifications.delivery_status(s.home)
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    @app.put("/api/v1/notifications")
    async def notifications_settings_put(request: Request) -> Response:
        """Update opt-in desktop/email notification settings (M9.4).

        Same state-change gate as ``POST /api/v1/commands``. Rejects any
        attempt to persist an SMTP password in settings.
        """

        from krellbot import notifications as kb_notifications

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"detail": "invalid body"}, status_code=400)

        try:
            body = kb_notifications.update_settings(s.home, payload)
        except kb_notifications.SettingsConflict:
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": "settings_conflict",
                    "ok": False,
                    "message": "Settings changed or are busy. Refresh and review your selections before saving.",
                },
                status_code=409,
            )
        except ValueError:
            # Fixed copy only — do not echo exception text (CodeQL py/stack-trace-exposure).
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": "bad_input",
                    "ok": False,
                    "message": "email password must come from KRELLBOT_SMTP_PASSWORD, not settings",
                },
                status_code=400,
            )
        except TypeError:
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": "bad_input",
                    "ok": False,
                    "message": "invalid notification settings",
                },
                status_code=400,
            )
        return JSONResponse(
            {**body, "ok": True, "code": "notifications_updated"},
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/referral")
    async def referral_status_get(request: Request) -> Response:
        """Return disclosed referral / fee-share status and local receipts (M23.1).

        Same session gate as ``GET /api/v1/notifications`` (``_gate_get``).
        Copy matches product-direction earn rule (1). Never carries
        exchange credentials or license keys.
        """

        from krellbot import referral as kb_referral

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        body = kb_referral.status(s.home)
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    @app.post("/api/v1/referral/attribute")
    async def referral_attribute_post(request: Request) -> Response:
        """Record local referral receipt and post to the server seam (M23.1).

        Same state-change gate as ``POST /api/v1/commands``. Accepts
        ``kind`` of ``exchange_signup`` or ``pack_purchase``. Tests inject
        ``referral_transport`` on app state so CI never egresses.
        """

        from krellbot import referral as kb_referral

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"detail": "invalid body"}, status_code=400)

        kind = payload.get("kind", "")
        if not isinstance(kind, str):
            kind = ""
        venue = payload.get("venue", "")
        if not isinstance(venue, str):
            venue = ""
        pack_id = payload.get("pack_id", "")
        if not isinstance(pack_id, str):
            pack_id = ""

        # Explicit Settings/Packs attribution: use injected fake in tests,
        # otherwise the real HTTPS seam. Redeem side-effects stay local-only
        # unless a transport was injected (see activation redeem below).
        transport = s.referral_transport
        if transport is None:
            transport = kb_referral.UrllibTransport()
        outcome = kb_referral.attribute(
            s.home,
            kind=kind,
            venue=venue,
            pack_id=pack_id,
            transport=transport,
            now=_app_now(s),
        )
        status_code = 200 if outcome.ok else 400
        return JSONResponse(
            kb_referral.outcome_dict(outcome),
            status_code=status_code,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/telemetry")
    async def telemetry_settings_get(request: Request) -> Response:
        """Return closed-shape telemetry consent (default off; M21.4).

        Same session gate as ``GET /api/v1/notifications``. Never returns
        keys, secrets, install_id value, or strategy source — only the
        opt-in flag and disclosed funnel event names.
        """

        from krellbot import telemetry as kb_telemetry

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        body = kb_telemetry.status(s.home)
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    @app.put("/api/v1/telemetry")
    async def telemetry_settings_put(request: Request) -> Response:
        """Update opt-in telemetry consent from the checkout UI (M21.4).

        Same state-change gate as other POSTs/PUTs. Body is
        ``{"enabled": true|false}``. Enabling is an explicit consent write;
        nothing is sent by this route itself.
        """

        from krellbot import telemetry as kb_telemetry

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        if not isinstance(payload, dict) or "enabled" not in payload:
            return JSONResponse({"detail": "enabled is required"}, status_code=400)

        body = kb_telemetry.set_enabled(s.home, bool(payload.get("enabled")))
        return JSONResponse(
            {**body, "ok": True, "code": "telemetry_updated"},
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/trust")
    async def trust_get(request: Request) -> Response:
        """Return the local trust snapshot + live-wizard honesty rails.

        Same session gate as ``GET /api/v1/operations`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF for
        the read. Presentation-only: never probes a venue, never reads
        exchange credentials, never asks for a license. While
        ``PAPER_ONLY_RELEASE`` is active, ``live_ready`` is always False
        even when a live grant file exists — paper-only release and live
        grant are distinct states.

        ``trust.bind`` stays the literal ``127.0.0.1``. ``bind_measured``
        is the local address this request arrived on, and
        ``remote_access`` says whether Tailscale Serve access is on.
        ``remote_scope`` is the stored tailnet scope (``read_only`` unless a
        loopback session stored ``full``); it sits beside ``remote_access``,
        whose two keys stay as they are.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        now = _now_seconds()
        snap = trust_snapshot(s.home)
        live = live_gate.live_status(s.home, now=now)
        auth = live_gate.authorization_state(s.home, now=now).to_dict()
        paper_only = live.get("release_policy") == "paper_only"
        body = {
            "schema_version": SCHEMA_VERSION,
            "trust": snap,
            "paper_only_release": bool(paper_only),
            "release_policy": live.get("release_policy"),
            "release_policy_code": live.get("release_policy_code"),
            # The release's own words: paper-only copy while the flag holds,
            # the live risk disclosure and the risk page once it is flipped.
            "release_policy_message": release_policy.paper_only_message(),
            # Distinct from paper-only: a grant file may exist and still
            # never make this surface claim the workstation is live-ready.
            "live_grant_active": bool(auth.get("active")),
            "live_grant": auth,
            "live_ready": False,
            "live_arm_ui_allowed": False,
            "trade_only_required": True,
            "license_required_for_exchange": False,
            "keys_leave_machine": False,
            "bind_measured": _measured_bind(request),
            "remote_access": _remote_access_view(tailnet_access),
            "remote_scope": read_remote_scope(s.home),
        }
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    @app.put("/api/v1/remote-access/scope")
    async def remote_scope_put(request: Request) -> Response:
        """Set what a Tailscale session may do (D14): ``read_only`` or ``full``.

        Same state-change gate as other PUTs (session cookie + CSRF +
        loopback Origin). Only a loopback session may change it: a server
        started with Tailscale access admits only tailnet sessions, so it
        refuses every write here with ``remote_scope_loopback_only``. Under
        ``read_only`` the Tailscale middleware refuses the write before it
        arrives. There is no CLI flag for this.
        """

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        if tailnet_access is not None:
            message = "Change remote access from a local session on this computer."
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": "remote_scope_loopback_only",
                    "ok": False,
                    "effect": "refused",
                    "message": message,
                    "detail": message,
                },
                status_code=403,
                headers={"Cache-Control": "no-store"},
            )

        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        scope = payload.get("scope") if isinstance(payload, dict) else None
        if scope not in REMOTE_SCOPES:
            return JSONResponse({"detail": "scope must be 'read_only' or 'full'"}, status_code=400)

        stored = write_remote_scope(s.home, scope)
        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "ok": True,
                "code": "remote_scope_updated",
                "remote_scope": stored,
            },
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/entitlements")
    async def entitlements_get(request: Request) -> Response:
        """Return what entitlements gate and what continues on lapse (M28.14).

        Same session gate as ``GET /api/v1/trust`` (``_gate_get``): session
        cookie + loopback Origin + loopback Host, no CSRF for the read.
        Read-only: reads both records through ``application.entitlements``
        (``license.read_cache``, ``license.entries_allowed``,
        ``catalog.requires_license_for`` and the SKU entitlements), never
        refreshes or writes either record, and names no price. The license
        cache and the SKU entitlement records are reported side by side
        because they are separate and can disagree.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        body = _entitlements_body(s.home, now=_app_now(s))
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/demo-fixture")
    async def demo_fixture_get(request: Request) -> Response:
        """Return opt-in demo/fixture seed status (M18.5).

        Same session gate as ``GET /api/v1/operations`` (``_gate_get``).
        Default fresh homes report enabled=false (empty/honest). Fixture
        metrics never claim live performance or soak proof.
        """

        from krellbot.application import demo_fixture_seed as kb_demo_fixture

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        body = kb_demo_fixture.get_status(s.home)
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    @app.post("/api/v1/demo-fixture/seed")
    async def demo_fixture_seed(request: Request) -> Response:
        """Opt-in enable the labeled demo/fixture seed (M18.5).

        Same state-change gate as ``POST /api/v1/commands``. Requires
        ``{"confirm": true}`` in the JSON body. Refuses to present
        fixture metrics as live or soak proof.
        """

        from krellbot.application import demo_fixture_seed as kb_demo_fixture

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        confirm = payload.get("confirm") is True
        body = kb_demo_fixture.seed(s.home, confirm=confirm)
        status = 200 if body.get("ok") else 400
        return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store"})

    @app.post("/api/v1/demo-fixture/clear")
    async def demo_fixture_clear(request: Request) -> Response:
        """Clear the demo/fixture seed; restore empty/honest home (M18.5).

        Same state-change gate as ``POST /api/v1/commands``.
        """

        from krellbot.application import demo_fixture_seed as kb_demo_fixture

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        body = kb_demo_fixture.clear(s.home)
        status = 200 if body.get("ok") else 500
        return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store"})

    @app.post("/api/v1/home/export")
    async def home_export(request: Request) -> Response:
        """Create a local home backup archive and return it as a download.

        Same state-change gate as ``POST /api/v1/commands`` (session +
        CSRF + loopback Origin/Host). Uses ``storage.home_backup.create``
        into a temporary path outside the data home so the archive never
        nests inside itself. Billing/store status is never consulted —
        export stays available when the store is down (product-direction).
        Secrets already excluded by ``home_backup`` stay off the wire.
        """

        import tempfile

        from krellbot.storage import home_backup

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        now = _app_now(s)
        filename = f"krellbot-home-{now}.tar.gz"
        try:
            with tempfile.TemporaryDirectory(prefix="krellbot-home-export-") as tmp:
                archive = Path(tmp) / filename
                home_backup.create(s.home, archive, now=now)
                payload = archive.read_bytes()
        except home_backup.BackupError as exc:
            code = getattr(exc, "code", "backup_refused")
            if not isinstance(code, str) or not code:
                code = "backup_refused"
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "ok": False,
                    "code": code,
                    "message": "home export refused",
                },
                status_code=400,
                headers={"Cache-Control": "no-store"},
            )
        except OSError:
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "ok": False,
                    "code": "export_failed",
                    "message": "home export failed",
                },
                status_code=500,
                headers={"Cache-Control": "no-store"},
            )

        return Response(
            content=payload,
            media_type="application/gzip",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Cache-Control": "no-store",
                "X-Krellbot-Home-Export": "1",
            },
        )

    @app.post("/api/v1/home/restore")
    async def home_restore(request: Request) -> Response:
        """Restore a home backup archive with honest restore fencing.

        Same state-change gate as ``POST /api/v1/home/export`` (session +
        CSRF + loopback Origin/Host). Body is the gzip archive bytes
        (``application/gzip`` or ``application/octet-stream``).

        Corrupt archives are refused and leave the live home untouched.
        A successful restore into an empty home engages the restore fence
        (entries paused / kill switch). While ``PAPER_ONLY_RELEASE`` is
        True the response never claims ``live_ready``. Non-empty homes
        are refused after archive validation so a good home is never
        destroyed by a restore attempt.
        """

        import tempfile

        from krellbot.storage import home_backup

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        payload = await request.body()
        if not payload:
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "ok": False,
                    "code": "bad_input",
                    "message": "home restore requires an archive body",
                    "live_ready": False,
                    "paper_only_release": bool(release_policy.PAPER_ONLY_RELEASE),
                    "fence_engaged": False,
                    "applied": False,
                },
                status_code=400,
                headers={"Cache-Control": "no-store"},
            )

        paper_only = bool(release_policy.PAPER_ONLY_RELEASE)

        def _honesty(
            *,
            fence_engaged: bool,
            kill_reason: str | None,
            applied: bool,
            code: str,
            message: str,
            ok: bool,
            status_code: int,
            extra: dict | None = None,
        ) -> JSONResponse:
            body: dict = {
                "schema_version": SCHEMA_VERSION,
                "ok": ok,
                "code": code,
                "message": message,
                "fence_engaged": fence_engaged,
                "kill_reason": kill_reason,
                "entries_paused": bool(fence_engaged),
                # Restore surface never claims live-ready (paper-only or fenced).
                "live_ready": False,
                "paper_only_release": paper_only,
                "applied": applied,
            }
            if extra:
                body.update(extra)
            return JSONResponse(
                body,
                status_code=status_code,
                headers={"Cache-Control": "no-store"},
            )

        def _home_empty(home: Path) -> bool:
            if not home.exists():
                return True
            if not home.is_dir():
                return False
            try:
                next(home.iterdir())
            except StopIteration:
                return True
            return False

        with tempfile.TemporaryDirectory(prefix="krellbot-home-restore-") as tmp:
            archive = Path(tmp) / "upload.tar.gz"
            archive.write_bytes(payload)

            # Validate (and preview fence) into an empty staging home first so
            # a corrupt archive never touches the live workstation home.
            preview = Path(tmp) / "preview-home"
            try:
                home_backup.restore(archive, preview)
            except home_backup.BackupError as exc:
                code = getattr(exc, "code", "archive_corrupt")
                if not isinstance(code, str) or not code:
                    code = "archive_corrupt"
                return _honesty(
                    fence_engaged=False,
                    kill_reason=None,
                    applied=False,
                    code=code,
                    message="home restore refused; workstation home untouched",
                    ok=False,
                    status_code=400,
                )
            except live_gate.EntryFrozen:
                return _honesty(
                    fence_engaged=False,
                    kill_reason=None,
                    applied=False,
                    code="restore_freeze_unavailable",
                    message=(
                        "Restore could not verify the entry freeze in the preview. "
                        "The workstation home is untouched. Check the backup before retrying."
                    ),
                    ok=False,
                    status_code=400,
                )
            except OSError:
                return _honesty(
                    fence_engaged=False,
                    kill_reason=None,
                    applied=False,
                    code="restore_failed",
                    message="home restore failed; workstation home untouched",
                    ok=False,
                    status_code=500,
                )

            preview_kill = live_gate.kill_state(preview)
            preview_reason = preview_kill.reason if preview_kill.engaged else None

            if not _home_empty(s.home):
                return _honesty(
                    fence_engaged=True,
                    kill_reason=preview_reason,
                    applied=False,
                    code="home_not_empty",
                    message=(
                        "archive validated; restore not applied because the "
                        "workstation home is not empty. Stop the workstation, "
                        "point KRELLBOT_HOME at an empty directory, then restore. "
                        "A successful restore engages the kill switch and pauses "
                        + (
                            "live entries; this paper-only release is never live-ready."
                            if paper_only
                            else "live entries, so the workstation is not live-ready until you release them."
                        )
                    ),
                    ok=False,
                    status_code=409,
                    extra={"validated": True},
                )

            try:
                home_backup.restore(archive, s.home)
            except home_backup.BackupError as exc:
                code = getattr(exc, "code", "archive_corrupt")
                if not isinstance(code, str) or not code:
                    code = "archive_corrupt"
                return _honesty(
                    fence_engaged=False,
                    kill_reason=None,
                    applied=False,
                    code=code,
                    message="home restore refused; workstation home untouched",
                    ok=False,
                    status_code=400,
                )
            except (OSError, live_gate.EntryFrozen):
                # The copy or the fence write may have completed before the
                # failure. Read the actual target, never the successful preview.
                kill = live_gate.kill_state(s.home)
                return _honesty(
                    fence_engaged=kill.engaged,
                    kill_reason="Entries held after an incomplete restore" if kill.engaged else None,
                    applied=False,
                    code="restore_failed",
                    message=(
                        "Restore did not finish. Files may already be in the workstation home. "
                        "Stop the workstation and keep that folder for inspection. "
                        "Retry with a separate empty home."
                    ),
                    ok=False,
                    status_code=500,
                )

        kill = live_gate.kill_state(s.home)
        return _honesty(
            fence_engaged=bool(kill.engaged),
            kill_reason=kill.reason if kill.engaged else None,
            applied=True,
            code="home_restored",
            message=(
                "home restored; restore fence engaged (entries paused / kill "
                "switch). This paper-only release is not live-ready."
                if paper_only
                else "home restored; restore fence engaged (entries paused / kill switch)."
            ),
            ok=True,
            status_code=200,
        )

    @app.get("/api/v1/operations/deployments")
    async def operations_deployment_history(request: Request) -> Response:
        """Return the closed-shape deployment history rows (read-only).

        Same session gate as ``GET /api/v1/operations`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF
        required for the read. Rows are projected from the append-only
        journal by ``operations_view_app.list_deployment_records`` and
        are capped at the 50 most recent. The body never carries
        ``cap``, ``stop``, ``starting_cash``, ``owned_qty``,
        ``pack_path``, ``pack_sha256``, balance, or key material.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        rows = operations_view_app.list_deployment_records(s.home)
        return JSONResponse(
            {"schema_version": SCHEMA_VERSION, "deployments": rows},
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/operations/deployments/{deployment_id}")
    async def operations_deployment_record(request: Request, deployment_id: str) -> Response:
        """Return one closed-shape deployment history row, or 404.

        Same session gate and same closed row shape as the list route.
        An unknown ``deployment_id`` is a 404 with a typed refusal code;
        there is no editing, starting, or promotion on this path.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        row = operations_view_app.get_deployment_record(s.home, deployment_id)
        if row is None:
            return JSONResponse(
                {"code": "deployment_not_found", "message": "deployment record not found"},
                status_code=404,
                headers={"Cache-Control": "no-store"},
            )
        return JSONResponse(row, status_code=200, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/operations/unresolved-orders")
    async def operations_unresolved_orders(request: Request) -> Response:
        """Return every order awaiting reconcile (read-only, M1.9).

        Same session gate as ``GET /api/v1/operations`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF
        required for the read. Each row carries ``client_order_id``,
        ``age_seconds``, and ``last_lookup_result``; a hold keeping back a
        fill of a stop the operator resolved adds ``held_fill``
        (``fill_id``, ``stop_order_id``, ``qty``), and a hold keeping back
        what a cancelled stop's record showed it executed adds
        ``held_stop`` (``stop_order_id``, ``order_ids``, ``qty``). An empty list is a
        successful 200 with ``orders: []``. The body never carries
        ``cap``, ``stop``, ``starting_cash``, ``owned_qty``,
        ``pack_path``, ``pack_sha256``, balance, or key material.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        from krellbot.execution.obligations import ObligationsUnavailable

        try:
            rows = operations_view_app.list_unresolved_orders(s.home, now=_now_seconds())
        except ObligationsUnavailable as exc:
            # Unknown is not empty: say so instead of showing a clean list.
            return JSONResponse(
                {"schema_version": SCHEMA_VERSION, "error": "obligations_unavailable", "code": exc.code},
                status_code=503,
                headers={"Cache-Control": "no-store"},
            )
        return JSONResponse(
            {"schema_version": SCHEMA_VERSION, "orders": rows},
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/operations/stop-cancel-holds")
    async def operations_stop_cancel_holds(request: Request) -> Response:
        """Return each armed run its stop cancel record holds (read-only, M46.K7).

        Same session gate as ``GET /api/v1/operations/unresolved-orders``
        (``_gate_get``). Each row carries ``venue``, ``pair``, ``mode`` and the
        stop ``order_ids`` the record names (none when it cannot be read).
        ``operations.settle_stop_cancel`` settles one from the venue's
        answer. The body never carries a path, a key or exception text; armed
        runs that cannot be read are a 503, never an empty list.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        try:
            holds = alerts_app.stop_cancel_holds(s.home)
        except (OSError, ValueError):
            return JSONResponse(
                {"schema_version": SCHEMA_VERSION, "error": "holds_unavailable"},
                status_code=503,
                headers={"Cache-Control": "no-store"},
            )
        return JSONResponse(
            {"schema_version": SCHEMA_VERSION, "holds": [hold.to_dict() for hold in holds]},
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/operations/live-authorization")
    async def operations_live_authorization_get(request: Request) -> Response:
        """Return the closed-shape live authorization snapshot (M1.10).

        Same session gate as ``GET /api/v1/operations`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF
        required for the read. While ``PAPER_ONLY_RELEASE`` is active the
        body still reports the paper-only policy so the Operations panel
        can stay visible, disabled, and explain why.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        now = _now_seconds()
        live = live_gate.live_status(s.home, now=now)
        body = {
            "schema_version": SCHEMA_VERSION,
            "authorization": live_gate.authorization_state(s.home, now=now).to_dict(),
            "release_policy": live.get("release_policy"),
            "release_policy_code": live.get("release_policy_code"),
            "release_policy_message": release_policy.paper_only_message(),
            "confirmation_required": live_gate.CONFIRMATION_TEXT,
        }
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    @app.post("/api/v1/operations/live-authorization")
    async def operations_live_authorization_grant(request: Request) -> Response:
        """Create a live authorization for one exact venue/pair with expiry.

        Same state-change gate as ``POST /api/v1/commands``
        (``_gate_state_change``): session cookie + CSRF + loopback Origin.
        Requires the typed confirmation text ``LIVE``. While
        ``PAPER_ONLY_RELEASE`` is active the grant is refused and no file
        is written.
        """

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"detail": "invalid body"}, status_code=400)

        venue = payload.get("venue")
        pair = payload.get("pair")
        expires_at = payload.get("expires_at")
        confirmation = payload.get("confirmation")
        if (
            not isinstance(venue, str)
            or not isinstance(pair, str)
            or not isinstance(expires_at, int)
            or not isinstance(confirmation, str)
        ):
            return JSONResponse({"detail": "invalid body"}, status_code=400)

        now = _now_seconds()
        result = await asyncio.to_thread(
            live_gate.grant_authorization,
            s.home,
            venue=venue,
            pair=pair,
            expires_at=expires_at,
            confirmation=confirmation,
            now=now,
        )
        auth = live_gate.authorization_state(s.home, now=now).to_dict()
        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "code": result.code,
                "ok": result.ok,
                "message": result.message,
                "effect": "changed" if result.ok else "refused",
                "authorization": auth,
            },
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.delete("/api/v1/operations/live-authorization")
    async def operations_live_authorization_revoke(request: Request) -> Response:
        """Revoke only the named venue and pair.

        Same state-change gate as ``POST /api/v1/commands``. While
        ``PAPER_ONLY_RELEASE`` is active revocation is refused so the
        panel stays disabled for the paper-only release.
        """

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        now = _now_seconds()
        try:
            payload = await request.json()
        except (ValueError, RecursionError):
            payload = None
        if not isinstance(payload, dict):
            payload = {}
        result = await asyncio.to_thread(
            live_gate.revoke_authorization, s.home, venue=payload.get("venue"), pair=payload.get("pair"), now=now
        )
        auth = live_gate.authorization_state(s.home, now=now).to_dict()
        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "code": result.code,
                "ok": result.ok,
                "message": result.message,
                "effect": "changed" if result.ok else "refused",
                "authorization": auth,
            },
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/operations/restored-home")
    async def operations_restored_home_get(request: Request) -> Response:
        """Show a restored home's live records beside what each venue reports now (M46.C10).

        Same session gate as ``GET /api/v1/operations`` (``_gate_get``).
        Read-only: the venue account the live tick uses is read, nothing is
        sent. ``venues`` is empty when no restore holds a venue.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        from krellbot.run import restored_home

        view = await asyncio.to_thread(restored_home.read_view, s.home, transport=s.keys_transport)
        return JSONResponse(
            {"schema_version": SCHEMA_VERSION, **view}, status_code=200, headers={"Cache-Control": "no-store"}
        )

    @app.post("/api/v1/operations/restored-home/confirm")
    async def operations_restored_home_confirm(request: Request) -> Response:
        """Confirm a restored home's venue account and records (M46.C10).

        Same state-change gate as ``POST /api/v1/commands``
        (``_gate_state_change``): session cookie + CSRF + loopback Origin.
        ``token`` names the comparison the person read; the venue is read
        again and must still agree. Clears the restore's entries pause on
        the venue's live arms; never releases the kill switch.
        """

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        venue = payload.get("venue")
        token = payload.get("token")
        if not isinstance(venue, str) or not isinstance(token, str):
            return JSONResponse({"detail": "invalid body"}, status_code=400)

        from krellbot.run import restored_home

        result = await asyncio.to_thread(
            restored_home.confirm_with_account, s.home, venue=venue, token=token, transport=s.keys_transport
        )
        return JSONResponse(
            {"schema_version": SCHEMA_VERSION, **result.to_dict()},
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/operations/live-guardrails")
    async def operations_live_guardrails_get(request: Request) -> Response:
        """Return active live guardrails for Deploy preflight (M20.3).

        Same session gate as ``GET /api/v1/operations`` (``_gate_get``).
        Optional ``venue`` (default ``kraken``) and ``revision_id`` query
        params; revision loads pack stop / max_account_pct. Read-only —
        does not journal. Use ``live.guardrails`` to journal refusals.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        venue_q = request.query_params.get("venue") or "kraken"
        revision_id = request.query_params.get("revision_id")
        if not isinstance(venue_q, str) or not venue_q.strip():
            return JSONResponse({"detail": "invalid body"}, status_code=400)

        pack_for_rails = None
        if revision_id:
            try:
                _trusted, pack_for_rails = _draft_service(s).pack_for_arm(revision_id)
            except RevisionChanged as exc:
                return JSONResponse(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "code": REVISION_CHANGED,
                        "ok": False,
                        "message": exc.message,
                    },
                    status_code=409,
                )
            except RevisionNotFound:
                return JSONResponse(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "code": "draft_not_found",
                        "ok": False,
                        "message": f"draft {revision_id} not found",
                    },
                    status_code=404,
                )
            except DraftNotRunnable:
                return JSONResponse(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "code": "draft_not_runnable",
                        "ok": False,
                        "message": f"draft {revision_id} is not runnable",
                    },
                    status_code=403,
                )

        snap = live_guardrails.snapshot(
            s.home,
            venue=venue_q,
            pack_data=pack_for_rails,
            now=_now_seconds(),
        )
        return JSONResponse(snap.to_dict(), status_code=200, headers={"Cache-Control": "no-store"})

    from krellbot.api import operations_status as _operations_status

    _operations_status.register(app)

    @app.get("/api/v1/scheduler")
    async def scheduler_status_get(request: Request) -> Response:
        """Return closed-shape scheduler status (M2.7).

        Same session gate as ``GET /api/v1/operations`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF.
        Body keys: ``installed``, ``enabled``, ``last_error``; a container
        scheduler adds ``kind`` and ``container``
        (``supervise.effective_scheduler_status``).
        """

        from krellbot.service import supervise as kb_supervise

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        body = kb_supervise.effective_scheduler_status(
            s.home,
            write_root=_scheduler_write_root(s),
            supervisor=_scheduler_supervisor(s),
            now=_app_now(s),
        )
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/diagnostics/report")
    async def diagnostic_report(request: Request) -> Response:
        """Return an allowlisted local paper diagnostic report."""
        import platform
        import re

        from krellbot import release_channel
        from krellbot.data.instruments import (
            METADATA_INVALID,
            METADATA_STALE,
            METADATA_SYMBOL_MISMATCH,
            METADATA_UNAVAILABLE,
            MINIMUM_NOT_MET,
        )
        from krellbot.service import supervise as kb_supervise

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        try:
            scheduler = await asyncio.to_thread(
                kb_supervise.effective_scheduler_status,
                s.home,
                write_root=_scheduler_write_root(s),
                supervisor=_scheduler_supervisor(s),
                now=_app_now(s),
            )
            scheduler_view = {
                "installed": bool(scheduler["installed"]),
                "enabled": bool(scheduler["enabled"]),
                "has_error": bool(scheduler.get("last_error")),
            }
            if scheduler.get("kind") == "container":
                scheduler_view["kind"] = "container"
        except Exception:  # noqa: BLE001 — diagnostics must survive an unavailable scheduler.
            scheduler_view = None

        allowed_codes = {
            METADATA_INVALID,
            METADATA_STALE,
            METADATA_SYMBOL_MISMATCH,
            METADATA_UNAVAILABLE,
            MINIMUM_NOT_MET,
        }
        from krellbot import secrets as kb_secrets

        events = []
        for record in _read_journal_records(s.home):
            venue = record.get("venue")
            if record.get("kind") != "tick" or not isinstance(venue, str) or venue not in kb_secrets.VENUES:
                continue
            detail = record.get("detail")
            if not isinstance(detail, dict) or detail.get("mode") != "paper":
                continue
            pair = detail.get("pair")
            ts = record.get("ts")
            if not isinstance(pair, str) or re.fullmatch(r"[A-Z0-9-]{3,24}", pair) is None:
                continue
            if type(ts) is not int or ts < 0:
                continue
            code = _tick_refusal_code(record)
            reason = detail.get("reason")
            if detail.get("ensure_stop_failed") is True:
                classification = "stop_repair_failed"
            elif detail.get("kill_switch") is True:
                classification = "kill_switch"
            elif code:
                classification = "refused"
            elif reason in ("fetch_error", "check_incomplete", "no_candles"):
                classification = reason
            elif detail.get("entries_paused") is True:
                classification = "paused"
            elif detail.get("entries_blocked") is True:
                classification = "entries_blocked"
            elif reason in ("flat", "entry", "exit", "warmup"):
                classification = reason
            else:
                classification = "other"
            events.append(
                {
                    "ts": ts,
                    "venue": venue,
                    "pair": pair,
                    "source": "journal",
                    "classification": classification,
                    "refusal_code": code if code in allowed_codes else ("other" if code else None),
                }
            )
        events.sort(key=lambda event: event["ts"])
        os_name = platform.system()
        version_info = release_channel.version_payload()
        source_commit = version_info.pop("source_commit", None)
        body = {
            "schema_version": SCHEMA_VERSION,
            "build": {**version_info, "commit": source_commit},
            "os": os_name if os_name in {"Linux", "Darwin", "Windows"} else "other",
            "scheduler": scheduler_view,
            "events": events[-100:],
            "reproduction_steps": "",
        }
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/diagnostics/operations")
    async def diagnostic_operations(request: Request) -> Response:
        """Return the allowlisted Operations section of a diagnostic report (M28.15).

        Same session gate as ``GET /api/v1/diagnostics/report``
        (``_gate_get``). Served on its own route so the report's six keys
        stay unchanged; the web app offers it as a separate, optional
        download. Read-only: it never acknowledges or notifies an alert.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        body = await asyncio.to_thread(_diagnostic_operations_section, s.home, now=_now_seconds())
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    @app.post("/api/v1/scheduler/install")
    async def scheduler_install(request: Request) -> Response:
        """Install OS scheduler unit files via existing service renderers.

        Same state-change gate as ``POST /api/v1/commands``
        (``_gate_state_change``): session cookie + CSRF + loopback Origin.
        Already-installed units are reported as success without rewrite.
        """

        from krellbot.service import supervise as kb_supervise

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        executable = _scheduler_executable(s)
        root = _scheduler_write_root(s)
        supervisor = _scheduler_supervisor(s)
        if executable is None:
            body = kb_supervise.scheduler_status(s.home, write_root=root, supervisor=supervisor)
            body["last_error"] = (
                "Krellbot's launcher is missing or cannot run. Reinstall Krellbot or run uv sync in the source folder, "
                "then restart the workstation and try again."
            )
        else:
            body = kb_supervise.install_scheduler(s.home, write_root=root, supervisor=supervisor, executable=executable)
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    @app.post("/api/v1/scheduler/enable")
    async def scheduler_enable(request: Request) -> Response:
        """Enable the installed scheduler unit via the platform supervisor.

        Same state-change gate as ``POST /api/v1/commands``. Platform
        calls go through ``s.scheduler_supervisor`` (fake in tests).
        """

        from krellbot.service import supervise as kb_supervise

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        body = kb_supervise.enable_scheduler(
            s.home,
            write_root=_scheduler_write_root(s),
            supervisor=_scheduler_supervisor(s),
        )
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    @app.post("/api/v1/paper/tradingview/preview")
    async def tradingview_paper_preview(request: Request) -> Response:
        """Validate an alert supplied by the local operator without executing it."""
        from krellbot.application.tradingview import MAX_ALERT_BYTES, preview_alert

        denied = _gate_state_change(request, _state(request.app))
        if denied is not None:
            return denied
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_ALERT_BYTES:
                return JSONResponse(
                    {"schema_version": SCHEMA_VERSION, "ok": False, "code": "alert_too_large"},
                    status_code=413,
                )
            body.extend(chunk)
        try:
            alert = preview_alert(bytes(body))
        except ValueError as exc:
            return JSONResponse(
                {"schema_version": SCHEMA_VERSION, "ok": False, "code": "invalid_alert", "message": str(exc)},
                status_code=400,
            )
        return JSONResponse(
            {"schema_version": SCHEMA_VERSION, "ok": True, "code": "alert_previewed", "alert": alert},
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/paper/status")
    async def paper_status(request: Request) -> Response:
        """Return the closed-shape paper status projection (NS10b).

        The route uses the same session gate as ``GET /api/v1/jobs/{id}``
        (``_gate_get``): session cookie + loopback Origin + loopback Host,
        no CSRF required. The body never carries cash, quantity, stop,
        cap, or the pack path. ``mode`` is always ``"paper"`` for an
        armed record; the brief forbids a live-order control and
        forbids ``mode: live`` over the wire.

        Multi-deploy: optional ``venue``+``pair`` query params select one
        armed record. Without them the first record is projected, and
        ``armed_count`` always reports how many packs are armed so the
        UI is not silently limited to ``config.armed[0]``.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        config = kb_config.load_config(s.home)
        armed, armed_count = _select_armed_for_request(config, request)
        if armed is None:
            return JSONResponse(
                _with_armed_count(
                    {"schema_version": SCHEMA_VERSION, "armed": False},
                    armed_count,
                ),
                status_code=200,
                headers={"Cache-Control": "no-store"},
            )

        body = _with_armed_count(
            {
                "schema_version": SCHEMA_VERSION,
                "armed": True,
                "venue": armed.venue,
                "pair": armed.pair,
                "entries_paused": kb_config.entries_held(armed),
                "mode": armed.mode,
                "pack_id": armed.pack_id,
            },
            armed_count,
        )
        # Keep both status body shapes stable. The command echoes the arm
        # reference it saw in this response, so a stale screen cannot alter a
        # replacement run.
        headers = {"Cache-Control": "no-store"}
        if armed.mode == "paper" and armed.arm_id and re.fullmatch(r"[1-9][0-9]{0,63}", armed.arm_id):
            headers["X-Krellbot-Paper-Arm"] = armed.arm_id
        if armed.mode == "live":
            from krellbot.application import live_pause

            run_ref, operator_held = live_pause.status(s.home, armed)
            headers["X-Krellbot-Live-Run"] = run_ref
            headers["X-Krellbot-Live-Arm"] = live_pause.run_ref(armed)
            headers["X-Krellbot-Live-Operator-Held"] = "1" if operator_held else "0"
            body["entries_paused"] = body["entries_paused"] or operator_held
        return JSONResponse(body, status_code=200, headers=headers)

    @app.get("/api/v1/paper/health")
    async def paper_health(request: Request) -> Response:
        """Report current-arm paper evidence and scheduler state."""
        from krellbot.service import supervise as kb_supervise

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        armed, _ = _select_armed_for_request(kb_config.load_config(s.home), request)
        if armed is None or armed.mode != "paper":
            return JSONResponse(
                {"schema_version": SCHEMA_VERSION, "armed": False}, headers={"Cache-Control": "no-store"}
            )

        scheduler = await asyncio.to_thread(
            kb_supervise.effective_scheduler_status,
            s.home,
            write_root=_scheduler_write_root(s),
            supervisor=_scheduler_supervisor(s),
            now=_app_now(s),
        )
        records = alerts_app.current_arm_ticks(_read_journal_records(s.home), armed)
        latest = records[-1] if records else None
        detail = latest.get("detail", {}) if latest else {}
        timeframe_seconds = alerts_app.pack_timeframe_seconds(armed.pack_path)

        def has_fresh_candle(rec: dict) -> bool:
            return alerts_app.candle_is_fresh(
                bar_ts_ms=rec.get("bar_ts"), read_at=rec["ts"], timeframe_seconds=timeframe_seconds
            )

        successful = [
            rec
            for rec in records
            if _tick_refusal_code(rec) in {None, *_DELIBERATE_HOLD_CODES}
            and (rec.get("detail") or {}).get("reason") not in {"fetch_error", "check_incomplete", "no_candles"}
            and not any(
                (rec.get("detail") or {}).get(flag) for flag in ("kill_switch", "entries_blocked", "ensure_stop_failed")
            )
            and has_fresh_candle(rec)
        ]
        state, held_reason = alerts_app.paper_health_state(
            armed, records, timeframe_seconds=timeframe_seconds, now=_app_now(s)
        )
        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "armed": True,
                "venue": armed.venue,
                "pair": armed.pair,
                "pack_id": armed.pack_id,
                "state": state,
                "held_reason": held_reason,
                "failure_code": _feed_failure_code(detail) if state == "feed_error" else None,
                "last_check": int(latest["ts"]) if latest else None,
                "last_success": int(successful[-1]["ts"]) if successful else None,
                "scheduler_installed": scheduler["installed"],
                "scheduler_enabled": scheduler["enabled"],
                "scheduler_error": bool(scheduler["last_error"]),
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/paper/details")
    async def paper_details(request: Request) -> Response:
        """Read configured paper deposit/percent and this pair's durable stop.

        The deposit is not free cash, and the cap is not a currency amount.
        Only a paper-mode armed record is projected (first by default, or
        the ``venue``+``pair`` query selection). Reading raw state never
        constructs a venue, seeds balances, evaluates stops, or infers a
        fill. Existing status/position contracts stay closed.
        """
        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        config = kb_config.load_config(s.home)
        armed, _armed_count = _select_armed_for_request(config, request)
        if armed is None or armed.mode != "paper":
            return JSONResponse(
                {"schema_version": SCHEMA_VERSION, "armed": False},
                headers={"Cache-Control": "no-store"},
            )

        try:
            # Unlike the legacy display reader, preserve raw JSON fractions
            # as Decimal: binary floats can round a price or underflow to zero.
            # Keep the default integer parser's safety limit local and intact.
            path = s.home / "run" / f"paper-{armed.venue}.json"
            state = json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)
        except (OSError, ValueError, InvalidOperation, RecursionError):
            state = {}
        orders = state.get("open_orders") if isinstance(state, dict) else None
        resting_stop = None
        if isinstance(orders, list):
            # Match PaperVenue.resting_stop's first matching non-null stop,
            # but fail closed on malformed/nonfinite persisted values.
            for order in orders:
                if isinstance(order, dict) and order.get("pair") == armed.pair and order.get("stop_price") is not None:
                    resting_stop = _paper_details_decimal(order["stop_price"])
                    break

        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "armed": True,
                "venue": armed.venue,
                "pair": armed.pair,
                "pack_id": armed.pack_id,
                "starting_cash": _paper_details_decimal(armed.starting_cash),
                "risk_cap_pct": _paper_details_decimal(armed.cap),
                "resting_stop": resting_stop,
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/paper/capabilities")
    def paper_capabilities(request: Request) -> Response:
        """Local paper coverage, operating schedule and observed checks, without account data."""
        from krellbot.application.venue_capabilities import capabilities
        from krellbot.service.supervise import effective_scheduler_status

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        now = _app_now(s)
        try:
            scheduler = effective_scheduler_status(
                s.home, write_root=_scheduler_write_root(s), supervisor=_scheduler_supervisor(s), now=now
            )
        except (OSError, RuntimeError, ValueError):  # Unknown schedule.
            scheduler = None
        # Only ``registry`` selects anything: one "1" or "2", else refused. Other names are ignored, as before it.
        selected = request.query_params.getlist("registry")
        if selected not in ([], ["1"], ["2"]):
            return JSONResponse({"code": "unknown_registry"}, status_code=400, headers={"Cache-Control": "no-store"})
        version = int(selected[0]) if selected else 1
        return JSONResponse(
            capabilities(s.home, now=now, scheduler=scheduler, version=version), headers={"Cache-Control": "no-store"}
        )

    @app.get("/api/v1/paper/assumptions")
    async def paper_assumptions(request: Request) -> Response:
        """What a paper run on one venue assumes, as the paper engine uses it.

        Same session gate as ``GET /api/v1/paper/status`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF. ``venue``
        is required. The body gives that venue's taker fee and the paper
        slippage, with the research fee-model label. An optional ``pair``
        adds the paper-mode armed record's timeframe, stop rule and starting
        cash. A value the engine does not give is null. Read-only: never
        constructs a venue, writes, or reaches the network.
        """
        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        venue = (request.query_params.get("venue") or "").strip()
        if not venue:
            return JSONResponse(
                {"detail": "venue required"},
                status_code=400,
                headers={"Cache-Control": "no-store"},
            )
        pair = (request.query_params.get("pair") or "").strip() or None
        body = project_paper_assumptions(s.home, venue=venue, pair=pair)
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/paper/daily-loss-limit")
    async def paper_daily_loss_limit(request: Request) -> Response:
        """Return an armed record's daily loss limit and the gate as of its last tick.

        Same session gate as ``GET /api/v1/paper/status`` (``_gate_get``).
        ``venue``+``pair`` select the record as for the status read. The body
        names the limit (a percent of ``starting_cash``) and its amount, the
        UTC ``day`` of the last tick that measured the arm, that day's
        opening, lowest and latest equity, and ``code``: ``daily_loss_limit``
        or ``loss_limit_unavailable`` (with ``reason``) while new entries are
        held, otherwise null. These are bookkeeping values from the run's
        recorded fills, not market performance. Read-only; changes go through
        ``risk.set_daily_loss_limit``.
        """

        from krellbot.run import daily_loss as kb_daily_loss

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        config = kb_config.load_config(s.home)
        armed, _armed_count = _select_armed_for_request(config, request)
        if armed is None:
            body: dict = {"schema_version": SCHEMA_VERSION, "armed": False}
        else:
            body = {
                "schema_version": SCHEMA_VERSION,
                "armed": True,
                **kb_daily_loss.project(s.home, armed, now=_app_now(s)),
            }
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/paper/position")
    async def paper_position(request: Request) -> Response:
        """Return the owned paper position read from the persisted state file.

        Same session gate as ``GET /api/v1/paper/status`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF. The
        body is the paper-only owned-position projection the workstation
        displays verbatim:

        * ``free_cash`` — the quote-asset balance string exactly as
          ``<home>/run/paper-<venue>.json`` persists it (Decimal-as-string,
          never re-formatted). When no state file exists yet (just-armed,
          before the first tick), the armed record's ``starting_cash`` is
          projected instead of a false ``\"0\"``.
        * ``holdings`` — at most one ``{"symbol", "qty"}`` row for this
          armed pair's base asset when its balance is above zero, qty
          verbatim from the state file. Other base assets in the same
          venue wallet are omitted so another market's position is never
          presented here. The quote asset is the pair's USD-style suffix,
          the same base/quote split ``krellbot.application.paper`` uses.
        * ``as_of_run`` — ``"<venue>:<pack>:<pair>"`` of the most recent
          journal tick run for the armed pair, or ``null`` when the
          journal has no tick record for it (the engine has never run).
        * ``armed_count`` — present only when more than one pack is armed;
          optional ``venue``+``pair`` query params select which record to
          project.

        The route never writes, arms, or flattens anything, and the
        closed-shape ``/api/v1/paper/status`` contract is untouched:
        cash, quantity, stop, cap and pack path stay off that body. When
        no pack is armed the body is ``{"schema_version": <v>,
        "armed": false}`` and no state file is read.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        config = kb_config.load_config(s.home)
        armed, armed_count = _select_armed_for_request(config, request)
        if armed is None:
            return JSONResponse(
                _with_armed_count(
                    {"schema_version": SCHEMA_VERSION, "armed": False},
                    armed_count,
                ),
                status_code=200,
                headers={"Cache-Control": "no-store"},
            )

        body = project_owned_position(
            s.home,
            venue=armed.venue,
            pair=armed.pair,
            mode=armed.mode,
            as_of_run=_paper_position_run_id(s.home, armed.venue, armed.pair),
            starting_cash=armed.starting_cash,
        )
        return JSONResponse(
            _with_armed_count(body, armed_count),
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/paper/chart")
    async def paper_chart(request: Request) -> Response:
        """Return P&L + position (or mark) series for one armed paper market.

        Same session gate as ``GET /api/v1/paper/status`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF. The
        body is the closed-shape chart projection from journal ticks and
        paper-state fills:

        * ``pnl`` — fill-replay equity minus ``starting_cash``
        * ``position`` — journal ``owned_qty_after`` over time
        * ``marks`` — fill prices (mark series when position is thin)

        ``venue``+``pair`` query params pick the armed strategy to draw;
        without them the first armed record is drawn. Only one of them, or
        a market with no armed strategy, is a 400 with ``code`` and
        ``detail``. Series stay empty when evidence is missing; nothing is
        fabricated. When no pack is armed and no market is named the body
        is ``{"schema_version": <v>, "armed": false}``. Read-only: never
        writes, arms, or flattens.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        venue = (request.query_params.get("venue") or "").strip() or None
        pair = (request.query_params.get("pair") or "").strip() or None
        try:
            body = project_paper_pnl_position_chart(s.home, venue=venue, pair=pair)
        except PaperChartMarketError as err:
            return JSONResponse(
                {"schema_version": SCHEMA_VERSION, "code": err.code, "detail": err.detail},
                status_code=400,
                headers={"Cache-Control": "no-store"},
            )
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/paper/history")
    async def paper_history(request: Request) -> Response:
        """Return the read-only "Last runs" projection (paper panel).

        Same session gate as ``GET /api/v1/paper/status`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF. The
        body is read-only evidence over ``<home>/journal/*.jsonl`` plus
        the paper state file ``<home>/run/paper-<venue>.json``: one run
        per ``(venue, pack, pair)`` the journal records, capped at 20
        runs with ``recent_fills`` capped at 50. The route never reads
        or returns owned cash, quantity, stop, cap, or the pack path —
        fill ``qty``/``price`` stay off the wire too — and there is no
        control surface here: nothing edits, arms, or starts a run.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        body = _paper_history_view(s.home)

        return JSONResponse(
            body,
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/paper/left-in-place")
    async def paper_left_in_place(request: Request) -> Response:
        """Return what each stopped paper run left in place in its paper wallet.

        Same session gate as ``GET /api/v1/paper/status`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF. It takes
        no parameters. ``runs`` lists every stopped paper run that still
        holds a strategy-owned position: its ``venue``, ``pair`` and
        ``pack_id`` (as Paper runs keys a run) and ``left_in_place`` with
        the ``asset``, ``qty`` and resting ``stop`` (null when none rests)
        as exact Decimal strings. New stops keep exits managed on paper ticks.
        Its own route, so ``/api/v1/paper/history`` keeps quantities and
        stops off its closed shape. A live run is never read. Read-only:
        never constructs a venue, writes, or reaches the network.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        return JSONResponse(
            {"schema_version": SCHEMA_VERSION, "mode": "paper", "runs": project_left_in_place(s.home)},
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    # ---- committed versus available paper capital (M30.4) ----------------------

    @app.get("/api/v1/paper/capital")
    async def paper_capital(request: Request) -> Response:
        """Return committed versus available spot paper capital, in the order runs size from cash.

        Same session gate as ``GET /api/v1/paper/status`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF. It takes
        no parameters. The body is ``project_capital_commitments``: each
        paper run's arm-time reservation in declared (config) order and
        whether it is counted against its wallet's free cash (or why not), the
        arm-time check's own totals and whether the listed commitments agree
        with them, and per venue wallet the free quote cash, what the counted
        runs reserved and the derived shortfall. Live runs are not read. Its own route,
        so ``/api/v1/paper/details`` keeps its pinned shape. A failure answers
        a fixed message, never its text. Read-only: never constructs a venue,
        writes, or reaches the network.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        try:
            body = project_capital_commitments(s.home)
        except Exception:  # noqa: BLE001 — any failure reads "unavailable", never its text.
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": "capital_unavailable",
                    "message": "Krellbot could not read paper capital.",
                },
                status_code=500,
                headers={"Cache-Control": "no-store"},
            )
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/paper/ledger")
    async def paper_ledger(request: Request) -> Response:
        """Return the forward chronological paper evidence ledger.

        Same session gate as ``GET /api/v1/paper/status`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF. The
        body projects journal ticks/refusals, paper-state fills, and
        paper-mode arm records oldest→newest for outsider reproduction.
        Labeled paper / local evidence — never live P&L. Fill qty/price
        and owned cash stay off the wire. Read-only: never arms or writes.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        body = project_forward_paper_ledger(s.home)
        return JSONResponse(
            body,
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/paper/fills")
    async def paper_run_fills(request: Request) -> Response:
        """Return one paper run's fills with side, quantity, price and fee.

        Same session gate as ``GET /api/v1/paper/status`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF. ``venue``
        (a known venue id) and ``pair`` (a plain pair id) are required; any
        other value is a 400 with a typed ``code`` before a file is read.
        The body reads only ``<home>/run/paper-<venue>.json``, which only the
        paper venue writes, and the instrument snapshot: that pair's newest
        fills as Paper runs lists them, with exact Decimal ``qty``, ``price``
        and ``fee`` strings, and a stop fill's ``trigger`` when the wallet
        records one. Balances (owned cash) and other pairs' fills stay off
        this wire, and ``/api/v1/paper/history`` and ``/api/v1/paper/ledger``
        keep their closed shapes with fill amounts off theirs. Read-only:
        never constructs a venue, writes, or reaches the network.
        """

        from krellbot.pack.venue_registry import paper_venues

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        def refused(code: str, detail: str) -> Response:
            return JSONResponse(
                {"schema_version": SCHEMA_VERSION, "code": code, "detail": detail},
                status_code=400,
                headers={"Cache-Control": "no-store"},
            )

        venue = request.query_params.get("venue") or ""
        pair = request.query_params.get("pair") or ""
        # The venue names a file under <home>/run, so only a known venue id passes.
        if venue not in paper_venues(2):
            return refused("invalid_venue", "venue must be a known venue id, e.g. coinbase")
        if _PAPER_FILLS_PAIR.fullmatch(pair) is None:
            return refused("invalid_pair", "pair must be a pair id such as ETH-USD or BTCUSDT")
        return JSONResponse(
            # The same newest fills Paper runs lists, so each listed fill has its amounts.
            project_paper_run_fills(s.home, venue=venue, pair=pair, limit=PAPER_HISTORY_MAX_FILLS),
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    # ---- M30.1: paper P&L ledger per ownership identity (read-only) ----

    @app.get("/api/v1/paper/pnl-ledger")
    async def paper_pnl_ledger(request: Request) -> Response:
        """Return paper P&L per run on one venue, reconciled to its paper wallet.

        Same session gate as ``GET /api/v1/paper/status`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF. ``venue``
        (a known venue id) is required; ``pair`` (a plain pair id) is
        optional and narrows ``runs`` to that market's paper runs. A bad value
        is a 400 with a typed ``code`` before any file is read. A selection
        that names no paper run is a 404 (``no_paper_run``).

        The body (``project_paper_pnl_ledger``) gives each run's realized P&L
        at average cost, fees ('recorded' by the wallet or 'derived' as the
        venue charges them), unrealized P&L marked at the last paper fill,
        and owned against external quantity, plus a row per wallet asset that
        reconciles to the paper wallet's balance and shows any difference.
        Exact Decimal strings, labelled paper and simulated: never live P&L.
        Read-only: never constructs a venue, writes, or reaches the network;
        the read runs in a worker thread, off the event loop.
        """

        from krellbot.application.paper import project_paper_pnl_ledger
        from krellbot.pack.venue_registry import paper_venues

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        def refused(status_code: int, code: str, detail: str) -> Response:
            return JSONResponse(
                {"schema_version": SCHEMA_VERSION, "code": code, "detail": detail},
                status_code=status_code,
                headers={"Cache-Control": "no-store"},
            )

        venue = request.query_params.get("venue") or ""
        pair = request.query_params.get("pair")
        # The venue names a file under <home>/run, so only a known venue id passes.
        if venue not in paper_venues(2):
            return refused(400, "invalid_venue", "venue must be a known venue id, e.g. coinbase")
        if pair is not None and _PAPER_FILLS_PAIR.fullmatch(pair) is None:
            return refused(400, "invalid_pair", "pair must be a pair id such as ETH-USD or BTCUSDT")
        # It reads the whole journal, wallet and Outbox: off the event loop, as other heavy reads are.
        body = await asyncio.to_thread(project_paper_pnl_ledger, s.home, venue=venue, pair=pair)
        if body is None:
            return refused(404, "no_paper_run", "No paper run on this venue and pair.")
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    # ---- M30.3: paper fills export (documented schema) ------------------------

    @app.post("/api/v1/paper/fills/export")
    async def paper_fills_export(request: Request) -> Response:
        """Return every paper fill as export rows; the browser writes the CSV file.

        Same state-change gate as ``POST /api/v1/home/export``
        (``_gate_state_change``: session cookie + CSRF + loopback Origin,
        and the loopback Host middleware). Like it, the request body is not
        read, so no file path or filter comes from the request.

        The body (``project_paper_fills_export``) carries the documented
        ``columns`` (``docs/export-schema.md``) and ``rows`` of exact strings:
        a starting cash row per paper wallet and one row per fill, whose fee,
        fee source and pack are the M30.1 ledger's. Labelled paper and
        simulated, with no tax figures. Read-only: never constructs a venue,
        writes, or reaches the network; the read runs in a worker thread,
        off the event loop. As the home export does, a body holding a private
        key or a ``kb_live_`` token is refused (``secret_detected``), never
        sent; no exception text is.
        """

        from krellbot.application.paper import project_paper_fills_export
        from krellbot.storage.home_backup import _detect_secret

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        def failed(status_code: int, code: str, message: str) -> Response:
            return JSONResponse(
                {"schema_version": SCHEMA_VERSION, "ok": False, "code": code, "message": message},
                status_code=status_code,
                headers={"Cache-Control": "no-store"},
            )

        try:
            body = await asyncio.to_thread(project_paper_fills_export, s.home)
        except OSError:
            return failed(500, "export_failed", "paper fills export failed")
        # The home export's own secret check, over every cell that would reach the file.
        if _detect_secret("\n".join(cell for row in body["rows"] for cell in row).encode("utf-8")):
            return failed(400, "secret_detected", "paper fills export refused")
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    # ---- apply a saved revision to a paper run --------------------------------

    @app.post("/api/v1/paper/apply-revision")
    async def paper_apply_revision(request: Request) -> Response:
        """Switch a paper run to a saved revision of its strategy, in one step.

        The strategy comparison sends it once the person has seen the diff
        against the revision the run uses and confirmed it. Same state-change
        gate as the paper commands (``POST /api/v1/commands``:
        ``_gate_state_change``'s loopback Origin, session cookie and CSRF,
        and the loopback Host middleware); a read-only tailnet session is
        refused before it runs. The body is ``{venue, pair, revision_id,
        running_revision_id}``: the run's venue and pair id, a saved revision
        named by its id (a sha256 hex digest), never by a path, and the id of
        the running revision it was compared with, which is the only one the
        command replaces (``running_revision_changed`` when the run uses
        another by then). A bad body is 400
        ``invalid_request``; a revision that is not saved is 404
        ``draft_not_found`` and one that is not runnable 403
        ``draft_not_runnable``, as ``paper.arm`` answers them, before any arm
        record is read. Otherwise the answer is 200 with
        ``PaperService.apply_revision``'s result: ``revision_applied``, or a
        typed refusal that changed nothing; the screen words each code. An
        applied revision is marked deployed, as a paper arm of it is. The
        command runs in a worker thread, off the event loop; a failed write
        is 500 ``apply_failed``, with no exception text.
        """

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        def failed(status_code: int, code: str, message: str) -> Response:
            return JSONResponse(
                {"schema_version": SCHEMA_VERSION, "ok": False, "code": code, "message": message},
                status_code=status_code,
                headers={"Cache-Control": "no-store"},
            )

        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            payload = None
        if not isinstance(payload, dict):
            return failed(400, "invalid_request", "send venue, pair, revision_id and running_revision_id")
        venue, pair, revision_id = payload.get("venue"), payload.get("pair"), payload.get("revision_id")
        running_revision_id = payload.get("running_revision_id")
        if (
            not isinstance(venue, str)
            or not isinstance(pair, str)
            or not isinstance(revision_id, str)
            or not isinstance(running_revision_id, str)
        ):
            return failed(400, "invalid_request", "send venue, pair, revision_id and running_revision_id as text")
        if _PAPER_FILLS_PAIR.fullmatch(pair) is None:
            return failed(400, "invalid_request", "pair must be a pair id such as ETH-USD or BTCUSDT")
        # A revision id names a file in the draft store, so only a digest passes, never a path.
        if _SIZE_PREVIEW_REVISION.fullmatch(revision_id) is None:
            return failed(400, "invalid_request", "revision_id must be a saved revision's id")
        if _SIZE_PREVIEW_REVISION.fullmatch(running_revision_id) is None:
            return failed(400, "invalid_request", "running_revision_id must be a saved revision's id")
        # Not a no-op: the same 64 hex digits, rebuilt from their number, so the draft store joins its
        # file names from a string built here rather than from request text (CI's path check needs it).
        revision_id = f"{int(revision_id, 16):064x}"
        draft = _draft_service(s)

        def confirmed_draft():
            # Check the actual content before the draft store reads the pack.
            # A filename and validation metadata alone cannot identify it.
            path = draft.revision_path(revision_id)
            if draft.running_revision_id(path, revision_id) is None:
                if draft.too_large_for_paper(revision_id):
                    return None
                raise DraftNotRunnable(revision_id, reason="saved revision changed")
            return draft.pack_for_arm(revision_id)

        try:
            confirmed = await asyncio.to_thread(confirmed_draft)
        except RevisionChanged:
            # Changed after the check above: refused as that check refuses it.
            return failed(403, "draft_not_runnable", "that revision is not validated to run")
        except RevisionNotFound:
            return failed(404, "draft_not_found", "no saved revision has that id")
        except (DraftNotRunnable, ValueError, RecursionError):
            return failed(403, "draft_not_runnable", "that revision is not validated to run")
        if confirmed is None:
            # Its own bytes, and it would arm, but a paper run reads at most MAX_REVISION_BYTES of it on each check.
            return failed(403, REVISION_TOO_LARGE_FOR_PAPER, REVISION_TOO_LARGE_FOR_PAPER_MESSAGE)
        pack_path, _pack = confirmed
        try:
            result = await asyncio.to_thread(
                _paper_service(s).apply_revision,
                pack_path,
                venue=venue,
                pair=pair,
                running_revision_id=running_revision_id,
                expected_revision_id=revision_id,
            )
        except OSError:
            return failed(500, "apply_failed", "the revision could not be applied")
        if result.ok:
            try:
                await asyncio.to_thread(draft.mark_deployed, revision_id)
            except (RevisionNotFound, DraftNotRunnable):
                pass
        return JSONResponse(result.to_dict(), status_code=200, headers={"Cache-Control": "no-store"})

    # ---- M30.5: next-entry size preview ---------------------------------------

    @app.get("/api/v1/paper/size-preview")
    async def paper_size_preview(request: Request) -> Response:
        """What the next paper tick would size for one run, before it runs.

        Same gate as the other paper reads (``_gate_get``). Two request shapes,
        both query parameters:

        * ``venue`` + ``pair``: the paper run armed on that market (one per
          venue and pair). A market with no paper arm answers
          ``state: not_armed``; a live arm is never read.
        * ``venue`` + ``revision_id`` + ``paper_balance``: a saved, runnable
          strategy that is not armed yet, as the arm form would arm it. The
          pair and cap come from the strategy, as ``paper.arm`` reads them.
          Nothing is armed.

        ``venue`` is a known venue id, ``pair`` a plain pair id,
        ``revision_id`` a 64-character revision id and ``paper_balance`` a
        plain decimal above 0. Anything else, a revision that is not saved
        or not runnable, or a strategy with no market on the venue is a 400
        ``{"schema_version", "code", "detail"}``; no exception text is sent.

        The body sizes the entry exactly as the tick does
        (``run._fundable_entry_qty`` and its two gates) from the free paper
        cash times the cap, the pair rules from the tick's own offline
        provider and the newest closed bar in the local candle cache:
        ``budget``, ``qty``, ``notional`` (qty x close, what the tick checks
        against ``min_notional``), ``min_quantity``, ``min_notional``,
        ``quantity_increment``, ``price_increment`` and ``would_skip``
        (``insufficient_cash``, ``minimum_not_met`` or null), all exact
        Decimal strings. ``state`` says when it cannot size: ``holding`` (the
        run holds a position, and the tick buys only for a run that owns
        nothing), ``no_price`` (no cached close), ``no_rules``,
        ``rules_stale``, ``wallet_unreadable``, ``not_armed`` or
        ``already_armed``.

        Runs armed earlier on the venue size first on each bar (decision 21):
        ``earlier_runs`` lists them in arm order, each with how it was counted
        and what it spends, and ``if_earlier_runs_buy`` sizes this run as if
        every one of them bought first. A new strategy goes last, so every
        paper run already on the venue is earlier. The arm form's preview is a
        size preview, not an arm check. Paper, derived; never market
        performance. Never arms, constructs a venue, fetches or writes a file.
        """

        from krellbot.application import paper as paper_app
        from krellbot.pack.venue_registry import paper_venues

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        def refused(code: str, detail: str) -> Response:
            return JSONResponse(
                {"schema_version": SCHEMA_VERSION, "code": code, "detail": detail},
                status_code=400,
                headers={"Cache-Control": "no-store"},
            )

        params = request.query_params
        venue = params.get("venue") or ""
        pair = params.get("pair")
        revision_id = params.get("revision_id")
        raw_balance = params.get("paper_balance")
        if venue not in paper_venues(2):
            return refused("invalid_venue", "venue must be a known venue id, e.g. kraken")
        if pair is not None:
            if revision_id is not None or raw_balance is not None:
                return refused(_SIZE_PREVIEW_BAD_SHAPE, _SIZE_PREVIEW_SHAPE_DETAIL)
            if _PAPER_FILLS_PAIR.fullmatch(pair) is None:
                return refused("invalid_pair", "pair must be a pair id such as ETH-USD or BTCUSDT")
            body = paper_app.project_armed_size_preview(s.home, venue=venue, pair=pair, now=_app_now(s))
            return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

        if revision_id is None or raw_balance is None:
            return refused(_SIZE_PREVIEW_BAD_SHAPE, _SIZE_PREVIEW_SHAPE_DETAIL)
        if _SIZE_PREVIEW_REVISION.fullmatch(revision_id) is None:
            return refused("invalid_revision", "revision_id must be a saved revision id")
        if _SIZE_PREVIEW_BALANCE.fullmatch(raw_balance) is None or Decimal(raw_balance) <= 0:
            return refused("invalid_balance", "paper_balance must be a plain decimal above 0, e.g. 1000")
        try:
            _path, pack = _draft_service(s).pack_for_arm(revision_id)
        except RevisionChanged as exc:
            return refused(REVISION_CHANGED, exc.message)
        except RevisionNotFound:
            return refused("draft_not_found", "no saved strategy has this revision id")
        except DraftNotRunnable:
            return refused("draft_not_runnable", "this revision is not validated yet")
        try:
            body = paper_app.project_pack_size_preview(
                s.home, venue=venue, pack=pack, paper_balance=Decimal(raw_balance), now=_app_now(s)
            )
        except paper_app.SizePreviewRefused as err:
            return refused(err.code, err.detail)
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    # ---- M31.12: how long the paper position has been held -------------------

    @app.get("/api/v1/paper/position-age")
    async def paper_position_age(request: Request) -> Response:
        """How long the paper run armed on ``venue`` + ``pair`` has held its position.

        Same gate as the other paper reads (``_gate_get``). ``venue`` is a
        known venue id and ``pair`` a plain pair id; anything else is a 400
        ``{"schema_version", "code", "message"}`` and nothing is read. The
        body is ``application.paper.project_position_age``: ``state``
        (``held``, ``flat``, ``unknown`` with a ``reason``, or ``not_armed``),
        ``opened_bar_ts`` (the bar of the first buy after the strategy-owned
        quantity was last zero), ``latest_bar_ts``, the pack's ``timeframe``
        and ``age_bars``, counted in closed bars of that timeframe from the
        journal, never from a clock. Paper evidence, not market performance.
        A live arm is never read. Never writes a file.
        """

        from krellbot.application import paper as paper_app
        from krellbot.pack.venue_registry import paper_venues

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        def refused(code: str, message: str) -> Response:
            return JSONResponse(
                {"schema_version": SCHEMA_VERSION, "code": code, "message": message},
                status_code=400,
                headers={"Cache-Control": "no-store"},
            )

        venue = request.query_params.get("venue") or ""
        pair = request.query_params.get("pair") or ""
        if venue not in paper_venues(2):
            return refused("invalid_venue", "venue must be a known venue id, e.g. kraken")
        if _PAPER_FILLS_PAIR.fullmatch(pair) is None:
            return refused("invalid_pair", "pair must be a pair id such as SUIUSD or ETH-USD")
        body = await asyncio.to_thread(paper_app.project_position_age, s.home, venue=venue, pair=pair)
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/journal")
    async def journal_browse(request: Request) -> Response:
        """Browse journal events — CLI ``krellbot journal`` parity subset.

        Same session gate as ``GET /api/v1/paper/status`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF.

        Query params (mutually exclusive selection; ``since`` wins when both
        are present, matching the CLI):

        - ``tail`` — positive integer; default 5 when ``since`` is absent.
        - ``since`` — ``24h`` or ``14d`` only.
        - ``mode`` — optional ``paper`` or ``live``; filter-then-tail so
          "last N live" returns the last N live-classified rows.

        Body is ``{"schema_version": "1", "records": [...]}`` with export
        secret fields (``key``, ``secret``, ``license``, ``balance``)
        dropped at any depth. Each record also carries projected
        ``mode`` and ``summary`` siblings for the Operations panel.
        Empty journal → ``records: []``. Invalid params → 400 with a
        typed ``code``. Served with ``Cache-Control: no-store``.
        """

        from krellbot import journal as kb_journal

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        raw_tail = request.query_params.get("tail")
        raw_since = request.query_params.get("since")
        raw_mode = request.query_params.get("mode")

        tail: int | None = None
        since: str | None = None
        mode: str | None = None

        if raw_since is not None and raw_since != "":
            since = raw_since
        if raw_mode is not None and raw_mode != "":
            mode = raw_mode
        if raw_tail is not None and raw_tail != "":
            try:
                tail = int(raw_tail)
            except (TypeError, ValueError):
                return JSONResponse(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "detail": f"invalid --tail: {raw_tail}",
                        "code": "invalid_tail",
                    },
                    status_code=400,
                )

        try:
            records = kb_journal.browse(s.home, tail=tail, since=since, mode=mode)
        except kb_journal.BrowseError as err:
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "detail": err.message,
                    "code": err.code,
                },
                status_code=400,
            )

        body = {
            "schema_version": SCHEMA_VERSION,
            "records": records,
        }
        return JSONResponse(
            body,
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/portfolio/positions")
    async def paper_portfolio_positions(request: Request) -> Response:
        """Local crypto and prediction holdings by strategy, with totals per currency."""
        from krellbot.application.paper_portfolio import project_paper_portfolio

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        try:
            body = await asyncio.to_thread(project_paper_portfolio, s.home)
        except Exception:  # noqa: BLE001 — no local paths or raw payloads in errors.
            return JSONResponse(
                {"schema_version": SCHEMA_VERSION, "code": "portfolio_unavailable", "detail": "Cannot read positions."},
                status_code=500,
                headers={"Cache-Control": "no-store"},
            )
        return JSONResponse(body, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/portfolio/history")
    async def portfolio_history(request: Request) -> Response:
        """Return cross-deployment portfolio history (equity + deployments).

        Same session gate as ``GET /api/v1/paper/status`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF. The
        body is read-only evidence over ``<home>/journal/*.jsonl`` and
        ``<home>/run/paper-<venue>.json``:

        * ``equity`` — absolute portfolio equity series from venue fill
          replay (empty when starting cash or fills are absent)
        * ``deployments`` — one card per journalled / armed
          ``(venue, pack, pair)``, with pair-scoped ``pnl`` only when
          ``starting_cash`` is known from the armed config

        Never fabricates sample bots or flat zero equity. Does not
        change opt-in telemetry. Read-only: never arms or writes.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        body = project_portfolio_history(s.home)
        return JSONResponse(
            body,
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    from krellbot.api import risk as _risk

    _risk.register(app)

    # ---- M30.9: account-wide exposure by asset (read-only) ----

    @app.get("/api/v1/portfolio/exposure")
    async def portfolio_exposure(request: Request) -> Response:
        """Return what armed paper runs hold, per venue and coin, at the last paper fill price.

        Same session gate as ``GET /api/v1/portfolio/history`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF. ``venue``
        (a known venue id) is optional and narrows the answer to that venue; a
        bad value is a 400 with a typed ``code`` before any file is read, and
        a venue with no armed paper run is a 404 (``no_paper_run``).

        The body (``project_asset_exposure``) sums each armed run's owned
        quantity from the M30.1 paper ledger per venue, coin and quote, values
        it at the ledger's mark (the last paper fill on the pair) and sets it
        against the venue's paper wallet value as Portfolio history replays
        it, in the same quote. Exact Decimal strings, labelled 'paper, last
        fill mark': never live P&L. Read-only: never constructs a venue,
        writes, or reaches the network; the read runs in a worker thread, off
        the event loop. A failure answers a fixed message, never its text.
        """

        from krellbot.application.paper import project_asset_exposure
        from krellbot.pack.venue_registry import paper_venues

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        def refused(status_code: int, code: str, detail: str) -> Response:
            return JSONResponse(
                {"schema_version": SCHEMA_VERSION, "code": code, "detail": detail},
                status_code=status_code,
                headers={"Cache-Control": "no-store"},
            )

        venue = request.query_params.get("venue")
        # The venue names a file under <home>/run, so only a known venue id passes.
        if venue is not None and venue not in paper_venues(2):
            return refused(400, "invalid_venue", "venue must be a known venue id, e.g. coinbase")
        try:
            # It reads the journal, wallets and Outbox per venue: off the event loop, as the ledger does.
            body = await asyncio.to_thread(project_asset_exposure, s.home, venue=venue)
        except Exception:  # noqa: BLE001 — any failure reads "unavailable", never its text.
            return refused(500, "exposure_unavailable", "Krellbot could not read paper exposure.")
        if body is None:
            return refused(404, "no_paper_run", "No paper run armed on this venue.")
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    # ---- M31.8: why a paper run differed from its backtest (read-only) ----

    @app.get("/api/v1/paper/replay-compare")
    async def paper_replay_compare(request: Request) -> Response:
        """Classify every bar a paper run evaluated since arm against a backtest replay of it.

        Same session gate as the other paper reads (``_gate_get``): session
        cookie + loopback Origin + loopback Host, no CSRF. ``venue`` (a known
        venue id) and ``pair`` (a plain pair id) are required; a bad value is
        a 400 in the house shape ``{schema_version, code, message}`` before
        any file is read, and a market with no paper arm (or a live one,
        which is never read) is a 404 (``no_paper_arm``).

        The body (``application.paper_replay_compare.project_replay_compare``)
        replays the armed pack's own bytes through the research path on a
        dataset that covers the run's bars, and classifies each bar as a
        match, signal gated, signal without fill, bar missing, decision
        differs or unknown, with paper and modelled fill prices as exact
        Decimal strings and the declared model differences. A venue other
        than Kraken or Coinbase, no covering dataset and changed pack bytes
        are typed reasons in the body. A paged read adds the linked research
        run's stored backtest on the listed bars (``comparison.backtest``),
        and one page of the decisions either side held across the interval
        (``comparison.refusals``), filtered by ``refusal_source``,
        ``refusal_signal`` and ``refusal_code`` from ``refusal_start``; a bad
        or repeated field, or one on an unpaged read, is a 400
        (``invalid_refusal_filter``) before any evidence is read. A
        recurring-buy plan is not replayed (``scheduled_plan``): its paged read
        lists the arm's own schedule receipts by bar (``scheduled``), filtered
        by ``refusal_code`` alone, from ``start``.
        Labelled paper evidence and backtest:
        never live results or market performance. Read-only: never
        constructs a venue, writes, or reaches the network; the read runs in
        a worker thread, off the event loop. A failure answers a fixed
        message, never its text.
        """

        from krellbot.application.comparison_refusals import refusal_query
        from krellbot.application.paper_replay_compare import comparison_page, project_replay_compare
        from krellbot.pack.venue_registry import paper_venues

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        def refused(status_code: int, code: str, message: str) -> Response:
            return JSONResponse(
                {"schema_version": SCHEMA_VERSION, "code": code, "message": message},
                status_code=status_code,
                headers={"Cache-Control": "no-store"},
            )

        venue = request.query_params.get("venue") or ""
        pair = request.query_params.get("pair") or ""
        if venue not in paper_venues(2):
            return refused(400, "invalid_venue", "venue must be a known venue id, e.g. coinbase")
        if _PAPER_FILLS_PAIR.fullmatch(pair) is None:
            return refused(400, "invalid_pair", "pair must be a pair id such as ETH-USD or BTCUSDT")
        try:
            page = comparison_page(request.query_params.getlist("start"), request.query_params.getlist("limit"))
        except ValueError:
            return refused(400, "invalid_comparison_page", "Use first or a zero-based start and a limit of 1 to 1000.")
        try:
            refusal_filter = refusal_query(
                *(request.query_params.getlist("refusal_" + key) for key in ("source", "signal", "code", "start"))
            )
            if refusal_filter is not None and page is None:
                raise ValueError("A refusal filter needs a paged read")
        except ValueError:
            return refused(
                400,
                "invalid_refusal_filter",
                "On a paged read, use refusal_source paper or replay, refusal_signal entry or exit, a refusal_code of "
                "1 to 64 lowercase letters, digits and underscores, and a zero-based refusal_start, each at most once.",
            )
        jobs = getattr(s, "jobs", None)
        read_runs = jobs.run_evidence if jobs is not None else None
        read_history = jobs.stored_backtest if jobs is not None else None
        try:
            # It reads the journal, the wallet, datasets and stored research runs, and replays a backtest.
            body = await asyncio.to_thread(
                project_replay_compare,
                s.home,
                venue=venue,
                pair=pair,
                page=page,
                read_runs=read_runs,
                read_history=read_history,
                refusal_query=refusal_filter,
            )
        except Exception:  # noqa: BLE001 — any failure reads "unavailable", never its text.
            return refused(500, "replay_compare_unavailable", "Krellbot could not compare this paper run.")
        if body is None:
            return refused(404, "no_paper_arm", "No paper run is armed on this market.")
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    # ---- end M31.8 ----

    @app.get("/api/v1/agents/activity")
    async def agents_activity(request: Request) -> Response:
        """Return recent agent tool calls (Krell and MCP clients), newest first.

        Same session gate as ``GET /api/v1/paper/status`` (``_gate_get``).
        Optional exact-match filters ``actor``, ``tool``, ``outcome`` and an
        integer ``since`` timestamp; bad values are 400 with a typed code.
        Rows carry only the contract fields: recorded params are never
        returned (``pair`` is read from ``params.pair`` when present).
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        q = request.query_params
        outcome = q.get("outcome") or None
        if outcome is not None and outcome not in agent_audit.OUTCOMES:
            return JSONResponse(
                {"code": "agent_activity_outcome_invalid", "detail": "outcome filter not recognised"},
                status_code=400,
            )
        since_ts: int | None = None
        since_raw = q.get("since")
        if since_raw:
            try:
                since_ts = int(since_raw)
            except ValueError:
                return JSONResponse(
                    {"code": "agent_activity_since_invalid", "detail": "since must be an integer timestamp"},
                    status_code=400,
                )

        records = agent_audit.read_agent_activity(
            s.home,
            actor=q.get("actor") or None,
            tool=q.get("tool") or None,
            outcome=outcome,
            since_ts=since_ts,
            limit=200,
        )
        rows = []
        for record in records:
            detail = record["detail"]
            params = detail.get("params")
            pair = params.get("pair") if isinstance(params, dict) else None
            venue = record.get("venue")
            rows.append(
                {
                    "ts": record["ts"],
                    "actor": detail.get("actor"),
                    "tool": detail.get("tool"),
                    "outcome": detail.get("outcome"),
                    "code": detail.get("code"),
                    "venue": venue if venue and venue != "-" else None,
                    "pair": pair if isinstance(pair, str) and pair else None,
                    "confirm_ticket": detail.get("confirm_ticket"),
                    "tokens": detail.get("tokens"),
                }
            )
        return JSONResponse({"rows": rows}, status_code=200, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/paper/armed")
    async def paper_armed(request: Request) -> Response:
        """Return the closed-shape list of every armed pack record.

        Same session gate as ``GET /api/v1/paper/status`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF
        required. The service guarantees one armed record per
        (venue, pair); unlike the single-record status projection this
        view returns one row per armed record so the workstation can
        show which packs are armed where. Each row carries only the
        closed field set — venue, pair, mode, pack_id,
        entries_paused — never cash, quantity, stop, cap, or the pack
        path.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        config = kb_config.load_config(s.home)
        records = [
            {
                "venue": record.venue,
                "pair": record.pair,
                "mode": record.mode,
                "pack_id": record.pack_id,
                "entries_paused": kb_config.entries_held(record),
            }
            for record in config.armed
        ]
        body = {
            "schema_version": SCHEMA_VERSION,
            "armed": bool(records),
            "records": records,
        }

        return JSONResponse(
            body,
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/paper/fleet")
    async def paper_fleet(request: Request) -> Response:
        """Return the armed fleet management list with last tick evidence.

        Same session gate as ``GET /api/v1/paper/status`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF. One
        row per armed config record joins the closed armed identity with
        journal last-tick time/result and a relative ``detail_href`` deep
        link into the Workstation status surface. ``revision_id`` is the
        saved library revision the record runs, by exact bytes, or ``null``
        when its pack is not one. Optional ``venue`` /
        ``pair`` query params filter the list; ``groups`` always keys
        rows by ``(venue, pair)`` so multi-pair fleets never collapse to
        ``armed[0]``. ``armed_count`` is the unfiltered armed total.
        Cash, quantity, stop, cap, and pack path never appear on the wire.
        The view is built in a worker thread, so its file reads never hold
        the event loop.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        # Off the event loop: the view reads config.json, the whole journal and each armed pack.
        body = await asyncio.to_thread(
            _fleet_armed_view,
            s.home,
            venue=request.query_params.get("venue"),
            pair=request.query_params.get("pair"),
        )

        return JSONResponse(
            body,
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/paper/fleet/freshness")
    async def paper_fleet_freshness(request: Request) -> Response:
        """Return candle age and staleness for every armed feed.

        Same session gate as ``GET /api/v1/paper/fleet`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF. One row
        per armed ``(venue, pack_id, pair)`` with ``last_bar_ts_ms``,
        ``candle_age_s`` and ``candle_stale``; ``null`` where the current
        arm has no candle evidence. Read-only: nothing is fetched or written.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        return JSONResponse(
            _fleet_freshness_view(s.home),
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/rehearsal/status")
    async def rehearsal_status(request: Request) -> Response:
        """Return the synthetic rehearsal projection.

        Same gate as ``GET /api/v1/paper/status``: session cookie +
        loopback Origin + loopback Host, no CSRF. The body is the closed
        plain-JSON rehearsal projection — status, cursor, total bars,
        balances, position, resting stop, recent fills — with the
        explicit synthetic label, and never an internal service object.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        try:
            body = _rehearsal_wire(_rehearsal_service(s).status_dict())
        except PaperWalletUnreadable:
            return _rehearsal_unavailable()
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/packs")
    async def packs(request: Request) -> Response:
        """Return the closed-shape installed pack rows (installed pack library).

        Same session gate as ``GET /api/v1/paper/status`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF
        required. The body is exactly the row list from
        ``krellbot.application.packs.list_packs`` — one object per pack
        with the closed keys ``bucket``, ``pack_id``, ``version``,
        ``permissions``, ``rollback_ref``. The route is read-only: it
        mounts no install, catalog, entitlement, or rollback surface,
        and adds nothing to ``/api/v1/capabilities``.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        body = app_packs.list_packs(s.home)
        return JSONResponse(body, status_code=200)

    @app.get("/api/v1/packs/starters")
    async def packs_starters(request: Request) -> Response:
        """Return the shipped read-only starter pack catalogue.

        Same session gate as ``GET /api/v1/paper/status`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF
        required. The body is the catalogue document from
        ``krellbot.packs.catalogue`` — ``schema_version``,
        ``catalogue_version``, ``examples`` rows, and additive ``modes``
        rows for built-in trading-mode packs. Each row carries exactly
        ``id``, ``label``, ``description``, ``pack``. The examples and
        modes are ordinary valid DSL packs served from package
        resources. The route is read-only: it installs nothing,
        validates no user draft, arms nothing, starts nothing,
        overwrites nothing, and edits no state. A user turns a starter
        or mode into an owned editable copy by POSTing ``pack`` through
        the existing drafts route.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        from krellbot.packs import catalogue as starter_catalogue

        try:
            body = starter_catalogue.catalogue_document()
        except starter_catalogue.StarterCatalogueError as exc:
            return JSONResponse(
                {"detail": f"starter catalogue unavailable: {exc}"},
                status_code=500,
            )
        return JSONResponse(body, status_code=200)

    @app.get("/api/v1/packs/modes")
    async def packs_modes(request: Request) -> Response:
        """Return shipped built-in trading-mode packs (DCA / grid / rebalance).

        Same session gate as ``GET /api/v1/packs/starters`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF. Body is
        ``{"schema_version": "1", "modes": [{"id","label","description","pack"}, ...]}``
        for every mode JSON present under ``krellbot.packs.modes``. Read-only;
        Studio loads these as real graphs (not demo nodes).
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        from krellbot.packs import mode_packs

        try:
            body = mode_packs.modes_document()
        except mode_packs.ModePackError:
            # Do not interpolate exception text into the wire body (CodeQL:
            # information exposure through an exception).
            return JSONResponse(
                {"detail": "mode catalogue unavailable"},
                status_code=500,
            )
        return JSONResponse(body, status_code=200)

    @app.get("/api/v1/packs/{pack_id}/evidence")
    async def pack_evidence_record(request: Request, pack_id: str) -> Response:
        """Serve pack evidence, defaulting to v1. X-Krellbot-Evidence: 2 opts into the job and paper projections.

        Same session gate as ``GET /api/v1/packs`` (``_gate_get``); read-only.
        The record comes from ``application.pack_evidence.build_pack_evidence``
        over the stored research runs, the paper journal and the verified
        catalogue cache; nothing is written. Historical results are simulated
        backtests, forward-paper results simulated paper fills, and live stays
        empty. A pack whose bytes are not installed reads ``not verifiable:
        pack bytes not installed``. A malformed ``pack_id`` is 400
        ``invalid_pack_id``; one no state source knows is 404
        ``pack_not_found``; any failure while building the record is 500
        ``evidence_unavailable``. Messages are fixed: no exception text or
        path.
        """

        from krellbot.application import pack_evidence as pack_evidence_app

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        safe_id = pack_evidence_app.safe_pack_id(pack_id)
        if safe_id is None:
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": pack_evidence_app.CODE_INVALID_PACK_ID,
                    "message": pack_evidence_app.INVALID_PACK_ID_MESSAGE,
                },
                status_code=400,
                headers={"Cache-Control": "no-store"},
            )
        try:
            # Off the event loop: the record reads the whole paper journal, the job store and the lock file.
            record = await asyncio.to_thread(
                pack_evidence_app.build_pack_evidence,
                s.home,
                safe_id,
                read_runs=s.jobs.run_evidence,
                read_links=s.jobs.linked_research if request.headers.get("X-Krellbot-Evidence") == "2" else None,
            )
        except Exception:  # noqa: BLE001 — any failure reads "unavailable", never its text.
            # Never the exception text (CodeQL: information exposure).
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": "evidence_unavailable",
                    "message": "Krellbot could not read this pack's evidence.",
                },
                status_code=500,
                headers={"Cache-Control": "no-store"},
            )
        if record is None:
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": pack_evidence_app.CODE_PACK_NOT_FOUND,
                    "message": pack_evidence_app.PACK_NOT_FOUND_MESSAGE,
                },
                status_code=404,
                headers={"Cache-Control": "no-store"},
            )
        return JSONResponse(record, status_code=200, headers={"Cache-Control": "no-store"})

    # Each browse updates the catalogue and its verified envelope together.
    # Wait for the previous writer without occupying another worker thread.
    catalogue_turn = asyncio.Lock()

    def finish_catalogue_read(done: asyncio.Future) -> None:
        catalogue_turn.release()
        if not done.cancelled():
            done.exception()  # The request may have disconnected during the fetch.

    @app.get("/api/v1/catalogue")
    async def catalogue_list(request: Request) -> Response:
        """Serve the signed Strategy Pack catalogue (free + paid), or its verified copy.

        Same session gate as ``GET /api/v1/packs`` (``_gate_get``): session
        cookie + loopback Origin + loopback Host, no CSRF required. The
        route asks ``pack_library.browse_catalogue`` to pull the signed
        envelope through the injectable ``catalogue_transport`` (production
        uses the HTTPS JSON transport in ``license_activation``), verify
        the ed25519 signature, and rewrite the local catalogue cache and
        the kept envelope. The body is the closed catalogue document:
        ``schema_version``, ``catalogue_version``, optional ``updated``,
        and ``packs`` rows each carrying ``id``, ``tier`` (``free`` or
        ``paid``), and optional label/description/version/permissions.

        Any other answer (the store is unreachable, times out, answers an
        error status, a body that is not JSON, JSON that is not
        ``{payload, sig}``, an envelope that fails verification, or a
        verified one the cache cannot hold) gets one rule. The body is the
        kept envelope's catalogue, plus ``"stale": true`` and ``verified_at``
        (UTC, when this computer verified it), when that envelope verifies
        again with the keys and release mode in force now and lists exactly
        what the catalogue cache lists, which is what Install acts on.
        Otherwise the answer is 502: ``catalogue signature rejected`` when
        the store's envelope failed verification, ``catalogue unreachable``
        for the rest. Neither file is rewritten on that path, and a refused
        answer is never shown.

        The opt-in funnel ``view`` goes out after the response, so telemetry
        never holds it up; a 502 sends none.
        """

        from krellbot.application import pack_library as pack_library_app

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        await catalogue_turn.acquire()
        try:
            work = asyncio.create_task(
                asyncio.to_thread(pack_library_app.browse_catalogue, s.home, transport=s.catalogue_transport)
            )
        except BaseException:
            catalogue_turn.release()
            raise
        work.add_done_callback(finish_catalogue_read)
        try:
            browsed = await asyncio.shield(work)
        except pack_library_app.CatalogueUnavailable as unavailable:
            detail = "catalogue signature rejected" if unavailable.code == "rejected" else "catalogue unreachable"
            return JSONResponse(
                {"detail": detail},
                status_code=502,
            )

        document = browsed.document
        body = {
            "schema_version": SCHEMA_VERSION,
            "catalogue_version": document["catalogue_version"],
            "packs": document["packs"],
        }
        if isinstance(document.get("updated"), str):
            body["updated"] = document["updated"]
        headers = {"Cache-Control": "no-store"}
        if browsed.stale:
            # Keep the status of this fetch outside the saved catalogue.
            if browsed.update_rejected:
                headers["X-Krellbot-Catalogue-Update"] = "rejected"
            body["stale"] = True
            body["verified_at"] = browsed.verified_at
        # Opt-in funnel: catalogue view (no SKU; never strategy source), sent
        # after the response so telemetry never holds it up (M46.B7).
        return JSONResponse(
            body,
            status_code=200,
            headers=headers,
            background=_funnel_after_response(s, [("view", "")]),
        )

    @app.get("/api/v1/capabilities")
    async def capabilities(request: Request) -> Response:
        # The bootstrap token reaches the shell only through the
        # ``<meta name="krellbot-bootstrap">`` tag the static layer
        # injects into the served index.html. It is never part of this
        # (or any) JSON body.
        body = {
            "schema_version": SCHEMA_VERSION,
            "paper_commands": list(PAPER_COMMANDS),
            "research": True,
            "live_orders": False,
        }
        return JSONResponse(body, status_code=200)

    @app.get("/api/v1/version")
    async def version(request: Request) -> Response:
        """Surface engine version and release-channel honesty.

        Same loopback Host gate as ``GET /api/v1/capabilities`` (no
        session). Channel is prerelease while artifacts are unsigned;
        GA is refused until signing state matches.
        """

        from krellbot import release_channel

        return JSONResponse(release_channel.version_payload(), status_code=200)

    # ---- keys onboarding (M3.1 Kraken + M11.1 Coinbase) ----------------

    KEYS_VENUES = frozenset({"kraken", "coinbase"})

    def _keys_keyring():
        import keyring as _keyring

        return _keyring.get_keyring()

    def _keys_venue_or_404(venue: str) -> Response | None:
        if venue not in KEYS_VENUES:
            return JSONResponse({"detail": "not found"}, status_code=404)
        return None

    @app.post("/api/v1/keys/{venue}")
    async def keys_probe_and_store(venue: str, request: Request) -> Response:
        """Probe then store a trade-only key for ``venue`` (Kraken or Coinbase).

        Same state-change gate as ``POST /api/v1/commands``
        (``_gate_state_change``): session cookie + CSRF + loopback Origin.
        Persistence is owned by ``keys_onboarding.probe_and_store``; trade-
        only enforcement is unchanged. The response never carries the raw
        key, secret, or venue error text.
        """

        from krellbot import keys_onboarding

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        missing = _keys_venue_or_404(venue)
        if missing is not None:
            return missing

        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"detail": "invalid body"}, status_code=400)

        key = payload.get("key")
        secret = payload.get("secret")
        if not isinstance(key, str) or not isinstance(secret, str):
            return JSONResponse({"detail": "invalid body"}, status_code=400)

        result = keys_onboarding.probe_and_store(
            venue,
            key,
            secret,
            keyring_backend=_keys_keyring(),
            probe=s.keys_transport,
            allow_injected_fake_backend=s.keys_allow_fake_backend,
        )
        ok = result.status == keys_onboarding.Status.STORED
        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "venue": venue,
                "status": result.status.value,
                "ok": ok,
                "message": result.message,
                "effect": "changed" if ok else "refused",
                "backend_label": result.backend_label,
            },
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/keys/{venue}")
    async def keys_status(venue: str, request: Request) -> Response:
        """Return connection status and balances for ``venue`` (Kraken or Coinbase).

        Same session gate as ``GET /api/v1/paper/status`` (``_gate_get``):
        session cookie + loopback Origin + loopback Host, no CSRF. Balances
        are read through an injectable venue transport (tests use a fake).
        """

        from krellbot import keys_onboarding

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        missing = _keys_venue_or_404(venue)
        if missing is not None:
            return missing

        snap = keys_onboarding.connection_status(
            venue,
            keyring_backend=_keys_keyring(),
            transport=s.keys_transport,
            allow_injected_fake_backend=s.keys_allow_fake_backend,
            include_balances=True,
        )
        balances = None
        if snap.balances is not None:
            balances = [{"asset": row.asset, "free": row.free} for row in snap.balances]
        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "venue": snap.venue,
                "present": snap.present,
                "corrupt": snap.corrupt,
                "message": snap.message,
                "backend_label": snap.backend_label,
                "balances": balances,
                "balances_available": snap.balances_available,
            },
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.delete("/api/v1/keys/{venue}")
    async def keys_remove(venue: str, request: Request) -> Response:
        """Remove the stored key pair for ``venue`` (Kraken or Coinbase).

        Same state-change gate as ``POST /api/v1/commands``
        (``_gate_state_change``): session cookie + CSRF + loopback Origin.
        """

        from krellbot import keys_onboarding

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        missing = _keys_venue_or_404(venue)
        if missing is not None:
            return missing

        result = keys_onboarding.remove_stored(
            venue,
            keyring_backend=_keys_keyring(),
            allow_injected_fake_backend=s.keys_allow_fake_backend,
        )
        ok = result.status == keys_onboarding.RemovalStatus.REMOVED
        absent = result.status == keys_onboarding.RemovalStatus.ABSENT
        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "venue": venue,
                "status": result.status.value,
                "ok": ok or absent,
                "message": result.message,
                "effect": "changed" if ok else ("unchanged" if absent else "refused"),
                "backend_label": result.backend_label,
            },
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/v1/keys/{venue}/export")
    async def keys_export(venue: str, request: Request) -> Response:
        """Refuse key export; honors operator user-policy before the hard deny.

        Exchange keys never leave the OS keyring over the loopback API.
        When user-policy denies ``key_export``, the typed policy code wins;
        otherwise the hard ``key_export_unsupported`` refuse still fires.
        """

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        missing = _keys_venue_or_404(venue)
        if missing is not None:
            return missing

        decision = user_policy_app.ensure_allowed(s.home, user_policy_app.ACTION_KEY_EXPORT)
        if not decision.ok:
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "ok": False,
                    "effect": "refused",
                    "code": decision.code,
                    "message": decision.message,
                    "action": user_policy_app.ACTION_KEY_EXPORT,
                    "venue": venue,
                },
                status_code=403,
                headers={"Cache-Control": "no-store"},
            )
        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "ok": False,
                "effect": "refused",
                "code": "key_export_unsupported",
                "message": "workstation does not export exchange keys",
                "action": user_policy_app.ACTION_KEY_EXPORT,
                "venue": venue,
            },
            status_code=403,
            headers={"Cache-Control": "no-store"},
        )

    # ---- AI connections (M38.12) ---------------------------------------
    #
    # The user's own model for Krell. Credentials go only to the OS keychain
    # (``krellbot-ai:<id>``) and are never returned, logged or echoed; GET
    # never reads the keychain. Ids in paths must be Krellbot-generated ids.
    # Store calls that touch the keychain (or wait on a store write) run in a
    # worker thread: a keychain unlock prompt must not freeze the loop.

    _AI_REFUSAL_STATUS = {
        "ai_connection_not_found": 404,
        "ai_connections_unreadable": 409,
        "ai_keychain_unavailable": 503,
        "ai_signin_not_found": 404,
        "ai_signin_listener_failed": 503,
        "ai_signin_local_only": 403,
        "ai_chatgpt_local_only": 403,
        "ai_chatgpt_not_chatgpt": 404,
        "ai_chatgpt_account_unknown": 404,
        "ai_chatgpt_signin_required": 409,
        "ai_chatgpt_plan_disabled": 409,
        "ai_chatgpt_client_invalid": 409,
        "ai_chatgpt_state_unreadable": 409,
        "ai_chatgpt_refresh_unavailable": 503,
    }

    def _ai_json(body: dict, status_code: int = 200) -> Response:
        return JSONResponse(
            {"schema_version": SCHEMA_VERSION, **body},
            status_code=status_code,
            headers={"Cache-Control": "no-store"},
        )

    def _ai_refused(exc) -> Response:
        return _ai_json(
            {"ok": False, "effect": "refused", "code": exc.code, "detail": exc.message},
            _AI_REFUSAL_STATUS.get(exc.code, 400),
        )

    def _ai_invalid_body() -> Response:
        from krellbot.ai.connections import ConnectionRefused

        return _ai_refused(ConnectionRefused("ai_body_invalid"))

    def _ai_store(s: _AppState):
        from krellbot.ai.connections import ConnectionStore

        # The tests-only FakeKeyring opt-in is the one the exchange-key routes use.
        return ConnectionStore(s.home, allow_injected_fake_backend=s.keys_allow_fake_backend)

    def _ai_not_found() -> Response:
        return _ai_json(
            {"ok": False, "effect": "refused", "code": "ai_connection_not_found", "detail": "not found"},
            404,
        )

    def _ai_connection_view(conn, active_id: str | None) -> dict:
        from krellbot.ai.connections import is_chatgpt, provider_host
        from krellbot.ai.disclosure import egress_disclosure

        view = {
            "id": conn.id,
            "preset": conn.preset,
            "label": conn.label,
            "format": conn.format,
            "base_url": conn.base_url,
            "host": provider_host(conn.base_url),
            "model": conn.model,
            "auth": conn.auth,
            "capability": conn.capability,
            "created_at": conn.created_at,
            "active": conn.id == active_id,
            "disclosure": egress_disclosure(conn),
        }
        if is_chatgpt(conn):
            from krellbot.ai.oauth import chatgpt_connection_view

            # Plan and sign-in state from ai/chatgpt.json: never a token, never a keychain read.
            view["chatgpt"] = chatgpt_connection_view(home, conn.id)
        return view

    async def _ai_probe_and_record(s: _AppState, store, conn) -> Response:
        """Probe ``conn`` off the event loop, record its capability, and answer."""

        from krellbot.ai.connections import ConnectionRefused, build_adapter, check_endpoint, is_chatgpt
        from krellbot.ai.http import UrllibTransport
        from krellbot.ai.probe import probe
        from krellbot.ai.providers import fetch_model_ids

        transport = s.ai_transport or UrllibTransport()
        try:
            check_endpoint(conn)  # before the keychain is touched
            if is_chatgpt(conn):
                from krellbot.ai.oauth import chatgpt_access_token
                from krellbot.ai.openai_compat import fetch_chatgpt_models

                # The access token, renewed near expiry; a plan-disabled sign-in is refused here.
                access = await asyncio.to_thread(
                    chatgpt_access_token, store, conn, transport=transport, clock=lambda: _app_now(s)
                )
                adapter = build_adapter(conn, access, transport)

                def list_models() -> list[str]:
                    return fetch_chatgpt_models(conn.base_url, access, transport)

            else:
                credential = await asyncio.to_thread(store.credential_for, conn)
                adapter = build_adapter(conn, credential, transport)

                def list_models() -> list[str]:
                    return fetch_model_ids(conn.format, conn.base_url, credential, transport)

        except ConnectionRefused as exc:
            return _ai_refused(exc)
        result = await asyncio.to_thread(probe, conn, adapter, list_models=list_models)
        try:
            # Recorded only while the connection still uses the probed model (a PATCH may have changed it).
            updated = await asyncio.to_thread(store.set_capability, conn.id, result.capability, probed_model=conn.model)
            active = store.active()
        except ConnectionRefused as exc:
            return _ai_refused(exc)
        return _ai_json(
            {
                "ok": True,
                "effect": "changed",
                "connection": _ai_connection_view(updated, active.id if active else None),
                "probe": {
                    "capability": result.capability,
                    "models": result.models,
                    "message": result.message,
                    "error": result.error,
                },
            }
        )

    @app.get("/api/v1/ai/providers")
    async def ai_providers(request: Request) -> Response:
        """List the AI provider presets a connection can start from.

        ``credential`` is ``required``, ``optional`` (custom endpoints) or
        ``not_needed`` (a keyless preset such as Ollama, which refuses a key).
        """

        from krellbot.ai.providers import PRESETS

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        providers = [
            {
                "id": p.id,
                "label": p.label,
                "format": p.format,
                "base_url": p.base_url or None,
                "custom": p.custom,
                "signin": p.signin,
                "lists_models": p.lists_models,
                "credential": "not_needed" if p.keyless else ("optional" if p.custom else "required"),
            }
            for p in PRESETS.values()
        ]
        from krellbot.ai.oauth import chatgpt_saved_accounts

        for provider in providers:
            if provider["signin"] == "chatgpt":
                # Saved ChatGPT accounts with no connection now ("Continue as"); no token, no client id.
                provider["chatgpt_accounts"] = chatgpt_saved_accounts(s.home)
        return _ai_json({"ok": True, "effect": "unchanged", "providers": providers})

    @app.get("/api/v1/ai/brain-guide")
    async def ai_brain_guide(request: Request) -> Response:
        """Serve the brain guide: provider tiers and plain-words notes on model types."""

        from krellbot.ai.brain_guide import guide_view

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        return _ai_json({"ok": True, "effect": "unchanged", "guide": guide_view()})

    @app.get("/api/v1/ai/openrouter/free-models")
    async def ai_openrouter_free_models(request: Request) -> Response:
        """OpenRouter's free models Krell can use, best first, read live from OpenRouter's public list.

        Read only when the person picks the free choice: nothing calls OpenRouter
        for this at startup or in the background. No key is sent. Answers up to
        ten models with ``id``, ``display_name`` and ``context_window``; the
        first three carry ``providers``, the companies serving them (``null``
        when that read failed). A failed list read is 502 with a fixed ``code``
        and ``detail``; OpenRouter's body is never echoed.
        """

        from krellbot.ai.free_models import pick_free_models
        from krellbot.ai.http import UrllibTransport

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        pick = await asyncio.to_thread(pick_free_models, s.ai_transport or UrllibTransport())
        if pick.error is not None:
            return _ai_json(
                {
                    "ok": False,
                    "effect": "refused",
                    "code": pick.error.code,
                    "detail": pick.error.message,
                    "models": [],
                },
                502,
            )
        return _ai_json({"ok": True, "effect": "unchanged", "models": [m.as_dict() for m in pick.models]})

    @app.get("/api/v1/ai/local/ollama")
    async def ai_local_ollama(request: Request) -> Response:
        """Whether Ollama runs on the computer running Krellbot, what it has, and the model to suggest (M42.3).

        Read only when the person picks the local choice: nothing asks Ollama at
        startup or in the background. Reads Ollama's ``/api/version``,
        ``/api/tags`` and ``/api/ps`` at the fixed loopback address
        ``127.0.0.1:11434`` only (no host, port or URL comes from the request),
        with no key, no redirect, no proxy and a capped body
        (``local_ollama.OllamaReader``). With Tailscale remote access on, that
        is still the computer running Krellbot, not the browser's device.

        Always 200. ``running``; ``version`` and ``too_old`` (below 0.8.0, no
        streamed tool calls); ``models``, the installed ones (``name`` and
        ``size`` in bytes; Ollama Cloud models are left out, and so are models
        the model-listing route drops as not chat models, such as embedding
        models); ``total_memory_bytes``; ``recommended``, a guide tag whether
        or not it is installed; ``context_length``, the smallest window Ollama
        reports for its loaded chat models. ``null`` means unknown (not
        running, an unreadable answer, or no chat model loaded); Ollama's body
        is never echoed.
        """

        from krellbot.ai import local_ollama

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        found = await asyncio.to_thread(local_ollama.detect_ollama, s.ai_transport or local_ollama.OllamaReader())
        return _ai_json({"ok": True, "effect": "unchanged", **found.as_dict()})

    @app.get("/api/v1/ai/connections")
    async def ai_connections(request: Request) -> Response:
        """List AI connections and the active one. Never returns or reads a credential."""

        from krellbot.ai.connections import ConnectionRefused

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        store = _ai_store(s)
        try:
            conns = store.list()
            active = store.active()
        except ConnectionRefused as exc:
            return _ai_refused(exc)
        active_id = active.id if active else None
        return _ai_json(
            {
                "ok": True,
                "effect": "unchanged",
                "active": active_id,
                "connections": [_ai_connection_view(c, active_id) for c in conns],
            }
        )

    @app.post("/api/v1/ai/connections")
    async def ai_connections_add(request: Request) -> Response:
        """Add a connection (key to the keychain, metadata to disk), then probe it.

        Body: ``preset``, ``model``, and optionally ``credential``,
        ``base_url`` (custom presets only) and ``label``. A custom endpoint
        with no key is stored as ``auth: "none"``, as a keyless preset
        (Ollama) always is; a key sent with a keyless preset is refused with
        ``ai_credential_not_needed``.
        """

        from krellbot.ai.connections import ConnectionRefused

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return _ai_invalid_body()
        if not isinstance(payload, dict):
            return _ai_invalid_body()
        preset = payload.get("preset")
        model = payload.get("model")
        optional = {name: payload.get(name) for name in ("credential", "base_url", "label")}
        if (
            not isinstance(preset, str)
            or not isinstance(model, str)
            or any(v is not None and not isinstance(v, str) for v in optional.values())
        ):
            return _ai_invalid_body()

        store = _ai_store(s)
        try:
            conn = await asyncio.to_thread(store.add, preset, model=model, **optional)
        except ConnectionRefused as exc:
            return _ai_refused(exc)
        return await _ai_probe_and_record(s, store, conn)

    @app.delete("/api/v1/ai/connections/{conn_id}")
    async def ai_connections_remove(conn_id: str, request: Request) -> Response:
        """Remove a connection and delete its keychain entry.

        A ChatGPT sign-in first revokes its refresh token at OpenAI (M38.23);
        ``revocation`` says whether OpenAI confirmed it, and ``detail``
        explains an unconfirmed one. The tokens are cleared either way.
        """

        from krellbot.ai.connections import ConnectionRefused, is_chatgpt, is_connection_id
        from krellbot.ai.http import UrllibTransport
        from krellbot.ai.models import forget_connection

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        if not is_connection_id(conn_id):
            return _ai_not_found()
        store = _ai_store(s)
        try:
            conn = store.get(conn_id)
            if is_chatgpt(conn):
                from krellbot.ai.oauth import remove_chatgpt_connection

                result = await asyncio.to_thread(
                    remove_chatgpt_connection, store, conn, transport=s.ai_transport or UrllibTransport()
                )
                forget_connection(s.home, conn_id)
                body = {"ok": True, "effect": "changed", "removed": conn_id, "revocation": result.revocation}
                if result.message:
                    body["detail"] = result.message
                return _ai_json(body)
            await asyncio.to_thread(store.remove, conn_id)
        except ConnectionRefused as exc:
            return _ai_refused(exc)
        forget_connection(s.home, conn_id)
        return _ai_json({"ok": True, "effect": "changed", "removed": conn_id})

    @app.patch("/api/v1/ai/connections/{conn_id}")
    async def ai_connections_change_model(conn_id: str, request: Request) -> Response:
        """Change a connection's model, then probe it (M42.2). Answers as the add route does.

        Body: exactly ``{"model": "<id>"}``; any other field is
        ``ai_body_invalid``. The model id is cleaned as the add route cleans
        it; an invalid one is ``ai_model_invalid`` and changes nothing.
        The model change itself never reads, writes or deletes the keychain
        entry, and the credential is never returned. The probe that follows
        uses the credential as the probe route does: a ChatGPT sign-in
        within 300 seconds of expiry is renewed first (a refresh grant to
        auth.openai.com rotates its keychain record before the probe asks
        api.openai.com), and a sign-in OpenAI reports ended is cleared and
        answered 409 ``ai_chatgpt_signin_required``.

        The new model is kept even when its probe fails, as an added
        connection is kept when its first probe fails: the answer is 200
        with ``capability: "failed"`` and the probe's error code, so the
        caller can try the next model. When the probe cannot run (for
        example the key is missing from the keychain, or the sign-in has
        ended), the answer is that refusal and the new model stays
        ``unprobed``. Which connection is active does not change. If
        another change lands while the probe runs, ``connection`` shows the
        newer model, with no capability taken from this probe, while
        ``probe`` still describes the model this request set.
        """

        from krellbot.ai.connections import ConnectionRefused, is_connection_id

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        if not is_connection_id(conn_id):
            return _ai_not_found()
        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return _ai_invalid_body()
        if not isinstance(payload, dict) or set(payload) != {"model"}:
            return _ai_invalid_body()

        store = _ai_store(s)
        try:
            conn = await asyncio.to_thread(store.set_model, conn_id, payload["model"])
        except ConnectionRefused as exc:
            return _ai_refused(exc)
        return await _ai_probe_and_record(s, store, conn)

    @app.post("/api/v1/ai/connections/{conn_id}/signout")
    async def ai_connections_signout(conn_id: str, request: Request) -> Response:
        """Sign a ChatGPT connection out: revoke its refresh token, clear its tokens, keep the connection.

        The account-to-client mapping and this install's host id are kept for
        a later sign-in. The connection is marked unprobed until it signs in
        again.
        """

        from krellbot.ai.connections import ConnectionRefused, is_chatgpt, is_connection_id
        from krellbot.ai.http import UrllibTransport
        from krellbot.ai.oauth import chatgpt_sign_out

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        if not is_connection_id(conn_id):
            return _ai_not_found()
        store = _ai_store(s)
        try:
            conn = store.get(conn_id)
            if not is_chatgpt(conn):
                raise ConnectionRefused("ai_chatgpt_not_chatgpt")
            result = await asyncio.to_thread(
                chatgpt_sign_out, store, conn, transport=s.ai_transport or UrllibTransport()
            )
            updated = await asyncio.to_thread(store.set_capability, conn_id, "unprobed")
            active = store.active()
        except ConnectionRefused as exc:
            return _ai_refused(exc)
        body = {
            "ok": True,
            "effect": "changed",
            "revocation": result.revocation,
            "connection": _ai_connection_view(updated, active.id if active else None),
        }
        if result.message:
            body["detail"] = result.message
        return _ai_json(body)

    @app.post("/api/v1/ai/connections/{conn_id}/welcome")
    async def ai_connections_welcome(conn_id: str, request: Request) -> Response:
        """Record that "You're using your ChatGPT plan" was shown for this connection, so it shows once."""

        from krellbot.ai.connections import ConnectionRefused, is_chatgpt, is_connection_id
        from krellbot.ai.oauth import mark_chatgpt_welcome_shown

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        if not is_connection_id(conn_id):
            return _ai_not_found()
        store = _ai_store(s)
        try:
            if not is_chatgpt(store.get(conn_id)):
                raise ConnectionRefused("ai_chatgpt_not_chatgpt")
            changed = await asyncio.to_thread(mark_chatgpt_welcome_shown, s.home, conn_id)
        except ConnectionRefused as exc:
            return _ai_refused(exc)
        return _ai_json({"ok": True, "effect": "changed" if changed else "unchanged"})

    @app.post("/api/v1/ai/connections/{conn_id}/activate")
    async def ai_connections_activate(conn_id: str, request: Request) -> Response:
        """Make this connection the one Krell uses."""

        from krellbot.ai.connections import ConnectionRefused, is_connection_id

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        if not is_connection_id(conn_id):
            return _ai_not_found()
        try:
            conn = await asyncio.to_thread(_ai_store(s).activate, conn_id)
        except ConnectionRefused as exc:
            return _ai_refused(exc)
        return _ai_json(
            {"ok": True, "effect": "changed", "active": conn.id, "connection": _ai_connection_view(conn, conn.id)}
        )

    @app.post("/api/v1/ai/connections/{conn_id}/probe")
    async def ai_connections_probe(conn_id: str, request: Request) -> Response:
        """Re-run the capability probe and record the result."""

        from krellbot.ai.connections import ConnectionRefused, is_connection_id

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        if not is_connection_id(conn_id):
            return _ai_not_found()
        store = _ai_store(s)
        try:
            conn = store.get(conn_id)
        except ConnectionRefused as exc:
            return _ai_refused(exc)
        return await _ai_probe_and_record(s, store, conn)

    @app.post("/api/v1/ai/models")
    async def ai_models(request: Request) -> Response:
        """List the models a provider offers, for a stored connection or one being set up.

        Body: ``{"connection_id"}`` (the stored key or sign-in is used), or ``{"preset",
        "api_key"?, "base_url"?}`` for a draft. A draft key is used for this request only:
        never stored, logged or returned. Answers ``{"models": [...], "listed": true}``, or
        ``listed: false`` with a ``reason`` when the provider has no list or refuses it.
        """

        from krellbot.ai.connections import ConnectionRefused, ConnectionStore, is_connection_id, validate_base_url
        from krellbot.ai.http import UrllibTransport
        from krellbot.ai.models import list_chat_models, list_for_connection
        from krellbot.ai.providers import PRESETS

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return _ai_invalid_body()
        if not isinstance(payload, dict):
            return _ai_invalid_body()
        transport = s.ai_transport or UrllibTransport()
        connection_id = payload.get("connection_id")
        try:
            if connection_id is not None:
                if set(payload) != {"connection_id"} or not isinstance(connection_id, str):
                    return _ai_invalid_body()
                if not is_connection_id(connection_id):
                    return _ai_not_found()
                store = _ai_store(s)
                conn = await asyncio.to_thread(store.get, connection_id)
                listing = await asyncio.to_thread(
                    list_for_connection, store, conn, transport, clock=lambda: _app_now(s)
                )
            else:
                preset_id = payload.get("preset")
                base_url = payload.get("base_url")
                api_key = payload.get("api_key")
                if (
                    set(payload) - {"preset", "base_url", "api_key"}
                    or not isinstance(preset_id, str)
                    or any(v is not None and not isinstance(v, str) for v in (base_url, api_key))
                ):
                    return _ai_invalid_body()
                preset = PRESETS.get(preset_id)
                if preset is None:
                    raise ConnectionRefused("ai_preset_unknown")
                if preset.custom:
                    if base_url is None:
                        raise ConnectionRefused("ai_endpoint_invalid")
                    url = base_url.rstrip("/")
                    validate_base_url(base_url)
                    validate_base_url(url)
                else:
                    if base_url is not None and base_url.rstrip("/") != preset.base_url:
                        raise ConnectionRefused("ai_endpoint_fixed")
                    url = preset.base_url
                if preset.keyless:
                    # A keyless preset (Ollama) lists with no key; a key sent with it is refused, unread.
                    if api_key is not None and api_key.strip():
                        raise ConnectionRefused("ai_credential_not_needed")
                    key = None
                else:
                    key = ConnectionStore._clean_credential(api_key)
                if key is None and not preset.custom and not preset.keyless:
                    raise ConnectionRefused("ai_credential_required")
                if not preset.lists_models:
                    from krellbot.ai.models import REASON_NO_MODEL_LIST

                    return _ai_json(
                        {
                            "ok": True,
                            "effect": "unchanged",
                            "models": [],
                            "listed": False,
                            "reason": REASON_NO_MODEL_LIST,
                        }
                    )
                listing = await asyncio.to_thread(list_chat_models, preset.format, url, key, transport)
        except ConnectionRefused as exc:
            return _ai_refused(exc)
        if listing.error is not None:
            return _ai_json(
                {
                    "ok": False,
                    "effect": "refused",
                    "code": listing.error.code,
                    "detail": listing.error.message,
                    "models": [],
                    "listed": False,
                },
                502,
            )
        body: dict = {
            "ok": True,
            "effect": "unchanged",
            "models": [m.as_dict() for m in listing.models],
            "listed": listing.listed,
        }
        if not listing.listed:
            body["reason"] = listing.reason
        return _ai_json(body)

    # ---- Sign in with OpenRouter (M38.20) ------------------------------
    #
    # OAuth PKCE through a one-shot listener on 127.0.0.1 (a separate socket,
    # not a route here). The browser polls the status route; the code, the
    # verifier and the key never pass through these routes. Starting is
    # local-only: OpenRouter redirects to 127.0.0.1, which from a remote
    # (tailnet) browser is that device, not this one.

    def _ai_signins(s: _AppState):
        from krellbot.ai.oauth import SigninRegistry

        if s.ai_signins is None:
            s.ai_signins = SigninRegistry()
        return s.ai_signins

    def _ai_signin_view(flow_id: str, status: dict) -> dict:
        body: dict = {"flow_id": flow_id, "state": status["state"]}
        if "connection_id" in status:
            body["connection_id"] = status["connection_id"]
        if "plan" in status:
            body["plan"] = status["plan"]
        if "code" in status:
            body["code"] = status["code"]
            body["detail"] = status["message"]
        return body

    @app.post("/api/v1/ai/signin/openrouter")
    async def ai_signin_openrouter(request: Request) -> Response:
        """Start a sign-in. Body: ``model``. Returns ``flow_id`` and the ``authorize_url`` to open."""

        from krellbot.ai.connections import ConnectionRefused
        from krellbot.ai.http import UrllibTransport
        from krellbot.ai.oauth import SigninRefused, start_openrouter_signin

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        # A server started with Tailscale access admits only tailnet sessions (see remote_scope_put);
        # the peer check is defence in depth for a loopback-only server.
        peer = request.client.host if request.client is not None else None
        if tailnet_access is not None or peer not in ("127.0.0.1", "::1"):
            return _ai_refused(SigninRefused("ai_signin_local_only"))
        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return _ai_invalid_body()
        if not isinstance(payload, dict) or not isinstance(payload.get("model"), str):
            return _ai_invalid_body()
        try:
            flow = await asyncio.to_thread(
                start_openrouter_signin,
                s.home,
                model=payload["model"],
                clock=lambda: _app_now(s),
                transport=s.ai_transport or UrllibTransport(),
                listener_factory=s.ai_signin_listener_factory,
                registry=_ai_signins(s),
                allow_injected_fake_backend=s.keys_allow_fake_backend,
            )
        except (ConnectionRefused, SigninRefused) as exc:
            return _ai_refused(exc)
        return _ai_json({"ok": True, "effect": "changed", "flow_id": flow.id, "authorize_url": flow.authorize_url})

    # ---- Sign in with ChatGPT (M38.23) ---------------------------------
    #
    # Same shape as OpenRouter's: a one-shot listener on 127.0.0.1 (not a
    # route here), the shared status and cancel routes, local-only start. The
    # browser gets the listener's launch address, which redirects to OpenAI;
    # codes, tokens and the authorize URL (which may carry id_token_hint)
    # never pass through these routes.

    @app.post("/api/v1/ai/signin/chatgpt")
    async def ai_signin_chatgpt(request: Request) -> Response:
        """Start Continue with ChatGPT.

        Body: ``model`` for a new connection, optionally with ``account`` (a
        saved account's id: "Continue as", reusing its issued client) or
        ``retry: true`` ("Try again" after OpenAI refused a first
        registration's code), or ``connection_id`` to sign that connection in
        again.
        """

        from krellbot.ai.connections import ConnectionRefused
        from krellbot.ai.http import UrllibTransport
        from krellbot.ai.oauth import SigninRefused, start_chatgpt_signin

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        peer = request.client.host if request.client is not None else None
        if tailnet_access is not None or peer not in ("127.0.0.1", "::1"):
            return _ai_refused(SigninRefused("ai_chatgpt_local_only"))
        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return _ai_invalid_body()
        if not isinstance(payload, dict):
            return _ai_invalid_body()
        model, connection_id, account = payload.get("model"), payload.get("connection_id"), payload.get("account")
        if any(v is not None and not isinstance(v, str) for v in (connection_id, account)):
            return _ai_invalid_body()
        if connection_id is not None and account is not None:
            return _ai_invalid_body()
        if connection_id is None and not isinstance(model, str):
            return _ai_invalid_body()
        retry = payload.get("retry", False)
        if not isinstance(retry, bool):
            return _ai_invalid_body()
        try:
            flow = await asyncio.to_thread(
                start_chatgpt_signin,
                s.home,
                model=model if isinstance(model, str) else None,
                clock=lambda: _app_now(s),
                transport=s.ai_transport or UrllibTransport(),
                listener_factory=s.ai_signin_listener_factory,
                registry=_ai_signins(s),
                connection_id=connection_id,
                account=account,
                retry=retry,
                allow_injected_fake_backend=s.keys_allow_fake_backend,
            )
        except (ConnectionRefused, SigninRefused) as exc:
            return _ai_refused(exc)
        return _ai_json({"ok": True, "effect": "changed", "flow_id": flow.id, "authorize_url": flow.authorize_url})

    @app.get("/api/v1/ai/signin/{flow_id}")
    async def ai_signin_status(flow_id: str, request: Request) -> Response:
        """A sign-in's state: ``waiting``, ``connected`` (with ``connection_id``), ``failed`` or ``expired``."""

        from krellbot.ai.oauth import SigninRefused, signin_status

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        try:
            status = signin_status(flow_id, registry=_ai_signins(s))
        except SigninRefused as exc:
            return _ai_refused(exc)
        return _ai_json({"ok": True, "effect": "unchanged", **_ai_signin_view(flow_id, status)})

    @app.delete("/api/v1/ai/signin/{flow_id}")
    async def ai_signin_cancel(flow_id: str, request: Request) -> Response:
        """Cancel a sign-in still waiting for OpenRouter: its listener closes and it can never add a connection.

        A sign-in whose callback already arrived, or that finished, is left
        alone; the reply says ``cancelled: false`` with its current state.
        """

        from krellbot.ai.oauth import SigninRefused, cancel_signin

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        try:
            cancelled, status = cancel_signin(flow_id, registry=_ai_signins(s))
        except SigninRefused as exc:
            return _ai_refused(exc)
        return _ai_json(
            {
                "ok": True,
                "effect": "changed" if cancelled else "unchanged",
                "cancelled": cancelled,
                **_ai_signin_view(flow_id, status),
            }
        )

    # ---- Krell (M38.15) ---------------------------------------------------
    #
    # Krell's conversation loop runs in the engine (krellbot.agent.krell_loop)
    # on the user's own model. The streaming routes are POSTs behind the full
    # state-change gate (session, CSRF, loopback origin); the conversation GET
    # needs the session. A confirm token reaches the agent tool core only from
    # ``POST /api/v1/krell/confirm``: the human's button, never the model.
    # Provider and tool calls run in a worker thread so a slow model cannot
    # freeze the API.

    _KRELL_SSE_HEADERS = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
    _KRELL_END = object()

    def _krell_factory(s: _AppState):
        """Build Krell's core, ledger and loop factory once per app; return the factory."""

        if s.krell_loop_factory is None:
            from krellbot.agent.confirm import ConfirmLedger
            from krellbot.agent.conversation_store import ConversationStore
            from krellbot.agent.krell_loop import KrellLoop, build_krell_core

            def clock() -> float:
                # The app clock (tests inject one), read at call time; ledger and core share it.
                return float(s.clock()) if s.clock is not None else time.time()

            s.krell_ledger = ConfirmLedger(clock=clock)
            s.krell_core = build_krell_core(s.home, clock=clock, ledger=s.krell_ledger)
            s.krell_lock = threading.Lock()

            def factory():
                return KrellLoop(
                    s.home,
                    core=s.krell_core,
                    store=ConversationStore(s.home, clock=clock),
                    connections=_ai_store(s),
                    clock=clock,
                    transport=s.ai_transport,
                    ledger=s.krell_ledger,
                )

            s.krell_loop_factory = factory
        return s.krell_loop_factory

    def _krell_json(body: dict, status_code: int = 200) -> Response:
        return JSONResponse(
            {"schema_version": SCHEMA_VERSION, **body},
            status_code=status_code,
            headers={"Cache-Control": "no-store"},
        )

    def _krell_refused(code: str, status_code: int) -> Response:
        from krellbot.agent.krell_loop import MESSAGES

        return _krell_json({"ok": False, "effect": "refused", "code": code, "detail": MESSAGES[code]}, status_code)

    def _krell_invalid_body() -> Response:
        from krellbot.agent.krell_loop import CODE_BODY_INVALID

        return _krell_refused(CODE_BODY_INVALID, 400)

    async def _krell_body(request: Request) -> dict | None:
        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return None
        return payload if isinstance(payload, dict) else None

    def _krell_sse(s: _AppState, open_events: Callable) -> Response:
        """Stream one Krell generator as SSE frames (the ``_format_sse`` style of ``/api/v1/events``).

        One worker thread owns the generator from first event to close, and
        holds ``krell_lock`` while it runs: a second Krell stream meanwhile
        gets ``krell_busy``. If the client goes away, the worker stops after
        its current event and closes the generator.
        """

        from krellbot.agent.krell_loop import busy_events, internal_error_events

        factory = _krell_factory(s)
        lock = s.krell_lock

        async def _emit():
            loop = asyncio.get_running_loop()
            queue: asyncio.Queue = asyncio.Queue()
            stop = threading.Event()

            def push(item: object) -> None:
                with contextlib.suppress(RuntimeError):  # the event loop is already closed
                    loop.call_soon_threadsafe(queue.put_nowait, item)

            def work() -> None:
                try:
                    if not lock.acquire(blocking=False):
                        for event in busy_events():
                            push(event)
                        return
                    try:
                        events = open_events(factory())
                        try:
                            for event in events:
                                push(event)
                                if stop.is_set():
                                    break
                        finally:
                            events.close()
                    finally:
                        lock.release()
                except Exception:  # noqa: BLE001 — the stream still ends with a typed error and done.
                    for event in internal_error_events():
                        push(event)
                finally:
                    push(_KRELL_END)

            worker = loop.run_in_executor(None, work)
            try:
                count = 0
                while True:
                    item = await queue.get()
                    if item is _KRELL_END:
                        break
                    count += 1
                    yield _format_sse(event_id=str(count), event_name=item["type"], data_payload=item)
                await worker
            finally:
                stop.set()

        return StreamingResponse(_emit(), media_type="text/event-stream", headers=_KRELL_SSE_HEADERS)

    @app.get("/api/v1/krell/conversation")
    async def krell_conversation(request: Request) -> Response:
        """The stored conversation: ``{messages, profile, budget, connection, disclosure}``. No keychain read."""

        from krellbot.agent.krell_loop import CODE_STORE_UNAVAILABLE
        from krellbot.storage.database import StoreError

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        factory = _krell_factory(s)
        try:
            body = await asyncio.to_thread(lambda: factory().conversation())
        except StoreError:
            return _krell_refused(CODE_STORE_UNAVAILABLE, 503)
        return _krell_json({"ok": True, "effect": "unchanged", **body})

    @app.delete("/api/v1/krell/conversation")
    async def krell_conversation_clear(request: Request) -> Response:
        """Clear the conversation and every pending confirm ticket (usage rows stay for the month)."""

        from krellbot.agent.krell_loop import CODE_BUSY, CODE_STORE_UNAVAILABLE
        from krellbot.storage.database import StoreError

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        factory = _krell_factory(s)
        lock = s.krell_lock
        if not lock.acquire(blocking=False):
            return _krell_refused(CODE_BUSY, 409)
        try:
            await asyncio.to_thread(lambda: factory().clear())
        except StoreError:
            return _krell_refused(CODE_STORE_UNAVAILABLE, 503)
        finally:
            lock.release()
        return _krell_json({"ok": True, "effect": "changed"})

    _KRELL_USAGE_WINDOWS = ("today_start", "month_start")
    # Window starts are whole Unix seconds, written as plain digits, up to the year 9999.
    _KRELL_USAGE_START = re.compile(r"[0-9]{1,12}")
    _KRELL_USAGE_MAX_START = 253_402_300_799

    @app.get("/api/v1/krell/usage")
    async def krell_usage(request: Request) -> Response:
        """Settings → Usage (M39.8): Krell's provider calls since two starts, by connection and model.

        ``today_start`` and ``month_start`` are Unix seconds the browser works
        out (local midnight today, the local first of the month), so the
        engine stays timezone-free. Each window lists, per connection and
        model, the tokens the provider reported, how many calls it reported and
        how many it did not (their tokens are unknown: ``null``, never 0). The
        token budget rides along; it counts reported tokens only. Reads the
        conversation store and the connection file: never the keychain, never
        a provider. Usage stays on this computer.
        """

        from dataclasses import asdict

        from krellbot.agent import budget as token_budget
        from krellbot.agent.conversation_store import ConversationStore
        from krellbot.ai.connections import ConnectionRefused
        from krellbot.storage.database import StoreError

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        starts: dict[str, int] = {}
        for name in _KRELL_USAGE_WINDOWS:
            values = request.query_params.getlist(name)
            raw = values[0] if len(values) == 1 else ""
            start = int(raw) if _KRELL_USAGE_START.fullmatch(raw) else -1
            if not 0 <= start <= _KRELL_USAGE_MAX_START:
                return _krell_json(
                    {
                        "ok": False,
                        "effect": "refused",
                        "code": "krell_usage_window_invalid",
                        "detail": "today_start and month_start must each be one whole number of Unix seconds.",
                    },
                    400,
                )
            starts[name] = start

        def read() -> dict:
            store = ConversationStore(s.home, clock=lambda: _app_now(s))
            try:
                labels = {conn.id: conn.label for conn in _ai_store(s).list()}
            except ConnectionRefused:
                labels = {}
            windows = {}
            for key, name in (("today", "today_start"), ("month", "month_start")):
                groups = [
                    {**group, "connection_label": labels.get(group["connection_id"] or "")}
                    for group in store.usage_summary(since=starts[name])
                ]
                windows[key] = {
                    "start": starts[name],
                    "unreported_calls": sum(group["unreported_calls"] for group in groups),
                    "models": groups,
                }
            agents = user_policy_app.load_policy(s.home).agents
            budget = token_budget.check(store, agents, now=_app_now(s))
            return {**windows, "budget": asdict(budget)}

        try:
            body = await asyncio.to_thread(read)
        except StoreError:
            from krellbot.agent.krell_loop import CODE_STORE_UNAVAILABLE

            return _krell_refused(CODE_STORE_UNAVAILABLE, 503)
        return _krell_json({"ok": True, "effect": "unchanged", **body})

    @app.post("/api/v1/krell/start")
    async def krell_start(request: Request) -> Response:
        """SSE: the egress disclosure and the opening, from the engine. No provider call."""

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        return _krell_sse(s, lambda krell: krell.start())

    @app.post("/api/v1/krell/messages")
    async def krell_messages(request: Request) -> Response:
        """SSE: the person's message ``{text}``, then one Krell turn."""

        from krellbot.agent.krell_loop import valid_message

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        payload = await _krell_body(request)
        text = payload.get("text") if payload is not None else None
        if not valid_message(text):
            return _krell_invalid_body()
        return _krell_sse(s, lambda krell: krell.send(text))

    @app.post("/api/v1/krell/confirm")
    async def krell_confirm(request: Request) -> Response:
        """SSE: the person's Confirm or Not now ``{ticket_id, decision}`` on a confirm card.

        The only route that hands a confirm token to the agent tool core. A
        missing, empty or malformed ticket is refused here; it never becomes a
        token (absent is ``None``, never ``""``).
        """

        from krellbot.agent.krell_loop import DECISIONS, token_or_none

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        payload = await _krell_body(request)
        if payload is None:
            return _krell_invalid_body()
        token = token_or_none(payload.get("ticket_id"))
        decision = payload.get("decision")
        if token is None or decision not in DECISIONS:
            return _krell_invalid_body()
        return _krell_sse(s, lambda krell: krell.resolve_confirm(token, decision))

    @app.post("/api/v1/krell/profile")
    async def krell_profile(request: Request) -> Response:
        """SSE: the person's mode ``{mode}`` (standard or advanced), then one Krell turn in that mode."""

        from krellbot.agent.krell_loop import MODES

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        payload = await _krell_body(request)
        mode = payload.get("mode") if payload is not None else None
        if mode not in MODES:
            return _krell_invalid_body()
        return _krell_sse(s, lambda krell: krell.set_mode(mode))

    # ---- operator user policy (M22.2) ---------------------------------

    @app.get("/api/v1/user-policy")
    async def get_user_policy(request: Request) -> Response:
        """Return the operator user-policy snapshot (defaults if missing).

        An invalid file reads as the fail-closed snapshot the engine enforces,
        with ``code`` ``user_policy_invalid`` and the engine's message, so the
        editor never shows that snapshot as the operator's choice. ``digest``
        names the exact file bytes the snapshot came from (``absent`` for no
        file); an editor sends it back as ``expected_digest`` when it saves.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        # One read of the file, so the snapshot and its digest always match.
        read = user_policy_app.read_policy(s.home)
        out: dict = {
            "schema_version": SCHEMA_VERSION,
            "ok": True,
            "effect": "unchanged",
            "code": user_policy_app.CODE_POLICY_INVALID if read.invalid else user_policy_app.CODE_OK,
            "policy": read.policy.to_dict(),
            "path": user_policy_app.POLICY_FILENAME,
            "digest": read.digest,
        }
        if read.invalid:
            out["message"] = user_policy_app.MESSAGE_INVALID
        return JSONResponse(out, status_code=200, headers={"Cache-Control": "no-store"})

    @app.put("/api/v1/user-policy")
    async def put_user_policy(request: Request) -> Response:
        """Replace the operator user-policy file; audits the change.

        With ``expected_digest`` (the ``digest`` a GET returned), the save is
        refused with 409 ``user_policy_changed``, and nothing is written, if
        the file changed since that read; a successful save then also returns
        the new file's ``digest``. Without it, the file is replaced as before.
        """

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        has_digest = "expected_digest" in payload
        expected_digest = payload.get("expected_digest")
        if has_digest and not isinstance(expected_digest, str):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        if "policy" in payload:
            body = payload["policy"]
        elif has_digest:
            # An unwrapped policy carries the digest beside its own fields.
            body = {key: value for key, value in payload.items() if key != "expected_digest"}
        else:
            body = payload
        now = _app_now(s)
        # No await between the digest check and the write: no other request runs in between.
        result = user_policy_app.save_policy(s.home, body, clock=lambda: now, expected_digest=expected_digest)
        if result.code == user_policy_app.CODE_POLICY_CHANGED:
            status = 409
        else:
            status = 200 if result.ok else 400
        out: dict = {
            "schema_version": SCHEMA_VERSION,
            "ok": result.ok,
            "code": result.code,
            "message": result.message,
            "effect": "changed"
            if result.code == user_policy_app.CODE_POLICY_UPDATED
            else ("unchanged" if result.ok else "refused"),
        }
        if result.policy is not None:
            out["policy"] = result.policy.to_dict()
        if has_digest and result.digest is not None:
            out["digest"] = result.digest
        return JSONResponse(out, status_code=status, headers={"Cache-Control": "no-store"})

    # ---- MCP client setup (M38.10) --------------------------------------

    @app.get("/api/v1/agents/mcp-setup")
    async def get_mcp_setup(request: Request) -> Response:
        """How an MCP client launches ``krellbot mcp`` here, for the setup snippets.

        Only the command, its args and ``KRELLBOT_HOME``; ``claude_code`` is
        the Claude Code line built from them, quoted for this computer's shell.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        command, args = _mcp_launch()
        home = str(s.home.absolute())
        claude_code = _claude_code_line(command, args, home, windows=sys.platform == "win32")
        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "ok": True,
                "effect": "unchanged",
                "command": command,
                "args": args,
                "env": {"KRELLBOT_HOME": home},
                "claude_code": claude_code,
            },
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    # ---- strategy drafts (NS08a) --------------------------------------

    def _resolve_pack_field(payload: dict, body: bytes) -> tuple[dict | None, Response | None]:
        """Return ``(pack, None)`` or ``(None, bad_request)``.

        ``payload`` was read from ``body``, keeping only the last value of a field
        that one object names twice. The same bytes are read again with the
        repeated-key check of the forecast pack routes, which refuses that
        (ADR 0720). The check needs a level or two more than the first read, so
        text nested just short of that read's limit is refused unchecked.
        """

        if not isinstance(payload, dict):
            return None, JSONResponse({"detail": "invalid body"}, status_code=400)
        raw = payload.get("pack")
        if not isinstance(raw, dict):
            return None, JSONResponse({"detail": "invalid body"}, status_code=400)
        try:
            json.loads(body, object_pairs_hook=_predictions._unique_keys)
        except ValueError:
            refusal = "The same field appears twice. Keep one value for each field, then save."
            return None, JSONResponse({"detail": refusal}, status_code=400)
        except RecursionError:
            refusal = "This text is nested too deeply to check. Use fewer nested levels, then save."
            return None, JSONResponse({"detail": refusal}, status_code=400)
        return raw, None

    @app.post("/api/v1/strategies/drafts")
    async def create_draft(request: Request) -> Response:
        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        pack, err = _resolve_pack_field(payload, await request.body())
        if err is not None:
            return err

        try:
            summary = _draft_service(s).create(pack)
        except RevisionChanged as exc:
            return _revision_changed(exc)
        except RevisionUnreadable as exc:
            return _revision_unreadable(exc)
        except ValueError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=400)
        return JSONResponse(summary, status_code=200)

    @app.put("/api/v1/strategies/drafts/{revision_id}")
    async def edit_draft(request: Request, revision_id: str) -> Response:
        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        pack, err = _resolve_pack_field(payload, await request.body())
        if err is not None:
            return err

        try:
            summary = _draft_service(s).edit(revision_id, pack)
        except RevisionChanged as exc:
            return _revision_changed(exc)
        except RevisionUnreadable as exc:
            return _revision_unreadable(exc)
        except RevisionNotFound:
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": "draft_not_found",
                    "message": f"draft {revision_id} not found",
                },
                status_code=404,
            )
        except StrategyIdMismatch as exc:
            # F3 — pack strategy id differs from the parent's strategy
            # id. Catching this before the generic ``ValueError``
            # branch keeps the 400 mapping for the other errors.
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": "strategy_id_mismatch",
                    "message": str(exc),
                },
                status_code=409,
            )
        except ValueError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=400)
        return JSONResponse(summary, status_code=200)

    @app.post("/api/v1/strategies/drafts/{revision_id}/validate")
    async def validate_draft(request: Request, revision_id: str) -> Response:
        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        # Body is optional. Eat it so a trailing JSON parse error does
        # not 400 a valid request.
        try:
            await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            pass

        try:
            summary = _draft_service(s).validate(revision_id)
        except RevisionChanged as exc:
            return _revision_changed(exc)
        except RevisionUnreadable as exc:
            return _revision_unreadable(exc)
        except RevisionNotFound:
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": "draft_not_found",
                    "message": f"draft {revision_id} not found",
                },
                status_code=404,
            )
        return JSONResponse(summary, status_code=200)

    @app.get("/api/v1/strategies/drafts/{revision_id}")
    async def get_draft(request: Request, revision_id: str) -> Response:
        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        try:
            summary = _draft_service(s).get(revision_id, checked=True)
        except RevisionChanged as exc:
            return _revision_changed(exc)
        except RevisionUnreadable as exc:
            return _revision_unreadable(exc)
        if summary is None:
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": "draft_not_found",
                    "message": f"draft {revision_id} not found",
                },
                status_code=404,
            )
        return JSONResponse(summary, status_code=200)

    @app.post("/api/v1/strategies/drafts/{revision_id}/editor")
    async def save_draft_editor(request: Request, revision_id: str) -> Response:
        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        if not isinstance(payload, dict) or not isinstance(payload.get("editor"), dict):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        try:
            summary = _draft_service(s).save_editor(revision_id, payload["editor"])
        except RevisionChanged as exc:
            return _revision_changed(exc)
        except RevisionUnreadable as exc:
            return _revision_unreadable(exc)
        except RevisionNotFound:
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": "draft_not_found",
                    "message": f"draft {revision_id} not found",
                },
                status_code=404,
            )
        except (TypeError, ValueError) as exc:
            return JSONResponse({"detail": str(exc)}, status_code=400)
        return JSONResponse(summary, status_code=200)

    @app.get("/api/v1/strategies/drafts")
    async def list_drafts(request: Request) -> Response:
        """List every owned revision the user has saved locally.

        Read-only walk of ``<home>/drafts`` behind the same
        session/loopback gate as ``GET
        /api/v1/strategies/drafts/{revision_id}``. Rows are one summary
        per revision (newest first); a revision whose stored bytes or
        meta fail to parse is skipped rather than failing the request.
        Imported packs that never became an owned revision live under
        ``<home>/packs`` and never appear here. Nothing is armed,
        rewritten, or state-changed by this route.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        rows = _draft_service(s).list_owned_summaries()
        body = {"schema_version": SCHEMA_VERSION, "drafts": rows}
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/strategies/running-revision")
    async def running_revision(request: Request) -> Response:
        """The saved revision the armed record on ``venue`` and ``pair`` runs.

        Same session/loopback gate as the other draft reads (``_gate_get``),
        no CSRF. ``venue`` and ``pair`` are required, each once (400
        ``invalid_request``); no record armed on exactly that venue and pair
        is 404 ``not_armed``. The answer is ``{schema_version, venue, pair,
        mode, pack_id, revision_id, reason}``: ``revision_id`` is the library
        revision whose exact bytes the record runs
        (``StrategyDraftService.running_revision_id``), or ``null`` with
        ``reason`` ``"not a saved revision"``. The strategy comparison diffs a
        draft against it. ``GET /api/v1/paper/armed`` keeps its closed row
        shape; this route never names the pack path, its hash, cash, cap or
        stop. A damaged ``config.json`` is 500 ``armed_records_unreadable``
        with a fixed message. Read-only for paper and live records alike: it
        changes no arm, config, journal, draft or order, and creates nothing
        in the home. Every file it reads (``config.json``, the armed file, the
        stored revision) is read in a worker thread, so a slow disk never
        holds the event loop.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        def refused(status_code: int, code: str, message: str) -> Response:
            return JSONResponse(
                {"schema_version": SCHEMA_VERSION, "code": code, "message": message},
                status_code=status_code,
                headers={"Cache-Control": "no-store"},
            )

        def unreadable() -> Response:
            return refused(500, "armed_records_unreadable", "Krellbot could not read the armed records.")

        venues = request.query_params.getlist("venue")
        pairs = request.query_params.getlist("pair")
        if len(venues) > 1 or len(pairs) > 1:
            # Never pick one of two names: answer only for the record named.
            return refused(400, "invalid_request", "send venue and pair once")
        venue = (venues[0] if venues else "").strip()
        pair = (pairs[0] if pairs else "").strip()
        if not venue or not pair:
            return refused(400, "invalid_request", "send venue and pair")
        try:
            config = await asyncio.to_thread(kb_config.load_config, s.home)
        except (OSError, ValueError, ArithmeticError, RecursionError):
            return unreadable()
        if config.unread_file:
            return unreadable()
        record = kb_config.find_armed(config, venue, pair)
        if record is None:
            if config.unread_numbers or kb_config.unread_market(config, venue, pair):
                return unreadable()
            return refused(404, "not_armed", f"not armed: {venue} {pair}")
        try:
            # Reads and hashes the armed file and the stored revision (bounded, regular files only).
            revision_id = await asyncio.to_thread(
                _draft_service(s).running_revision_id, record.pack_path, record.pack_sha256
            )
        except ValueError:
            # A pack path no file can have (an embedded NUL, a lone surrogate).
            revision_id = None
        body = {
            "schema_version": SCHEMA_VERSION,
            "venue": record.venue,
            "pair": record.pair,
            "mode": record.mode,
            "pack_id": record.pack_id,
            "revision_id": revision_id,
            "reason": None if revision_id is not None else NOT_A_SAVED_REVISION,
        }
        try:
            return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})
        except ValueError:
            # A stored field no UTF-8 answer can carry (a lone surrogate).
            return unreadable()

    # ---- strategy bundles (M31.4) ----------------------------------------
    #
    # Export is a read behind ``_gate_get``. The dry run and the commit sit
    # behind ``_gate_state_change`` and read a bounded raw body: the bundle
    # file's own bytes, untrusted. Only the commit writes, and only new
    # drafts through the draft store (``application.strategy_bundle``).
    # After the gate and the body bound, ``_run_bundle_import`` admits one
    # dry run or commit of this app to the default thread pool at a time.

    def _bundle_refusal(refused) -> Response:
        return JSONResponse(refused.to_dict(), status_code=refused.status, headers={"Cache-Control": "no-store"})

    async def _run_bundle_import(s: _AppState, work: Callable[..., dict], *args, **kwargs) -> dict:
        """Run one strategy-file dry run or commit in the default thread pool, or refuse it at once.

        Every ``asyncio.to_thread`` route shares that pool (``positions.close``
        among them), so admission is decided here, on the event loop, before
        anything is handed to it: while this app has a dry run or commit
        there, another raises ``BundleRefused("import_in_progress")`` (409)
        and takes no worker. The engine's own lock still orders imports, and
        no request of this app waits for it in a worker.

        The place is given back when the job's thread is done, whether it
        answered or raised. A request cancelled while its job runs does not
        give it back early: the job is shielded and keeps its place until its
        thread is done, so no second job waits in the pool behind it. Another
        app on the same home in this process has its own place; its job
        waits for the engine's lock in a worker of its own loop's pool.
        """

        from krellbot.application import strategy_bundle as bundle_app

        if s.bundle_import_running:
            raise bundle_app.BundleRefused("import_in_progress")
        job = asyncio.ensure_future(asyncio.to_thread(work, *args, **kwargs))
        s.bundle_import_running = True

        def give_back(_job: asyncio.Future) -> None:
            s.bundle_import_running = False

        job.add_done_callback(give_back)
        return await asyncio.shield(job)

    def _bundle_failed(code: str, message: str) -> Response:
        # Never the exception text (CodeQL: information exposure).
        body = {"schema_version": SCHEMA_VERSION, "ok": False, "code": code, "message": message}
        return JSONResponse(body, status_code=500, headers={"Cache-Control": "no-store"})

    async def _bounded_bundle_body(request: Request, limit: int) -> bytes | None:
        """The request body, or ``None`` once it is longer than ``limit`` bytes."""

        declared = request.headers.get("content-length", "")
        if declared.isascii() and declared.isdigit():
            digits = declared.lstrip("0")
            # Counted before int(): a length of thousands of digits is too large, never a crash.
            if len(digits) > len(str(limit)) or int(digits or "0") > limit:
                return None
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > limit:
                return None
            body.extend(chunk)
        return bytes(body)

    @app.get("/api/v1/strategies/drafts/{revision_id}/download")
    async def download_saved_revision(request: Request, revision_id: str) -> Response:
        """One saved revision's exact stored bytes, as a file; read-only (ADR 1010).

        Their SHA-256 is ``revision_id``, which the browser checks before it saves them.
        """

        from krellbot.application import strategy_bundle as bundle_app

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        try:
            body = await asyncio.to_thread(bundle_app.revision_download, s.home, revision_id)
        except bundle_app.BundleRefused as refused:
            return _bundle_refusal(refused)
        except Exception:  # noqa: BLE001 — any failure reads "unavailable", never its text.
            return _bundle_failed("revision_unavailable", "Krellbot could not read this saved revision.")
        return Response(
            content=body,
            media_type="application/json",
            headers={"Cache-Control": "no-store", "Content-Disposition": 'attachment; filename="pack.json"'},
        )

    @app.get("/api/v1/strategies/bundles/{strategy_id}")
    async def export_strategy_bundle(request: Request, strategy_id: str) -> Response:
        """Download one owned strategy as a bundle file (schema ``"1"``); read-only."""

        from krellbot.application import strategy_bundle as bundle_app

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        safe_id = bundle_app.safe_strategy_id(strategy_id)
        if safe_id is None:
            return _bundle_refusal(bundle_app.BundleRefused("invalid_strategy_id"))
        try:
            body = await asyncio.to_thread(bundle_app.export_bundle, s.home, safe_id, jobs=s.jobs)
        except bundle_app.BundleRefused as refused:
            return _bundle_refusal(refused)
        except Exception:  # noqa: BLE001 — any failure reads "unavailable", never its text.
            return _bundle_failed("bundle_unavailable", "Krellbot could not build this strategy file.")
        return Response(
            content=body,
            media_type="application/json",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'attachment; filename="{bundle_app.export_filename(safe_id)}"',
            },
        )

    @app.post("/api/v1/strategies/bundles/dry-run")
    async def dry_run_strategy_bundle(request: Request) -> Response:
        """Report what importing the posted bundle would do; writes nothing.

        While this app runs another dry run or commit, 409
        ``import_in_progress`` at once (``_run_bundle_import``).
        """

        from krellbot.application import strategy_bundle as bundle_app

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        body = await _bounded_bundle_body(request, bundle_app.MAX_BUNDLE_BYTES)
        if body is None:
            return _bundle_refusal(bundle_app.BundleRefused("bundle_too_large"))
        try:
            report = await _run_bundle_import(s, bundle_app.dry_run, s.home, body)
        except bundle_app.BundleRefused as refused:
            return _bundle_refusal(refused)
        except Exception:  # noqa: BLE001 — any failure reads "unavailable", never its text.
            return _bundle_failed("bundle_unavailable", "Krellbot could not read this strategy file.")
        return JSONResponse(report, status_code=200, headers={"Cache-Control": "no-store"})

    @app.post("/api/v1/strategies/bundles/commit")
    async def commit_strategy_bundle(request: Request) -> Response:
        """Create the reviewed plan's new drafts from the posted bundle, and nothing else.

        The ``X-Krellbot-Import-Plan`` header must carry the ``plan_sha256``
        the dry run of these same bytes returned, and the plan must still
        hold (409 ``confirmation_required`` / ``plan_changed`` otherwise).
        While this app runs another dry run or commit, 409
        ``import_in_progress`` at once and nothing is written.
        A commit that stops part way is 500 ``bundle_import_incomplete``,
        answered from the disk just after the step that failed: the drafts it
        saved, those already here, the revisions with no file in the drafts
        folder, and those whose file is not a complete draft or that could not
        be checked because the folder could not be read.
        """

        from krellbot.application import strategy_bundle as bundle_app

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied
        body = await _bounded_bundle_body(request, bundle_app.MAX_BUNDLE_BYTES)
        if body is None:
            return _bundle_refusal(bundle_app.BundleRefused("bundle_too_large"))
        plan = request.headers.get(bundle_app.PLAN_HEADER, "")
        try:
            result = await _run_bundle_import(s, bundle_app.commit, s.home, body, plan_sha256=plan)
        except bundle_app.BundleRefused as refused:
            return _bundle_refusal(refused)
        except Exception:  # noqa: BLE001 — the commit reports its own writes; this is before any.
            return _bundle_failed("bundle_unavailable", "Krellbot could not import this strategy file.")
        return JSONResponse(result, status_code=200 if result["ok"] else 500, headers={"Cache-Control": "no-store"})

    # ---- research result download (lane E) ------------------------------

    @app.get("/api/v1/jobs/{job_id}/result/download")
    async def download_job_result(request: Request, job_id: str) -> Response:
        """Return the canonical receipt bytes for ``job_id`` as a download.

        The route uses ``_gate_get`` so a session is required; no CSRF
        since it is a read. The body is the byte-identical canonical
        UTF-8 JSON of ``legacy_receipt`` so a workstation ``Save As``
        yields the exact bytes the runner shipped. A missing or non-
        succeeded job is 404 with the same closed shape the inline
        result route uses.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        snap = s.jobs.get(job_id)
        if snap is None:
            return JSONResponse(
                {"code": JOB_ERROR_NOT_FOUND, "message": "job not found"},
                status_code=404,
            )
        if snap.state != "succeeded":
            return JSONResponse(
                {"code": JOB_ERROR_RESULT_UNAVAILABLE},
                status_code=404,
            )
        result = s.jobs.result_for(job_id)
        if result is None or "legacy_receipt" not in result:
            return JSONResponse(
                {"code": JOB_ERROR_RESULT_UNAVAILABLE},
                status_code=404,
            )
        receipt = result["legacy_receipt"]
        if not isinstance(receipt, dict):
            return JSONResponse(
                {"code": JOB_ERROR_RESULT_UNAVAILABLE},
                status_code=404,
            )
        # ``canonical_receipt_bytes`` is the single source of truth for
        # the wire shape; using it keeps the inline route and the
        # download byte-identical.
        from krellbot.api.jobs import canonical_receipt_bytes

        body = canonical_receipt_bytes(receipt)
        return Response(
            content=body,
            media_type="application/json",
            headers={
                "Content-Disposition": 'attachment; filename="research-result.json"',
                "Cache-Control": "no-store",
            },
        )

    @app.get("/api/v1/jobs/{job_id}/result/window/download")
    async def download_job_window(request: Request, job_id: str) -> Response:
        """Return a saved backtest's receipt with its exact scored window as a download (ADR 0718).

        The canonical download's session gate (``_gate_get``); read-only, and
        it takes no query. The body is the stored receipt with
        ``export_schema``, ``from_ms`` and ``to_ms`` added, from the job's own
        records only when they agree (``research_window.exact_window``, in a
        worker thread). A job with no backtest result is
        ``result_unavailable``, as the canonical download answers it. Every
        refusal has fixed words; every answer past the gate is ``no-store``.
        Nothing is written.
        """

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        no_store = {"Cache-Control": "no-store"}

        def refused(code: str) -> JSONResponse:
            status, message = research_window.REFUSALS[code]
            return JSONResponse({"code": code, "message": message}, status_code=status, headers=no_store)

        if request.url.query:
            return refused(research_window.CODE_INVALID_REQUEST)
        if s.jobs.get(job_id) is None:
            return refused(JOB_ERROR_NOT_FOUND)

        def checked() -> tuple[bytes | None, str | None]:
            evidence = s.jobs.window_evidence(job_id)
            if evidence is None:
                return None, JOB_ERROR_RESULT_UNAVAILABLE
            return research_window.exact_window(s.home, *evidence)

        body, code = await asyncio.to_thread(checked)
        if body is None:
            return refused(code or JOB_ERROR_RESULT_UNAVAILABLE)
        return Response(
            content=body,
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="research-window.json"', **no_store},
        )

    # ---- community packs list / index / install (M17.2) -----------------

    @app.get("/api/v1/community/packs")
    async def community_packs_list(request: Request) -> Response:
        """List installed community packs under ``<home>/packs/community/``.

        Same session gate as ``GET /api/v1/packs`` (``_gate_get``): session
        cookie + loopback Origin + loopback Host, no CSRF required. Body is
        closed rows from ``community.installed_rows`` — ``id`` plus optional
        ``version`` / ``label`` / ``author`` / ``origin``. Empty home returns
        ``[]``. No network call.
        """

        from krellbot import community as kb_community

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        body = {
            "schema_version": SCHEMA_VERSION,
            "packs": kb_community.installed_rows(s.home),
        }
        return JSONResponse(body, status_code=200, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/community/packs/{pack_id}")
    async def community_pack_open(request: Request, pack_id: str) -> Response:
        """Open an installed community pack for Strategies validate-before-arm.

        Same session gate as ``GET /api/v1/community/packs``. Reads
        ``<home>/packs/community/<id>.json`` through ``community.read_installed``
        (basename-confined). Returns the pack object plus ``source: community``
        so the UI never pretends this is a signed catalogue SKU. Missing ids
        are 404; bad ids are 400.
        """
        import os.path

        from krellbot import community as kb_community

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        # CodeQL-recognized sanitizer at the API boundary (same as install):
        # basename strips directory components before any FS open.
        raw_pack_id = pack_id
        safe_id = os.path.basename(raw_pack_id)
        if not safe_id or safe_id != raw_pack_id or os.path.basename(safe_id) != safe_id or safe_id in {".", ".."}:
            return JSONResponse({"detail": "pack_id is required"}, status_code=400)

        try:
            pack = kb_community.read_installed(s.home, safe_id)
        except kb_community.InstallPayloadError:
            return JSONResponse({"detail": "pack_id is required"}, status_code=400)
        except kb_community.IndexError_:
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "code": "pack_not_found",
                    "message": "community pack not installed",
                },
                status_code=404,
            )

        # Closed relative path from sanitized id only — never echo a
        # request-derived filesystem string.
        rel_path = f"packs/community/{os.path.basename(safe_id)}.json"
        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "source": "community",
                "pack": pack,
                "path": rel_path,
            },
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/v1/community/index")
    async def community_index(request: Request) -> Response:
        """Browse the allow-listed upstream community index via injectable transport.

        Same session gate as ``GET /api/v1/packs`` (``_gate_get``). Fetches
        ``community.INDEX_URL`` through ``community_transport`` (production
        uses ``UrllibBytesTransport``). Returns closed rows with ``id``,
        ``url``, and optional ``author`` / ``label``. Malformed indexes
        return 502; transport failures return 502. Browse does not install.
        """

        from krellbot import community as kb_community

        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied

        transport = kb_community.resolve_transport(s.community_transport)
        try:
            packs = kb_community.fetch_index(transport=transport)
        except kb_community.IndexError_:
            return JSONResponse(
                {"detail": "community index rejected"},
                status_code=502,
            )
        except (OSError, urllib.error.URLError):
            return JSONResponse(
                {"detail": "community index unreachable"},
                status_code=502,
            )

        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "index_url": kb_community.INDEX_URL,
                "packs": packs,
            },
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/v1/community/install")
    async def community_install(request: Request) -> Response:
        """Install a community pack by id from the allow-listed index.

        Same state-change gate as other POSTs (``_gate_state_change``):
        session cookie + CSRF + loopback Origin. Body is
        ``{"pack_id": "<id>"}``. Uses injectable ``community_transport``.
        Foreign URLs, missing ids, oversized/invalid payloads, and
        transport failures map to closed refusal codes — never echoes
        exception text that may contain paths.
        """

        from krellbot import community as kb_community

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"detail": "invalid body"}, status_code=400)

        import os.path

        raw_pack_id = payload.get("pack_id")
        if not isinstance(raw_pack_id, str) or not raw_pack_id:
            nested = payload.get("payload")
            if isinstance(nested, dict):
                raw_pack_id = nested.get("pack_id")
        if not isinstance(raw_pack_id, str) or not raw_pack_id:
            return JSONResponse({"detail": "pack_id is required"}, status_code=400)

        # CodeQL-recognized sanitizer at the API boundary: basename strips
        # directory components before any install / path join.
        pack_id = os.path.basename(raw_pack_id)
        if not pack_id or pack_id != raw_pack_id or os.path.basename(pack_id) != pack_id or pack_id in {".", ".."}:
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "ok": False,
                    "code": "payload_refused",
                    "message": "community pack payload refused",
                },
                status_code=400,
            )

        transport = kb_community.resolve_transport(s.community_transport)
        try:
            path = kb_community.install(pack_id, transport=transport, home=s.home)
        except kb_community.ForeignUrlError:
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "ok": False,
                    "code": "foreign_url",
                    "message": "community pack url is not allow-listed",
                },
                status_code=403,
            )
        except kb_community.IndexError_ as exc:
            missing = "not found" in str(exc)
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "ok": False,
                    "code": "pack_not_found" if missing else "index_rejected",
                    "message": ("community pack not found in index" if missing else "community index rejected"),
                },
                status_code=404 if missing else 502,
            )
        except kb_community.InstallPayloadError:
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "ok": False,
                    "code": "payload_refused",
                    "message": "community pack payload refused",
                },
                status_code=400,
            )
        except (OSError, urllib.error.URLError):
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "ok": False,
                    "code": "unreachable",
                    "message": "community pack unreachable",
                },
                status_code=502,
            )

        rows = kb_community.installed_rows(s.home)
        row = next((r for r in rows if r.get("id") == pack_id), {"id": pack_id})
        # Closed relative path from sanitized id only — never echo a
        # request-derived filesystem string.
        rel_path = f"packs/community/{os.path.basename(pack_id)}.json"
        if path.name != os.path.basename(f"{pack_id}.json"):
            rel_path = path.name
        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "ok": True,
                "pack": row,
                "path": rel_path,
            },
            status_code=200,
        )

    # ---- pack catalogue one-click install (M5.2) ------------------------

    @app.post("/api/v1/packs/install")
    async def packs_install(request: Request) -> Response:
        """One-click install a free signed-catalogue pack into the library.

        Same state-change gate as other POSTs (``_gate_state_change``):
        session cookie + CSRF + loopback Origin. Body is
        ``{"pack_id": "<id>"}`` (optional ``schema_version`` /
        ``command`` wrappers are ignored). Free catalogue entries write
        a ``download_pending`` marker so the library can show
        bucket+version; paid entries return 403 with
        ``activation_required``. Unknown ids return 404. No network
        call — the verified catalogue cache is the only source.
        Install does not claim rollback: ``POST /api/v1/packs/rollback``
        is intentionally unmounted until a prior-revision store exists.
        """

        from krellbot.application import pack_library as pack_library_app

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"detail": "invalid body"}, status_code=400)

        pack_id = payload.get("pack_id")
        if not isinstance(pack_id, str) or not pack_id:
            nested = payload.get("payload")
            if isinstance(nested, dict):
                pack_id = nested.get("pack_id")
        if not isinstance(pack_id, str) or not pack_id:
            return JSONResponse({"detail": "pack_id is required"}, status_code=400)

        try:
            row = pack_library_app.install_from_catalogue(s.home, pack_id)
        except pack_library_app.InstallRefused as exc:
            # Closed safe messages only — never echo exception text
            # (paths / pack ids from the refusal) to the wire.
            status = 404 if exc.code == "pack_not_found" else 403
            safe = {
                "pack_not_found": "catalogue entry not found",
                "activation_required": "activation required for paid packs",
                "invalid_request": "pack_id is required",
            }.get(exc.code, "install refused")
            return JSONResponse(
                {
                    "schema_version": SCHEMA_VERSION,
                    "ok": False,
                    "code": exc.code,
                    "message": safe,
                },
                status_code=status,
            )

        _emit_funnel(s, "install", sku=pack_id)
        return JSONResponse(
            {
                "schema_version": SCHEMA_VERSION,
                "ok": True,
                "pack": row,
            },
            status_code=200,
        )

    # ---- live checkout seam (M21.1; fake processor in CI) ---------------

    @app.get("/api/v1/checkout/availability")
    async def checkout_availability(request: Request) -> Response:
        s = _state(request.app)
        denied = _gate_get(request, s)
        if denied is not None:
            return denied
        return JSONResponse(
            {"schema_version": SCHEMA_VERSION, "subscription": callable(getattr(s.checkout_transport, "post", None))},
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/v1/checkout/start")
    async def checkout_start(request: Request) -> Response:
        """Open a pending subscription. Legacy SKU purchases are fake-processor tests only."""

        from krellbot.application import checkout as checkout_app

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"detail": "invalid body"}, status_code=400)

        if "subscription" in payload:
            if payload.get("subscription") is not True or len(payload) != 1:
                return JSONResponse({"detail": "invalid body"}, status_code=400)
            store = s.checkout_transport
            if not callable(getattr(store, "post", None)):
                return JSONResponse({"detail": "subscription checkout unavailable"}, status_code=503)
            session = await asyncio.to_thread(checkout_app.start_subscription, s.home, store)
            events = [("checkout_start", "subscription")]
            if session is None:
                events.append(("checkout_fail", "subscription"))
                return JSONResponse(
                    {"detail": "subscription checkout failed"},
                    status_code=502,
                    background=_funnel_after_response(s, events),
                )
            return JSONResponse(
                {"schema_version": SCHEMA_VERSION, **session},
                background=_funnel_after_response(s, events),
            )

        sku = payload.get("sku")
        if not isinstance(sku, str) or not sku:
            nested = payload.get("payload")
            if isinstance(nested, dict):
                sku = nested.get("sku")
        if not isinstance(sku, str) or not sku:
            return JSONResponse({"detail": "sku is required"}, status_code=400)

        if not isinstance(s.checkout_transport, checkout_app.FakePaymentTransport):
            return JSONResponse({"detail": "per-pack checkout unavailable"}, status_code=403)

        outcome = checkout_app.start_checkout(
            s.home,
            sku,
            transport=s.checkout_transport,
            now=int(_app_now(s)),
        )
        funnel_sku = outcome.sku or sku
        # Opt-in funnel events go after the response, so telemetry never
        # holds up or breaks checkout (M46.B7).
        funnel = [
            ("checkout_start", sku),
            ("checkout_success" if outcome.status == "paid" else "checkout_fail", funnel_sku),
        ]
        body = {
            "schema_version": SCHEMA_VERSION,
            "status": outcome.status,
            "message": outcome.message,
            "sku": outcome.sku,
            "entitlements": list(outcome.entitlements),
            "session_id": outcome.session_id,
        }
        return JSONResponse(body, status_code=200, background=_funnel_after_response(s, funnel))

    @app.post("/api/v1/checkout/refund")
    async def checkout_refund(request: Request) -> Response:
        """Request a pack SKU refund via injectable transport; revoke entitlement.

        Same state-change gate as other POSTs (session + CSRF + loopback
        Origin). Body is ``{"sku": "<catalogue id>"}``. On ``refunded``,
        the local SKU entitlement is disabled and a journal audit row is
        written. On transport failure the license cache and trading/export
        paths stay untouched. Never embeds processor keys.
        """

        from krellbot.application import checkout as checkout_app

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "invalid body"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"detail": "invalid body"}, status_code=400)

        sku = payload.get("sku")
        if not isinstance(sku, str) or not sku:
            nested = payload.get("payload")
            if isinstance(nested, dict):
                sku = nested.get("sku")
        if not isinstance(sku, str) or not sku:
            return JSONResponse({"detail": "sku is required"}, status_code=400)

        outcome = checkout_app.request_refund(
            s.home,
            sku,
            transport=s.checkout_transport,
            now=int(_app_now(s)),
        )
        body = {
            "schema_version": SCHEMA_VERSION,
            "status": outcome.status,
            "message": outcome.message,
            "sku": outcome.sku,
            "entitlements": list(outcome.entitlements),
            "refund_id": outcome.refund_id,
        }
        return JSONResponse(body, status_code=200)

    # ---- activation redeem (lane E) -------------------------------------

    @app.post("/api/v1/activation/redeem")
    async def redeem_activation(request: Request) -> Response:
        """Delegate to ``krellbot.application.license_activation.redeem``; never echoes a key.

        The route is a state change (it can rewrite the license cache),
        so it runs the same session-cookie + CSRF + loopback-origin
        gate as every other POST before any body byte is read. The
        redeem pass then runs against ``s.home`` and returns the closed
        ``ActivateOutcome`` as JSON. Any ``OSError`` / decode failure
        surfaces as the matching safe message; the key never appears
        in the URL, body, header, or response.
        """

        s = _state(request.app)
        denied = _gate_state_change(request, s)
        if denied is not None:
            return denied

        try:
            payload = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        key = payload.get("key", "")
        if not isinstance(key, str):
            key = ""

        from krellbot.application.license_activation import redeem

        outcome = redeem(key, home=s.home, now=int(_now_seconds()))
        body = {
            "schema_version": SCHEMA_VERSION,
            "status": outcome.status,
            "message": outcome.message,
            "catalog_downloaded": outcome.catalog_downloaded,
        }
        # Disclosed pack-purchase referral attribution (M23.1). Local
        # receipt + injectable server seam; never includes the key.
        if outcome.status in {"paid", "grace"}:
            from krellbot import referral as kb_referral

            kb_referral.attribute(
                s.home,
                kind="pack_purchase",
                transport=s.referral_transport,
                now=_app_now(s),
            )
        return JSONResponse(body, status_code=200)

    return app
