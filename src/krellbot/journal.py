"""Append-only, redacted journal under $KRELLBOT_HOME/journal/.

Each record is one JSON object per line, file-per-month, mode 0o600 on POSIX.
Records are walked through sanitize.redact before serialization so a stray
secret string never lands in the journal.

Browse helpers mirror the CLI ``krellbot journal --tail N | --since 24h|14d
[--json]`` selection subset for the web API: fixed since-windows, positive
tail, and export-time secret-field dropping. Optional ``mode=paper|live``
filters classify records for the Operations journal panel (M20.5).
"""

from __future__ import annotations

import dataclasses
import datetime
import hashlib
import io
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from krellbot import paths, sanitize

_REQUIRED_KEYS = ("ts", "kind", "venue", "pack", "bar_ts", "detail")
_IS_WINDOWS = sys.platform == "win32"

# CLI ``--since`` windows (seconds). Only these two values are accepted.
WINDOW_SECONDS: dict[str, int] = {"24h": 24 * 3600, "14d": 14 * 86400}

# Fields dropped for CLI ``--json`` / web journal export (any depth).
# ``cash_for_cap`` is a paper run's free quote cash times its cap (M30.6's
# ``entry_skipped`` figures): at cap 100 it is the wallet's cash, which these
# surfaces and the forward ledger keep off the wire. The journal keeps it.
_EXPORT_SECRET_FIELDS = ("key", "secret", "license", "balance", "cash_for_cap")

# Web browse mode filter values (``?mode=paper|live``).
BROWSE_MODES = frozenset({"paper", "live"})

# Live refuse / fence reasons journalled by the live tick path (no ``detail.mode``).
_LIVE_REASON_MARKERS = frozenset({"live_refused", "live_fenced"})

# ``run.RULES_KEPT_COPY``: the hold of a paper run that follows the copy of its
# rules kept when it started. Unlike other holds it is recorded on every bar
# the copy decides, a sale's or a stop fill's included.
_KEPT_COPY_HOLD = "strategy_file_unreadable"

DEFAULT_TAIL = 5


