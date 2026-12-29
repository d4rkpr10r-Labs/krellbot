"""`krellbot doctor` and `krellbot doctor --json`.

The doctor runs every health check with no network unless a time source is
injected. The CLI passes a `time_source` callable that reads the public
Kraken Time endpoint; tests pass a fake and prove zero socket calls.

Checks (each a row in text and a field in JSON):

- Home directory mode is `0o700` on POSIX. Windows reports the check
  skipped, not failed.
- Keychain backend name. A null, fail, or fake backend is a warning.
  ``NoKeyringError`` from a missing backend is the same soft warning path
  (keys reported absent); doctor never traceback.
- For `kraken` and `coinbase`: key present or absent. Permission probe is
  injected; with no probe we report present/absent only, never a live
  `WithdrawMethods` call.
- Service unit file exists for this platform under the injected root, or a
  container scheduler's heartbeat file is under two hours old (older is
  stale and warns).
- Last `kind=tick` journal `ts` age. Stale when age is greater than or equal
  to `2 * 3600` seconds. Missing journal is stale.
- Clock skew versus injected Kraken `unixtime`. Warn when
  `abs(now - unixtime) > 5`. Missing source warns `clock not checked` and
  does not raise.
- License cache status, or `missing`.
- Each armed pack: cap cash versus `paper.default_rules(pair)` when that pair
  is known. Unknown pair warns `minimums not loaded`. We never invent a
  fake minimum.

Readiness summary (new in Task 4):

- `install_ready` is True iff the runtime can serve the local UI: home
  permissions are not wrong, the keyring backend is a real persistent
  one (not null/fail/fake), and a loopback bind probe succeeds. No
  exchange key, no tick, and no scheduler unit are required for install
  readiness.
- `trading_ready` is True only when `install_ready` is True, a fresh tick
  exists, and at least one stored key had its permissions probed with
  `trade=True` AND `withdraw=False`. Unknown permissions are fail-closed:
  `_keys_status` only emits `trade`/`withdraw` when a permission probe
  ran, so a present key with no probe cannot satisfy the readiness check.
- Existing warning semantics and the `ok` field are preserved. The new
  fields live beside the old semantics, not in place of them.
"""

from __future__ import annotations

import json
import socket
import sys
import time as _time
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

from krellbot import config as kb_config
from krellbot import license as kb_license
from krellbot import paths as kb_paths
from krellbot import sanitize as kb_sanitize
from krellbot import secrets as kb_secrets
from krellbot.storage import backup as kb_backup
from krellbot.storage import import_legacy

TICK_STALE_SECONDS = 2 * 3600
CLOCK_SKEW_WARN_SECONDS = 5


def _home_mode_ok(home: Path) -> bool | None:
    """True for POSIX 0o700, False for missing/unsafe home, None on Windows."""
    if sys.platform == "win32":
        return None
    try:
        return (home.stat().st_mode & 0o777) == 0o700
    except OSError:
        return False


def _ui_bind_available() -> bool:
    """Return True when a loopback bind probe succeeds.

    Probes ``127.0.0.1:0`` with ``socket.socket()`` so the kernel assigns
    a free port; closes the socket in ``finally`` so no descriptor leaks.
    The bind address is fixed; no venue or remote address is touched.
    Returns False on any OSError (host has no loopback, sandbox refuses
    bind, etc.) so the readiness check stays honest about whether the
    UI server can actually start.
    """
    sock: socket.socket | None = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        return True
    except OSError:
        return False
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def _keychain_backend() -> tuple[str | None, str | None]:
    """Return (backend_name, warning). A warning is set for null/fail/fake."""
    try:
        import keyring

        backend = keyring.get_keyring()
    except (ImportError, AttributeError, OSError, RuntimeError):
        return (None, "keychain backend unavailable")
    cls = type(backend)
    module_path = (cls.__module__ or "").lower()
    cls_name = cls.__name__.lower()
    name_attr = getattr(backend, "name", None)
    if isinstance(name_attr, str) and name_attr:
        backend_name: str | None = name_attr
    else:
        backend_name = cls.__name__
    is_fake = "fake" in module_path or "fake" in cls_name
    is_null = "null" in module_path or "null" in cls_name
    is_fail = "fail" in module_path or "fail" in cls_name
    if is_fake or is_null or is_fail:
        return (backend_name, f"keychain backend is {cls.__name__} (not persistent)")
    return (backend_name, None)


