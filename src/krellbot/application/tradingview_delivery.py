"""Consume an authenticated local alert once, retaining the actual paper arm result."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from krellbot import config
from krellbot.agent.arm_registry import snapshot_pack
from krellbot.application.paper import PaperService, _append_paper_command_receipt
from krellbot.application.strategy import StrategyDraftService
from krellbot.application.tradingview import preview_alert
from krellbot.paths import atomic_write


@dataclass(frozen=True)
class Mapping:
    revision: str
    rule: str
    balance: str
    secret: bytes = field(repr=False)

    def signature(self, generation, raw):
        prefix = f"tradingview.paper.v1\n{self.revision}\n{self.balance}\n{generation}\n".encode()
        return hmac.digest(self.secret, prefix + raw, "sha256").hex()


def mapping():
    revision, rule, balance, secret = (
        os.environ.get("KRELLBOT_TRADINGVIEW_" + name, "") for name in ("REVISION", "RULE", "BALANCE", "SECRET")
    )
    if (
        re.fullmatch("[a-f0-9]{64}", revision)
        and re.fullmatch("[a-f0-9]{64}", secret)
        and re.fullmatch("[a-z0-9][a-z0-9_-]{0,63}", rule)
        and re.fullmatch(r"[1-9][0-9]{0,8}(?:\.[0-9]{1,8})?", balance)
    ):
        return Mapping(revision, rule, balance, bytes.fromhex(secret))
    return None


def _target(home, route):
    drafts = StrategyDraftService(home)
    path, pack = drafts.pack_for_arm(route.revision)
    raw = drafts.canonical_bytes(route.revision)
    if hashlib.sha256(raw).hexdigest() != route.revision or json.loads(raw) != pack:
        raise ValueError("revision changed")
    (market,) = pack["markets"]
    return drafts, path, raw, pack["id"], market["venue"], market["pair"]


def _digest(record):
    return hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()


def _record(path, trace, code):
    record = {**trace, "code": code}
    atomic_write(path, json.dumps({**record, "sha256": _digest(record)}).encode())


def deliver(home, route, generation, body, clock):
    try:
        alert = preview_alert(body)
        stamp = int(datetime.fromisoformat(alert["occurred_at"].replace("Z", "+00:00")).timestamp())
    except (ValueError, OSError, ArithmeticError):
        return 400, "invalid_alert"
    if alert["signal"] != "entry" or alert["rule_id"] != route.rule:
        return 400, "wrong_rule_or_signal"
    with config.home_file_lock(home, ".tradingview.lock") as acquired:
        if not acquired:
            return 409, "alert_busy"
        now = clock()
        if not 0 <= now - stamp <= 60:
            return 400, "invalid_alert_time"
        try:
            drafts, path, raw, pack_id, venue, pair = _target(home, route)
        except (ValueError, KeyError, TypeError, OSError):
            return 409, "revision_unavailable"
        if alert["ticker"] != f"{venue.upper()}:{pair}":
            return 400, "wrong_ticker"
        directory = home / "journal" / "tradingview-v1"
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        ledger = directory / (hashlib.sha256(route.rule.encode()).hexdigest() + ".json")
        try:
            previous = json.loads(ledger.read_bytes())
            if (
                previous.pop("sha256") != _digest(previous)
                or type(previous["occurred"]) is not int
                or previous["occurred"] <= 0
            ):
                return 409, "alert_history_unavailable"
            if stamp <= previous["occurred"]:
                return 409, "alert_already_seen"
        except FileNotFoundError:
            pass
        except (TypeError, ValueError, KeyError, AttributeError, RecursionError):
            return 409, "alert_history_unavailable"
        # Write ahead of any paper command. After a crash a pending event
        # must be reconciled from the arm, never executed a second time.
        trace = {
            "occurred": stamp,
            "fingerprint": alert["fingerprint"],
            "revision_id": route.revision,
            "generation": generation,
            "starting_cash": route.balance,
        }
        _record(ledger, trace, "pending")
        status, code = 409, "entries_frozen"
        if generation is not None:
            service = PaperService(home, actor="tradingview", entry_generation=generation)
            response = service.arm(
                snapshot_pack(home, raw),
                venue=venue,
                mode="paper",
                paper_balance=Decimal(route.balance),
                source_path=path,
            )
            status, code = (200 if response.ok else 409), response.code
        _append_paper_command_receipt(
            home,
            ts=now,
            command="arm",
            mode="paper",
            venue=venue,
            pair=pair,
            pack_id=pack_id,
            values=trace,
            outcome="applied" if status == 200 else "refused",
            code=code,
            actor="tradingview",
        )
        _record(ledger, trace, code)
        if status == 200:
            drafts.mark_deployed(route.revision)
        return status, code