class BrowseError(ValueError):
    """Invalid journal browse parameters (maps to HTTP 400 / CLI exit 2)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def classify_mode(record: dict) -> str:
    """Return ``paper`` or ``live`` for a journal record.

    Prefer an explicit ``detail.mode`` when present. Otherwise treat
    ``live_refused`` / ``live_fenced`` ticks as live. Unlabeled historical
    ticks default to paper (same posture as paper-history projection).
    """

    detail = record.get("detail")
    if isinstance(detail, dict):
        explicit = detail.get("mode")
        if explicit in BROWSE_MODES:
            return str(explicit)
        reason = detail.get("reason")
        if reason in _LIVE_REASON_MARKERS:
            return "live"
    return "paper"


def paper_entry_skip(detail: dict, mode: str) -> str | None:
    """Explain an unfilled paper entry after accounting for trades and refusals."""
    if mode != "paper" or detail.get("reason") != "entry" or detail.get("intent_refused"):
        return None
    if detail.get("entries_paused") is True:
        if detail.get("kill_switch") is True:
            return "the kill switch was engaged"
        return "new buys were paused"
    code = detail.get("entry_skipped")
    if code == "insufficient_cash":
        return "not enough cash within the spending limit"
    if code == "minimum_not_met":
        return "below the market minimum"
    return None


def summarize_record(record: dict, *, mode: str | None = None) -> str:
    """One human-readable line for Operations journal browse.

    Mirrors CLI tick summary intent without importing CLI (or risk paths).
    Always safe after ``drop_export_secret_fields``.
    """

    kind = str(record.get("kind") or "")
    detail = record.get("detail")
    resolved_mode = mode if mode in BROWSE_MODES else classify_mode(record)

    if not isinstance(detail, dict):
        if isinstance(detail, str) and detail.strip():
            return detail.strip()
        return kind or "—"

    if kind == "catalogue" and detail.get("code") == "catalogue_update_rejected":
        if detail.get("kept_copy") is True:
            return "Catalogue update rejected. Showing the last verified list."
        if detail.get("kept_copy") is False:
            return "Catalogue update rejected. No verified list is available."
        return "Catalogue update rejected."

    if kind == "agent_action":
        # "<actor> <tool>: <outcome> (<code>)"; the code is omitted when it
        # only repeats the outcome (a plain ``ok``).
        actor = str(detail.get("actor") or "agent")
        tool = str(detail.get("tool") or "?")
        outcome = str(detail.get("outcome") or "?")
        code = str(detail.get("code") or "")
        suffix = f" ({code})" if code and code != outcome else ""
        return f"{actor} {tool}: {outcome}{suffix}"

    pair = str(detail.get("pair") or "")
    venue = str(record.get("venue") or "")
    pack = str(record.get("pack") or "")
    reason = detail.get("reason")
    head = f"{venue} {pair} {pack} ({resolved_mode}):".strip()
    head = " ".join(head.split())

    def qty(key: str) -> str:
        return str(detail.get(key) or "0")

    if reason == "live_refused":
        code = detail.get("code") or "refused"
        return f"live refused: {code}" + (f" ({pair})" if pair else "")
    if reason == "live_fenced":
        code = detail.get("code") or "fenced"
        return f"live fenced: {code}" + (f" ({pair})" if pair else "")
    if reason == "store_refused":
        code = detail.get("code") or "store_refused"
        return f"refused: {code}" + (f" ({pair})" if pair else "")
    intent = detail.get("intent_refused")
    traded = any(qty(key) not in ("0", "0.0") for key in ("entry_qty", "exit_qty", "stop_qty"))
    # A bar the kept copy decided that traded says what it traded, below.
    if intent and not (intent == _KEPT_COPY_HOLD and traded):
        return f"refused: {intent}" + (f" ({pair})" if pair else "")
    if kind == "user_policy" and detail.get("event") == "refused":
        code = detail.get("code") or reason or "refused"
        action = detail.get("action")
        suffix = f" ({action})" if action else ""
        return f"user policy refused: {code}{suffix}"

    if kind == "tick":
        slot = detail.get("installment")
        if isinstance(slot, dict) and slot.get("reason") == "limit_waiting":
            limit = slot.get("limit")
            price = limit.get("price") if isinstance(limit, dict) else None
            return f"{head} waiting for limit {price or 'unknown'}"
        if isinstance(slot, dict) and slot.get("reason") == "time_exit":
            if qty("exit_qty") in ("0", "0.0"):
                # The tick held the exit, for example while an earlier one is unsettled.
                return f"{head} time exit due, holding {qty('owned_qty_after')}"
            return f"{head} time exit, sold {qty('exit_qty')}, remaining {qty('owned_qty_after')}"
        if isinstance(slot, dict) and slot.get("reason") == "take_profit":
            # A sale reconciled from the wallet's receipt has no remaining quantity on record.
            rest = f", remaining {qty('owned_qty_after')}" if "owned_qty_after" in detail else ""
            return f"{head} take-profit sale {qty('exit_qty')}{rest}"
        if isinstance(slot, dict) and slot.get("outcome") == "filled":
            return f"{head} recurring buy {qty('entry_qty')}, spent {slot.get('debit', '?')}, allocated {slot.get('allocated', '?')} of {slot.get('cap', '?')}"
        if (
            isinstance(slot, dict)
            and slot.get("outcome") == "skipped"
            and reason != "exit"
            and qty("stop_qty") in ("0", "0.0")
        ):
            return f"{head} installment skipped ({str(slot.get('reason', 'unknown')).replace('_', ' ')})"
        if reason == "entry" and qty("entry_qty") not in ("0", "0.0"):
            return f"{head} bought {qty('entry_qty')}, protective stop resting"
        if reason == "exit" and qty("exit_qty") not in ("0", "0.0"):
            return f"{head} sold {qty('exit_qty')}"
        if qty("stop_qty") not in ("0", "0.0"):
            return f"{head} stop filled, sold {qty('stop_qty')}"
        owned = qty("owned_qty_after")
        if why := paper_entry_skip(detail, resolved_mode):
            rest = f", holding {owned}" if owned not in ("0", "0.0") else ""
            return f"{head} entry signal, no simulated buy: {why}{rest}"
        if reason == "no_candles":
            return f"{head} no closed candle yet, nothing to do"
        if reason == "warmup":
            return f"{head} warming up indicators, no trade"
        if owned not in ("0", "0.0"):
            return f"{head} holding {owned}, stop resting"
        if reason:
            return f"{head} {reason}"
        return f"{head} no signal, staying flat"

    if reason:
        return f"{kind}: {reason}" + (f" ({pair})" if pair else "")
    event = detail.get("event")
    if event:
        return f"{kind}: {event}"
    try:
        return json.dumps(detail, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError):
        return kind or "—"


def _model_digest(end: int, line: bytes, model: dict) -> str:
    """Bind a declaration to one occurrence, including the redacted line's LF."""
    header = json.dumps([end, model], sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(header + b"\n" + line).hexdigest()


def _model_path(path: Path) -> Path:
    return path.parent.parent / "paper-fill-models" / path.name


def _known_model(model: dict) -> dict | None:
    from krellbot.domain.spot_fill_models import declaration

    expected = declaration("bar_close", model.get("timeframe"))
    return expected if type(model.get("version")) is int and model == expected else None


def _save_model(path: Path, fd: int, line: bytes, model: dict) -> None:
    # The journal is already durable. Evidence failure must not change the
    # order outcome. SEEK_CUR identifies our write even with other appenders.
    try:
        if _known_model(model) is None:
            return
        end = os.lseek(fd, 0, os.SEEK_CUR)
        target = _model_path(path)
        target.parent.mkdir(mode=0o700, exist_ok=True)
        data = json.dumps([end, model, _model_digest(end, line, model)], separators=(",", ":"))
        dest = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0), 0o600)
        try:
            os.write(dest, data.encode() + b"\n")
            os.fsync(dest)
        finally:
            os.close(dest)
    except (OSError, ValueError, TypeError, RecursionError):
        return