def _keys_status(permission_probe: Callable[[str], Any] | None) -> dict[str, dict[str, Any]]:
    # NoKeyringError (KeyringError) is a soft fail: report absent, never traceback.
    try:
        from keyring.errors import KeyringError
    except ImportError:  # pragma: no cover - keyring is a hard dependency
        KeyringError = RuntimeError  # type: ignore[misc,assignment]

    out: dict[str, dict[str, Any]] = {}
    for venue in sorted(kb_secrets.CREDENTIAL_VENUES):
        info: dict[str, Any] = {"present": False}
        try:
            kb_secrets.get(venue)
            info["present"] = True
        except (FileNotFoundError, ValueError, PermissionError, KeyringError, OSError):
            info["present"] = False
        if permission_probe is not None and info["present"]:
            try:
                perms = permission_probe(venue)
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                perms = None
            if perms is not None:
                info["trade"] = bool(getattr(perms, "can_trade", False))
                info["withdraw"] = bool(getattr(perms, "can_withdraw", False))
        out[venue] = info
    return out


def _service_installed(write_root: Path) -> bool:
    if sys.platform == "darwin":
        return (write_root / "Library" / "LaunchAgents" / "dev.krellbot.tick.plist").exists()
    if sys.platform.startswith("linux"):
        d = write_root / ".config" / "systemd" / "user"
        return (d / "krellbot-tick.timer").exists() and (d / "krellbot-tick.service").exists()
    if sys.platform == "win32":
        return (write_root / "Tasks" / "krellbot-tick.xml").exists()
    return False


def _scheduler_check(home: Path, write_root: Path, now: int, warnings: list[str]) -> tuple[bool, str | None]:
    """Return (service_installed, text note), counting a container scheduler.

    The container loop (``krellbot service run --container``) writes a
    heartbeat file under the home. Under two hours old it counts as an
    installed scheduler. Older, it is stale and adds a warning, unless the
    platform unit is installed, which then decides. With no file, the
    platform unit decides.
    """
    from krellbot.service import container as kb_container

    installed = _service_installed(write_root)
    found = kb_container.read_status(home, now=now)
    if found is None or (not found.fresh and installed):
        return installed, None
    note = f"container scheduler, last seen {found.age_s}s ago"
    if not found.fresh:
        note += ", stale"
        warnings.append(f"container scheduler last seen {found.age_s}s ago (stale)")
    return True, note


def _last_tick_age(home: Path, now: int) -> int | None:
    """Scheduler freshness depends on the newest readable tick across all venues."""
    return _tick_history(home, now)[0]


def _tick_history(home: Path, now: int) -> tuple[int | None, bool]:
    """Return the age in seconds and whether the journal scan was complete."""
    latest_ts = 0
    complete = True
    for path in sorted((home / "journal").glob("*.jsonl")):
        try:
            with path.open("rb") as stream:
                for line in stream:
                    if not line.strip():
                        continue
                    try:
                        rec = json.loads(line.decode("utf-8"))
                        if not isinstance(rec, dict):
                            complete = False
                            continue
                        if rec.get("kind") == "tick":
                            ts = int(rec["ts"])
                            if ts <= 0 or isinstance(rec["ts"], bool):
                                complete = False
                                continue
                            latest_ts = max(latest_ts, ts)
                    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
                        complete = False
        except OSError:
            complete = False
    return (max(0, now - latest_ts) if latest_ts else None), complete


