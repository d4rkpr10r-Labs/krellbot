"""Consume a signed local TradingView entry alert once: arm the one configured paper revision, or say why not."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from krellbot import config, sanitize
from krellbot.agent.arm_registry import snapshot_pack
from krellbot.application.live_gate import freeze_state
from krellbot.application.paper import PaperService, _append_paper_command_receipt
from krellbot.application.strategy import DraftNotRunnable, RevisionNotFound, StrategyDraftService
from krellbot.application.tradingview import preview_alert
from krellbot.paths import atomic_write

# The signing key lives only in the OS keychain, as 64 lowercase hex digits (32 bytes).
KEYRING_SERVICE = "krellbot:tradingview"
KEYRING_USERNAME = "signing-key"
ACTOR = "tradingview"
MAX_AGE_SECONDS = 60
MAX_AHEAD_SECONDS = 30  # a clock a little behind the sender's, as the operations webhook allows
_HEX64 = re.compile("[0-9a-f]{64}")
_RULE = re.compile("[a-z0-9][a-z0-9_-]{0,63}")
_BALANCE = re.compile(r"[1-9][0-9]{0,8}(?:\.[0-9]{1,8})?")
_LOCK = ".tradingview.lock"
_CURSOR_KEYS = frozenset({"occurred", "fingerprint", "revision_id", "generation", "code"})

# Every refusal: a stable code, its HTTP status and one plain sentence. Before
# the signature is checked a sentence never depends on the key or the alert.
REFUSALS = {
    "alerts_disabled": (403, "Signed TradingView alerts are off for this connection."),
    "alert_rate_limit": (429, "Too many alert requests. Wait a minute, then try again."),
    "signature_required": (403, "Send each alert with exactly one signature."),
    "expected_json": (400, "Send the alert as JSON."),
    "alert_too_large": (413, "The alert is larger than 4 KiB."),
    "entries_frozen": (409, "New entries are frozen, so no alert can arm paper now."),
    "invalid_signature": (403, "The signature does not match this alert."),
    "invalid_alert": (400, "Krellbot cannot read this TradingView alert."),
    "wrong_rule_or_signal": (400, "Only an entry alert for the configured rule can arm paper."),
    "alert_busy": (409, "Another alert request is being handled. Try again."),
    "invalid_alert_time": (400, "The alert is more than a minute old or more than 30 seconds ahead."),
    "revision_unavailable": (409, "The configured strategy revision is missing, changed or not runnable."),
    "wrong_ticker": (400, "The alert names a different market than the configured strategy."),
    "alert_history_unavailable": (409, "Krellbot cannot read this rule's alert history, so it refuses the alert."),
    "alert_already_seen": (409, "This alert, or a newer one for the same rule, was already handled."),
    "check_paper_status": (503, "Krellbot could not finish handling the alert. Check Paper before sending another."),
}


def refusal(code: str) -> tuple[int, str, str]:
    status, message = REFUSALS[code]
    return status, code, message


@dataclass(frozen=True)
class Mapping:
    revision: str
    rule: str
    balance: str
    secret: bytes = field(repr=False)

    def signature(self, instance: str, generation: int, raw: bytes) -> str:
        """HMAC-SHA256, as lowercase hex, over the start, the paper target, the freeze generation and the body."""
        prefix = f"tradingview.paper.v1\n{instance}\n{self.revision}\n{self.balance}\n{generation}\n".encode()
        return hmac.digest(self.secret, prefix + raw, "sha256").hex()


def mapping(*, allow_injected_fake_backend: bool = False) -> Mapping | None:
    """The configured paper target and signing key, or None: then signed alerts are off.

    The target comes from the environment; the key only from a native OS
    keychain (the in-tree test fake only with the tests-only opt-in). A
    missing, short or malformed key, another keychain or one that cannot be
    read turns alerts off. Blocks on the keychain: async callers use a thread.
    """
    revision, rule, balance = (
        os.environ.get("KRELLBOT_TRADINGVIEW_" + name, "") for name in ("REVISION", "RULE", "BALANCE")
    )
    if not (_HEX64.fullmatch(revision) and _RULE.fullmatch(rule) and _BALANCE.fullmatch(balance)):
        return None
    import keyring

    from krellbot.ai.connections import keychain_is_safe

    try:
        backend = keyring.get_keyring()
        if not keychain_is_safe(backend, allow_injected_fake_backend=allow_injected_fake_backend):
            return None
        key = backend.get_password(KEYRING_SERVICE, KEYRING_USERNAME)
    except Exception:  # noqa: BLE001 — backend errors can carry arbitrary text; alerts stay off
        return None
    if not isinstance(key, str) or not _HEX64.fullmatch(key):
        return None
    sanitize.register_secret(key)
    return Mapping(revision, rule, balance, bytes.fromhex(key))


def _target(home, route):
    drafts = StrategyDraftService(home)
    path, _ = drafts.pack_for_arm(route.revision)  # the draft store's own rules: validated and armable
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != route.revision:
        raise ValueError("revision changed")
    pack = json.loads(raw)  # all the arm uses comes from these verified bytes
    (market,) = pack["markets"]
    return drafts, path, raw, pack["id"], market["venue"], market["pair"]


def _cursor_path(home, rule):
    return home / "journal" / "tradingview-v1" / (hashlib.sha256(rule.encode()).hexdigest() + ".json")


def _last_occurred(path) -> int | None:
    """The newest handled alert time for this rule; None before the first. Raises when unreadable."""
    try:
        record = json.loads(path.read_bytes())
    except FileNotFoundError:
        return None
    if type(record) is not dict or record.keys() != _CURSOR_KEYS or type(record["occurred"]) is not int:
        raise ValueError("alert history unreadable")
    if record["occurred"] <= 0:
        raise ValueError("alert history unreadable")
    return record["occurred"]


def _write_cursor(path, record):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    atomic_write(path, json.dumps(record, sort_keys=True).encode())


def deliver(home, route: Mapping, instance: str, signature: str, body: bytes, clock) -> tuple[int, str, str | None]:
    """Verify, then consume one alert: ``(status, code, message)``; no message when armed.

    The signature binds this start's ``instance`` and the freeze generation
    read here, and the arm must commit under that same generation. Nothing
    is written before the alert passes every check. Then a pending record
    for the rule is written before the paper arm, so after a crash the alert
    is never handled again.
    """
    freeze = freeze_state(home)
    if freeze.generation is None:
        return refusal("entries_frozen")
    if not hmac.compare_digest(route.signature(instance, freeze.generation, body), signature):
        return refusal("invalid_signature")
    try:
        alert = preview_alert(body)
    except ValueError:
        return refusal("invalid_alert")
    # preview_alert checked the spelling and the date, and returns strings.
    stamp = int(datetime.fromisoformat(alert["occurred_at"][:-1] + "+00:00").timestamp())
    if alert["signal"] != "entry" or alert["rule_id"] != route.rule:
        return refusal("wrong_rule_or_signal")
    with config.home_file_lock(home, _LOCK) as acquired:
        if not acquired:
            return refusal("alert_busy")
        now = clock()
        if not -MAX_AHEAD_SECONDS <= now - stamp <= MAX_AGE_SECONDS:
            return refusal("invalid_alert_time")
        try:
            drafts, path, raw, pack_id, venue, pair = _target(home, route)
        except (ValueError, KeyError, TypeError, OSError):
            return refusal("revision_unavailable")
        if alert["ticker"] != f"{venue.upper()}:{pair}":
            return refusal("wrong_ticker")
        cursor = _cursor_path(home, route.rule)
        try:
            previous = _last_occurred(cursor)
        except (OSError, ValueError, RecursionError):
            return refusal("alert_history_unavailable")
        if previous is not None and stamp <= previous:
            return refusal("alert_already_seen")
        trace = {
            "occurred": stamp,
            "fingerprint": alert["fingerprint"],
            "revision_id": route.revision,
            "generation": freeze.generation,
        }
        _write_cursor(cursor, {**trace, "code": "pending"})
        response = PaperService(home, actor=ACTOR, entry_generation=freeze.generation).arm(
            snapshot_pack(home, raw),
            venue=venue,
            mode="paper",
            paper_balance=Decimal(route.balance),
            source_path=path,
        )
        _append_paper_command_receipt(
            home,
            ts=now,
            command="arm",
            mode="paper",
            venue=venue,
            pair=pair,
            pack_id=pack_id,
            values=trace,
            outcome="applied" if response.ok else "refused",
            code=response.code,
            actor=ACTOR,
        )
        _write_cursor(cursor, {**trace, "code": response.code})
    if not response.ok:
        return 409, response.code, response.message
    try:
        drafts.mark_deployed(route.revision)
    except (RevisionNotFound, DraftNotRunnable):
        pass  # as for a person's arm: the run stands
    return 200, response.code, None