_MODEL_MONTH_BYTES = 8 * 1024 * 1024
_MODEL_MONTH_RECORDS = 32_768


def _models(path: Path) -> dict:
    """Read a month once. Ambiguous, torn and unknown declarations stay unavailable."""
    from krellbot.application.strategy import _read_regular_file

    data = _read_regular_file(_model_path(path), _MODEL_MONTH_BYTES)
    # Never trust a prefix. A later declaration can invalidate an earlier offset.
    if data is None or data.count(b"\n") > _MODEL_MONTH_RECORDS:
        return {}
    models = {}
    for line in io.BytesIO(data):
        if not line.endswith(b"\n"):
            continue
        try:
            end, model, digest = json.loads(line)
            if type(end) is int and isinstance(model, dict):
                expected = _known_model(model)
                models[end] = (expected, digest) if end not in models and expected else None
        except (ValueError, TypeError, RecursionError):
            continue
    return models


def append(record: dict, *, home: Path | None = None) -> Path:
    """Append one record to this-month's journal file. Returns the file path."""
    for key in _REQUIRED_KEYS:
        if key not in record:
            raise ValueError(f"journal record missing '{key}'")

    utc_ts = datetime.datetime.fromtimestamp(int(record["ts"]), tz=datetime.timezone.utc)
    if home is None:
        journal_dir = paths.ensure_layout() / "journal"
    else:
        # An embedded workstation can use a different home from the process.
        journal_dir = home / "journal"
        journal_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    file_path = journal_dir / f"{utc_ts:%Y-%m}.jsonl"

    safe = sanitize.redact(record)
    detail = safe.get("detail")
    model = None
    if safe.get("kind") == "tick" and isinstance(detail, dict) and detail.get("mode") == "paper":
        # The daily-loss ledger keys cash flows by the whole journal record.
        model = detail.pop("fill_model", None)
    line = json.dumps(safe, separators=(",", ":"), ensure_ascii=False) + "\n"

    flags = os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(str(file_path), os.O_RDWR | flags, 0o600)
    except PermissionError:
        # A write-only journal must still accept exit and stop records.
        fd = os.open(str(file_path), os.O_WRONLY | flags, 0o600)
        separate = True
    else:
        separate = False
    try:
        # Keep the fragment as evidence. Include the separator in the append,
        # but not in the model digest of the new record. If we cannot inspect
        # the tail, a blank line is safer than losing the next record.
        try:
            if not separate and os.lseek(fd, 0, os.SEEK_END):
                os.lseek(fd, -1, os.SEEK_END)
                separate = os.read(fd, 1) != b"\n"
        except OSError:
            separate = True
        with os.fdopen(fd, "a", encoding="utf-8", newline="\n", closefd=False) as fh:
            fh.write("\n" + line if separate else line)
            fh.flush()
            os.fsync(fd)
            if isinstance(model, dict):
                _save_model(file_path, fd, line.encode(), model)
    finally:
        os.close(fd)
    if not _IS_WINDOWS:
        os.chmod(file_path, 0o600)
    return file_path


def drop_export_secret_fields(record: Any) -> Any:
    """Recursively drop ``key``, ``secret``, ``license``, ``balance``, ``cash_for_cap``.

    Matches CLI ``krellbot journal --json`` so web browse never returns
    those fields even if a pre-redact line somehow retained them.
    """

    if isinstance(record, dict):
        return {k: drop_export_secret_fields(v) for k, v in record.items() if k not in _EXPORT_SECRET_FIELDS}
    if isinstance(record, list):
        return [drop_export_secret_fields(v) for v in record]
    return record