def _clock_check(now: int, time_source: Callable[[], int] | None) -> tuple[int | None, str | None]:
    """Return (skew_seconds, warning_string).

    A missing time source is `clock not checked`, not an exception.
    """
    if time_source is None:
        return (None, "clock not checked")
    try:
        remote = int(time_source())
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        return (None, "clock not checked")
    skew = int(now) - int(remote)
    if abs(skew) > CLOCK_SKEW_WARN_SECONDS:
        return (skew, f"clock skew {skew}s (>{CLOCK_SKEW_WARN_SECONDS}s)")
    return (skew, None)


def _license_status(home: Path) -> str:
    cache = kb_license.read_cache(home)
    if cache is None:
        return "missing"
    status = cache.get("status")
    if isinstance(status, str) and status:
        return status
    return "missing"


def _armed_check(armed: list) -> list[dict[str, Any]]:
    """For each armed pack, check cap cash versus paper.default_rules(pair)."""
    from krellbot.venues.paper import default_rules

    out: list[dict[str, Any]] = []
    for a in armed:
        entry: dict[str, Any] = {
            "venue": a.venue,
            "pair": a.pair,
            "cap": str(a.cap),
            "ok": True,
            "warning": None,
        }
        if a.starting_cash is None:
            out.append(entry)
            continue
        try:
            rules = default_rules(a.pair)
        except ValueError:
            entry["ok"] = False
            entry["warning"] = "minimums not loaded"
            out.append(entry)
            continue
        cash_for_cap = a.starting_cash * a.cap / Decimal(100)
        if cash_for_cap < rules.costmin:
            entry["ok"] = False
            entry["warning"] = f"cap {cash_for_cap} cannot meet pair minimum ({rules.costmin})"
        out.append(entry)
    return out


def _bundle_preview(report: dict[str, Any]) -> str:
    """Render a redacted text preview of the doctor report.

    Any string registered with ``sanitize.register_secret`` is replaced
    by ``***``; privileged keys (``api_key``, ``password``, etc.) are
    redacted regardless of registration. The preview is what an
    operator would paste into a bug report — never contains a raw
    secret that a key onboarding flow registered.
    """
    redacted = kb_sanitize.redact(_bundle_dict(report))
    return _format_bundle_preview(redacted)


def _bundle_dict(report: dict[str, Any]) -> dict[str, Any]:
    """Strip the bundle-only fields from a report for redaction.

    The redaction walk only needs the user-visible content; the
    ``backup_ok`` / ``backup_checked`` flags are booleans and are kept.
    """
    out = dict(report)
    out.pop("bundle_preview", None)
    return out


def _format_bundle_preview(redacted: dict[str, Any]) -> str:
    """Format the redacted report as multi-line text."""
    lines: list[str] = []
    lines.append(f"ok: {redacted.get('ok')}")
    lines.append(f"home_mode_ok: {redacted.get('home_mode_ok')}")
    lines.append(f"keychain_backend: {redacted.get('keychain_backend')}")
    keys = redacted.get("keys") or {}
    for venue in sorted(keys):
        info = keys[venue]
        if not isinstance(info, dict):
            lines.append(f"{venue}: present={info}")
            continue
        present = info.get("present")
        if present and "trade" in info:
            lines.append(f"{venue}: present (trade={info.get('trade')}, withdraw={info.get('withdraw')})")
        else:
            lines.append(f"{venue}: present={present}")
    lines.append(f"service_installed: {redacted.get('service_installed')}")
    lines.append(f"last_tick_age_s: {redacted.get('last_tick_age_s')}")
    lines.append(f"last_tick_stale: {redacted.get('last_tick_stale')}")
    lines.append(f"clock_skew_s: {redacted.get('clock_skew_s')}")
    lines.append(f"clock_warn: {redacted.get('clock_warn')}")
    lines.append(f"license_status: {redacted.get('license_status')}")
    armed = redacted.get("armed") or []
    for entry in armed:
        if not isinstance(entry, dict):
            continue
        lines.append(
            f"armed: {entry.get('venue')} {entry.get('pair')} cap={entry.get('cap')} warning={entry.get('warning')}"
        )
    lines.append(f"projection_status: {redacted.get('projection_status')}")
    lines.append(f"backup_ok: {redacted.get('backup_ok')}")
    lines.append(f"backup_checked: {redacted.get('backup_checked')}")
    lines.append(f"install_ready: {redacted.get('install_ready')}")
    lines.append(f"trading_ready: {redacted.get('trading_ready')}")
    warnings = redacted.get("warnings") or []
    lines.append(f"warnings: {'; '.join(str(w) for w in warnings) if warnings else 'none'}")
    return "\n".join(lines)


