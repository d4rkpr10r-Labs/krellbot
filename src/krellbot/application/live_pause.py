"""Operator Pause and Resume for a single live run. Neither contacts a venue."""

from __future__ import annotations

import hashlib
import json
import re
import stat
import time
from pathlib import Path
from uuid import uuid4

from krellbot import config
from krellbot.application import entitlements, live_gate
from krellbot.application.paper import CommandResultV1, _names_a_market, _revision, venue_mode_refusal
from krellbot.application.strategy import _read_regular_file
from krellbot.execution.obligations import read_obligations
from krellbot.paths import atomic_write


def run_ref(armed: config.ArmedPack) -> str:
    """Identify the specific arm that the person reviewed."""
    # A flat tick may adopt a pending pack version without replacing the arm.
    # Live records made before arm numbering identify themselves by arming time
    # and pack id. New records have a distinct arm number even in the same second.
    identity = (armed.venue, armed.pair, armed.arm_id, armed.armed_at_ts, armed.pack_id)
    return hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()


def _marker(home: Path, armed: config.ArmedPack) -> Path:
    return Path(home) / "run" / "live-pauses" / f"{run_ref(armed)}.hold"


def _marker_token(path: Path) -> str | None:
    """None when clear, the token when held, or an empty string when unreadable."""
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return ""
    except FileNotFoundError:
        return None
    except OSError:
        return ""
    raw = _read_regular_file(path, 32)
    return raw.decode("ascii") if raw is not None and re.fullmatch(rb"[0-9a-f]{32}", raw) else ""


def paused(home: Path, armed: config.ArmedPack) -> bool:
    # The tick only needs to know whether the marker exists, even if damaged.
    if armed.mode != "live":
        return False
    try:
        _marker(home, armed).lstat()
    except FileNotFoundError:
        return False
    except OSError:
        pass
    return True


def _command_ref(armed: config.ArmedPack, token: str | None) -> str:
    revision = (
        run_ref(armed),
        armed.pack_version,
        armed.pack_sha256,
        armed.hold_generation,
        armed.closed_by_operator_at,
        token,
    )
    return hashlib.sha256(json.dumps(revision, separators=(",", ":")).encode()).hexdigest()


def status(home: Path, armed: config.ArmedPack) -> tuple[str, bool]:
    """Bind the controls to the arm and the particular hold shown by this read."""
    token = _marker_token(_marker(home, armed))
    return _command_ref(armed, token), token is not None or armed.closed_by_operator_at is not None


def _resume_refusal(home: Path, armed: config.ArmedPack, now: float) -> tuple[str, str] | None:
    from krellbot import run
    from krellbot.run import daily_loss

    gate = live_gate.check_live_send(home, venue=armed.venue, pair=armed.pair, now=int(now))
    if not gate.ok:
        return gate.code, gate.message
    if armed.entries_paused:
        return "restore_unconfirmed", "An independent hold keeps new buys off. Check the restore status in Operations."
    raw = run._rules_bytes(Path(armed.pack_path))
    pack = run._rules_object(raw)
    if raw is None or not pack or hashlib.sha256(raw).hexdigest() != armed.pack_sha256:
        return "rules_unavailable", "Krellbot could not verify the armed rules for this run. New buys stay off."
    if entitlements.entry_gate(home, now=now).blocks_arm(armed, pack):
        return "license_required", "This run needs a current licence before new buys can resume."
    if read_obligations(home).blocks_entries(venue=armed.venue, mode="live") or run._stop_cancel_pending(
        home, run._ownership_identity(armed, armed.venue)
    ):
        return "needs_reconcile", "Check unresolved orders in Operations before resuming new buys."
    loss = daily_loss.project(home, armed, now=now)
    if loss["code"] is not None:
        return loss["code"], "The daily loss limit or unavailable loss evidence keeps new buys off."
    if armed.daily_loss_limit_pct is not None and (loss["day"] != daily_loss.utc_day(now) or loss["equity"] is None):
        return "loss_limit_unavailable", "Wait for the run to check its daily loss before resuming new buys."
    return None


def set_live_pause(
    home: Path,
    *,
    venue: str,
    pair: str,
    expected_run_ref: str,
    paused: bool,
    correlation_id: str = "",
    now: float | None = None,
) -> CommandResultV1:
    """Order operator holds with venue ticks, Close and Stop via the tick lock."""
    from krellbot.run.lock import TickLock

    before = None

    def result(code: str, message: str, effect: str = "refused", after: str | None = None) -> CommandResultV1:
        return CommandResultV1(
            schema_version="1",
            correlation_id=correlation_id,
            code=code,
            ok=effect != "refused",
            message=message,
            effect=effect,
            revision_before=before,
            revision_after=after if after is not None else before,
        )

    if not _names_a_market(venue):
        return result("unknown_venue", "This exchange is not recognized.")
    try:
        with TickLock(home, venue) as tick_locked:
            if not tick_locked:
                return result("tick_running", "A check is running on this exchange. Try again when it finishes.")
            with config._paper_command_transaction(home) as config_locked:
                if not config_locked:
                    return result("config_busy", "Another run control is saving a change. Try again.")
                before = _revision(home)
                stored = config.load_config(home)
                armed = config.find_armed(stored, venue, pair)
                if armed is None:
                    return result("not_armed", "No run is armed on this market.")
                if armed.mode != "live":
                    return result("stored_mode_not_live", "This control only applies to a live run.")
                if (
                    config.unread_market(stored, venue, pair)
                    or sum((record.venue, record.pair) == (venue, pair) for record in stored.armed) != 1
                ):
                    return result("run_unreadable", "Krellbot could not identify one live run on this market.")
                path = _marker(home, armed)
                token = _marker_token(path)
                if expected_run_ref != _command_ref(armed, token):
                    return result(
                        "armed_again", "This run or its hold changed. Refresh its status before trying again."
                    )
                read_only = live_gate._read_only_refusal(home, venue=venue)
                if read_only is not None:
                    return result(read_only.code, read_only.message)
                if token == "":
                    return result("pause_unreadable", "The live pause could not be read. New buys stay off.")
                if paused:
                    if token is not None:
                        return result("already_paused", "New buys are already paused.", "unchanged")
                    path.parent.mkdir(parents=True, exist_ok=True)
                    atomic_write(path, uuid4().hex.encode("ascii"))
                    return result(
                        "entries_paused", "New buys paused. Exits and protective stops keep running.", "changed"
                    )
                if token is None and armed.closed_by_operator_at is None:
                    return result("already_resumed", "This run has no Pause or Close hold.", "unchanged")
                conflict = venue_mode_refusal(home, venue, "live", new_arm=False)
                if conflict is not None:
                    return result("venue_mode_conflict", conflict)
                with live_gate.entry_lock(home) as entry_locked:
                    if not entry_locked:
                        return result("freeze_lock_busy", "The entry freeze is busy. New buys stay off.")
                    refusal = _resume_refusal(home, armed, time.time() if now is None else now)
                    if refusal is not None:
                        return result(*refusal)
                    # Clear Close first. If either write fails, an existing
                    # Pause marker still holds entries.
                    after = before
                    if armed.closed_by_operator_at is not None:
                        armed.closed_by_operator_at = None
                        armed.hold_generation += 1
                        config.save_config(home, stored)
                        after = _revision(home)
                    if token is not None:
                        path.unlink()
                    return result(
                        "entries_resumed", "New buys can resume on the next eligible check.", "changed", after
                    )
    except (OSError, ArithmeticError, ValueError, RecursionError):
        return result("live_pause_unavailable", "This control could not confirm the change. Refresh the run's status.")