@dataclasses.dataclass
class Skipped:
    """What ``read_records_lenient`` skipped: lines that are not a JSON object, by file name, and files it could not read.

    A blank line holds no record, so it is not counted.
    """

    lines: dict[str, int] = dataclasses.field(default_factory=dict)
    files: list[str] = dataclasses.field(default_factory=list)


def read_records_lenient(home: Path, skipped: Skipped | None = None, *, raise_on_recursion: bool = False) -> list[dict]:
    """Return valid dict journal records under ``home/journal``, oldest first.

    Malformed lines and unreadable files are skipped (API/history style),
    never fatal: a torn last line must not take the browse panel down.
    Non-dict JSON values are skipped. ``skipped``, when given, counts what
    was skipped, for a reader that must say its records may be incomplete.
    For paper ticks, attach only a verified model declaration. Never
    expose sidecar offsets or digests. Status callers can keep a decoder
    recursion failure distinct from a damaged line.
    """

    journal_dir = Path(home) / "journal"
    if not journal_dir.is_dir():
        return []
    records: list[dict] = []
    for path in sorted(journal_dir.glob("*.jsonl")):
        try:
            data = path.read_bytes()
        except OSError:
            if skipped is not None:
                skipped.files.append(path.name)
            continue
        models = _models(path)
        end = 0
        for line in io.BytesIO(data):
            end += len(line)
            try:
                record = json.loads(line.decode("utf-8"))
            except RecursionError:
                if raise_on_recursion:
                    raise
                record = None
            except ValueError:
                record = None
            if not isinstance(record, dict):
                if skipped is not None and line.strip():
                    skipped.lines[path.name] = skipped.lines.get(path.name, 0) + 1
                continue
            detail = record.get("detail")
            if record.get("kind") == "tick" and isinstance(detail, dict) and detail.get("mode") == "paper":
                detail.pop("fill_model", None)
                evidence = models.get(end)
                if evidence and evidence[1] == _model_digest(end, line, evidence[0]):
                    detail["fill_model"] = evidence[0]
            records.append(record)
    return records


def browse(
    home: Path,
    *,
    tail: int | None = None,
    since: str | None = None,
    mode: str | None = None,
    now: float | None = None,
) -> list[dict]:
    """Select journal records with CLI ``journal`` filter parity.

    - ``mode`` in ``{paper, live}``: keep only matching records
      (``classify_mode``), applied **before** tail/since so "last 5 live"
      means the last five live-classified events.
    - ``since`` in ``{24h, 14d}``: keep records whose ``ts`` is an int and
      ``ts >= now - window``. When ``since`` is set it wins; ``tail`` is
      ignored for selection (same as the CLI when both flags appear).
    - otherwise: return the last ``tail`` records (default ``DEFAULT_TAIL``).
    - Always returns export-redacted copies (``--json`` field drop) with
      projected sibling fields ``mode`` and ``summary`` for the web UI.

    Raises ``BrowseError`` with ``code`` ``invalid_tail``,
    ``unsupported_since``, or ``unsupported_mode`` for refused parameters.
    """

    if mode is not None and mode not in BROWSE_MODES:
        raise BrowseError(
            "unsupported_mode",
            f"unsupported mode value: {mode!r}; use one of paper, live",
        )

    if since is not None and since not in WINDOW_SECONDS:
        raise BrowseError(
            "unsupported_since",
            f"unsupported --since value: {since!r}; use one of 24h, 14d",
        )

    if since is None and tail is None:
        tail = DEFAULT_TAIL

    # Validate an explicit (or defaulted) tail even when since later wins
    # for selection — CLI parses --tail before applying either filter.
    if tail is not None and (not isinstance(tail, int) or isinstance(tail, bool) or tail < 1):
        raise BrowseError("invalid_tail", f"invalid --tail: {tail}")

    records = read_records_lenient(home)
    if not records:
        return []

    if mode is not None:
        records = [r for r in records if classify_mode(r) == mode]

    if since is not None:
        if now is None:
            now = time.time()
        threshold = int(now) - WINDOW_SECONDS[since]
        selected = [r for r in records if isinstance(r.get("ts"), int) and r["ts"] >= threshold]
    else:
        assert tail is not None
        selected = records[-tail:]

    projected: list[dict] = []
    for raw in selected:
        cleaned = drop_export_secret_fields(raw)
        if not isinstance(cleaned, dict):
            continue
        # Classify from the source record (secret drop never removes mode/reason).
        classified = classify_mode(raw if isinstance(raw, dict) else cleaned)
        out = dict(cleaned)
        out["mode"] = classified
        out["summary"] = summarize_record(cleaned, mode=classified)
        projected.append(out)
    return projected