def _render_text(report: dict[str, Any], *, service_note: str | None = None) -> str:
    lines = []
    home_mode_ok = report["home_mode_ok"]
    if home_mode_ok is None:
        lines.append("home mode: skipped (Windows)")
    elif home_mode_ok:
        lines.append("home mode: 0o700 ok")
    else:
        lines.append("home mode: NOT 0o700")
    lines.append(f"keychain backend: {report['keychain_backend'] or 'unknown'}")
    for venue, info in sorted(report["keys"].items()):
        present = info.get("present", False)
        if present and "trade" in info:
            t = "on" if info["trade"] else "off"
            w = "on" if info["withdraw"] else "off"
            lines.append(f"{venue} key: present (trade={t}, withdraw={w})")
        else:
            lines.append(f"{venue} key: {'present' if present else 'absent'}")
    installed_text = "yes" if report["service_installed"] else "no"
    if service_note:
        installed_text += f" ({service_note})"
    lines.append(f"service installed: {installed_text}")
    age = report["last_tick_age_s"]
    if age is None:
        lines.append("last tick: never")
    else:
        suffix = " (stale)" if report["last_tick_stale"] else ""
        lines.append(f"last tick: {age}s ago{suffix}")
    skew = report["clock_skew_s"]
    if skew is None:
        lines.append("clock: not checked")
    else:
        warn = report["clock_warn"]
        suffix = f" ({warn})" if warn else ""
        lines.append(f"clock skew: {skew}s{suffix}")
    lines.append(f"license cache: {report['license_status']}")
    for entry in report["armed"]:
        if entry["warning"]:
            lines.append(f"{entry['venue']} {entry['pair']}: {entry['warning']}")
    if report["warnings"]:
        lines.append(f"warnings: {'; '.join(report['warnings'])}")
    else:
        lines.append("warnings: none")
    lines.append(f"install_ready: {report['install_ready']}")
    lines.append(f"trading_ready: {report['trading_ready']}")
    return "\n".join(lines)


def run(
    *,
    home: Path | None = None,
    write_root: Path | None = None,
    permission_probe: Callable[[str], Any] | None = None,
    time_source: Callable[[], int] | None = None,
    clock: Callable[[], int | float] | None = None,
    as_json: bool = False,
) -> tuple[int, str]:
    """Run the doctor. Returns (exit_code, body_string).

    Exit code is 0 when `ok` is true (no warnings), 1 otherwise. The body is
    JSON when `as_json=True` or text otherwise. No HTTP unless a `time_source`
    is injected.
    """
    home = Path(home) if home is not None else kb_paths.home()
    write_root = Path(write_root) if write_root is not None else home

    clock_fn = clock if clock is not None else _time.time
    now = int(clock_fn())

    warnings: list[str] = []

    home_mode_ok = _home_mode_ok(home)
    home_is_dir = home.is_dir()
    if home_mode_ok is False:
        warnings.append("home directory is missing or mode is not 0o700")
    elif not home_is_dir:
        # Windows does not model DACLs (home_mode_ok is None), but a
        # missing/non-directory home cannot be an install-ready data home.
        warnings.append("home directory is missing or not a directory")

    backend_name, backend_warn = _keychain_backend()
    if backend_warn is not None:
        warnings.append(backend_warn)

    keys = _keys_status(permission_probe)
    for venue, info in keys.items():
        if not info["present"]:
            warnings.append(f"{venue}: key not stored")

    service_installed, service_note = _scheduler_check(home, write_root, now, warnings)

    last_tick_age_s, history_complete = _tick_history(home, now)
    last_tick_stale = last_tick_age_s is None or last_tick_age_s >= TICK_STALE_SECONDS
    if last_tick_stale:
        if last_tick_age_s is None:
            warnings.append("no tick in the last 2h")
        else:
            warnings.append(f"last tick {last_tick_age_s}s ago (stale)")

    clock_skew_s, clock_warn = _clock_check(now, time_source)
    if clock_warn is not None:
        warnings.append(clock_warn)

    license_status = _license_status(home)

    config = kb_config.load_config(home)
    armed_status = _armed_check(config.armed)
    for entry in armed_status:
        if entry["warning"]:
            warnings.append(f"{entry['venue']} {entry['pair']}: {entry['warning']}")

    # A partial scan can inform scheduler timing but cannot prove ledger agreement.
    projection_status = import_legacy.PROJECTION_NOT_COMPARED
    if history_complete:
        try:
            projection_status = import_legacy.compare_legacy_projection(home)
        except (ValueError, RecursionError):
            # The journal can change between the two reads.
            history_complete = False
    if not history_complete:
        warnings.append("journal history incomplete")
    if projection_status == import_legacy.PROJECTION_MISMATCH:
        warnings.append("legacy journal projection mismatch")

    store_path = home / import_legacy.DEFAULT_STORE_FILENAME
    backup_checked = store_path.exists()
    if backup_checked:
        backup_result = kb_backup.round_trip(store_path)
        backup_ok = bool(backup_result["ok"])
        if not backup_ok:
            warnings.append("backup round-trip failed")
    else:
        backup_ok = None

    ok = len(warnings) == 0

    # Readiness: install_ready means the runtime can serve the local UI.
    # trading_ready is the stricter gate: install_ready AND a non-stale
    # tick AND at least one probed key with trade=True AND withdraw=False.
    # `_keys_status` only emits `trade`/`withdraw` after a real permission
    # probe ran, so a present key with no probe is fail-closed. A restored
    # engine must not place a new entry until backup_ok is True AND the
    # NS12 projection is match; trading_ready enforces both gates.
    install_ready = home_is_dir and home_mode_ok is not False and backend_warn is None and _ui_bind_available()
    has_trade_only_key = any(
        info.get("present") and info.get("trade") is True and info.get("withdraw") is False for info in keys.values()
    )
    backup_ready = (
        history_complete and backup_ok is not False and projection_status != import_legacy.PROJECTION_MISMATCH
    )
    trading_ready = install_ready and not last_tick_stale and has_trade_only_key and backup_ready

    report = {
        "ok": ok,
        "home_mode_ok": home_mode_ok,
        "keychain_backend": backend_name,
        "keys": keys,
        "service_installed": service_installed,
        "last_tick_age_s": last_tick_age_s,
        "last_tick_stale": last_tick_stale,
        "clock_skew_s": clock_skew_s,
        "clock_warn": clock_warn,
        "license_status": license_status,
        "armed": armed_status,
        "projection_status": projection_status,
        "warnings": warnings,
        "install_ready": install_ready,
        "trading_ready": trading_ready,
        "backup_ok": backup_ok,
        "backup_checked": backup_checked,
    }

    report["bundle_preview"] = _bundle_preview(report)

    if as_json:
        return (0 if ok else 1, json.dumps(report, sort_keys=True))
    return (0 if ok else 1, _render_text(report, service_note=service_note))
