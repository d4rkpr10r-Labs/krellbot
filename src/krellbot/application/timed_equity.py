"""Exact per-bar backtest marks beside the receipt, with their drawdown and UTC months (ADR 0814).

A succeeded research.backtest job keeps, for every bar, the engine's equity
mark and the buy-and-hold reference mark at that bar's close, as exact
fixed-point text, in ``<home>/research-equity/<job_id>.json``. The file names
the job, its run id and its receipt digest, and opens with the SHA-256 of its
body. It is evidence beside the receipt, never part of it: the 13-key
receipt, the stored ``{legacy_receipt, trace}`` result, the run record and
every hash are the same with or without it. The job manager encodes and
hashes the marks before it takes its lock, writes the file once under it,
right after the job record and before the job reads as succeeded, and never
rewrites it. A process that stops between those two writes leaves a
succeeded job with no file, which reads as no series recorded.

Each read checks the file against the job and its stored trace, then works
out every bar's drawdown and the UTC monthly returns from the marks under the
receipt's 28-digit context, whatever context the caller runs in. These are
backtest figures, not market performance.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext
from pathlib import Path

from krellbot.backtest.metrics import RISK_CONTEXT
from krellbot.data.candles import TF_MS
from krellbot.paths import atomic_write

EQUITY_DIRNAME = "research-equity"
SCHEMA_VERSION = "1"
# The longest series kept: research's bound on a walk-forward fold and on a
# Kraken archive import.
MAX_ROWS = 1_000_000
# Why ``read`` returns no series: none was written, or the file there cannot
# be read or does not match the job, its run, its receipt or its bars.
NOT_RECORDED = "not_recorded"
UNREADABLE = "unreadable"

# A mark is exact fixed-point text: at most 64 digits before the point and
# 128 after it. ``marks`` refuses anything longer before formatting it.
_MONEY = re.compile(r"-?[0-9]{1,64}(?:\.[0-9]{1,128})?")
_INTEGER_DIGITS = 64
_FRACTION_DIGITS = 128
_JOB_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_BODY_KEYS = frozenset({"schema_version", "job_id", "run_id", "receipt_canonical_sha256", "rows"})
# The file is ``{"sha256":"<64 hex>","body":<body>}``, and the body opens with
# its rows, so they can be encoded and hashed before the job's own fields are
# known. Everything but the rows fits in this many bytes, and a row in this
# many: a time of at most 15 characters, two marks of at most 194 and its
# punctuation come to 412.
_HEAD = b'{"sha256":"'
_MIDDLE = b'","body":'
_ROWS = b'{"rows":'
_FIXED_BYTES = 1024
_ROW_BYTES = 512
_HUNDRED = Decimal(100)
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_MS = timedelta(milliseconds=1)
# Bar times whose UTC month has a name and an end: 0001-01-01 up to 9999-12-01.
_FIRST_MS = (datetime(1, 1, 1, tzinfo=timezone.utc) - _EPOCH) // _MS
_LAST_MS = (datetime(9999, 12, 1, tzinfo=timezone.utc) - _EPOCH) // _MS


def marks(records: list, benchmark: list) -> list | None:
    """Each bar's ``(time, equity mark, buy-and-hold mark)``, the marks as exact text.

    ``records`` are the engine's bar records and ``benchmark`` the receipt's
    buy-and-hold curve over them. ``None`` when the run has more than
    ``MAX_ROWS`` bars, or a time or mark falls outside what the file holds,
    so nothing is written that a read would refuse. Rows are tuples, which
    the garbage collector stops tracking; at a million bars, lists took
    seconds longer to build.
    """
    if not 0 < len(records) <= MAX_ROWS or len(benchmark) != len(records):
        return None
    try:
        return [
            (_time(record.ts_ms), _text(record.equity), _text(held))
            for record, (_ts, held) in zip(records, benchmark, strict=True)
        ]
    except (TypeError, ValueError):
        return None


def encode(rows: object) -> tuple[bytes, object] | None:
    """``marks`` as the series file's rows and the running SHA-256 of the body so far.

    The slow part of keeping a series, done before the job manager takes its
    lock. ``None`` for no rows, more than ``MAX_ROWS``, or any failure,
    running out of memory included; ``write`` then keeps nothing. The series
    never decides its job, so this never raises.
    """
    if not isinstance(rows, list) or not rows or len(rows) > MAX_ROWS:
        return None
    try:
        encoded = json.dumps(rows, separators=(",", ":"), allow_nan=False).encode("ascii")
        running = hashlib.sha256(_ROWS)
        running.update(encoded)
    except Exception:  # noqa: BLE001 — without its marks only the series is withheld
        return None
    return encoded, running


def write(home: Path, job_id: str, run: dict | None, encoded: tuple[bytes, object] | None) -> bool:
    """Keep a succeeded job's ``encode``d marks under its id, run id and receipt digest; whether they were written.

    The job never depends on it: this never raises, so the job manager
    finishes the job as it would without a series, whatever fails here,
    running out of memory included. The atomic replace leaves the file whole
    or absent; with no file, the route says no series was recorded.
    """
    path = _path(home, job_id)
    if path is None or encoded is None or not isinstance(run, dict):
        return False
    try:
        if not _DIGEST.fullmatch(run["run_id"]) or not _DIGEST.fullmatch(run["receipt_canonical_sha256"]):
            return False
        rows, running = encoded
        fields = {
            "schema_version": SCHEMA_VERSION,
            "job_id": job_id,
            "run_id": run["run_id"],
            "receipt_canonical_sha256": run["receipt_canonical_sha256"],
        }
        # The body's own fields after its rows: ``,"schema_version":...}``.
        rest = b"," + json.dumps(fields, separators=(",", ":")).encode("ascii")[1:]
        sealed = running.copy()
        sealed.update(rest)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        atomic_write(path, b"".join((_HEAD, sealed.hexdigest().encode("ascii"), _MIDDLE, _ROWS, rows, rest, b"}")))
    except Exception:  # noqa: BLE001 — runs under the manager lock: a failure keeps only the series
        return False
    return True


def read(home: Path, job_id: str, run: dict, trace: object) -> tuple[dict | None, str | None]:
    """The job's series with each bar's drawdown and the UTC months, or why there is none.

    ``(series, None)`` when the file is there, sealed, and names this job,
    ``run``'s run id and receipt digest, and the times of ``trace``, the
    stored decision trace, row for row. ``(None, NOT_RECORDED)`` when there
    is no file, ``(None, UNREADABLE)`` for any other file.
    """
    path = _path(home, job_id)
    if path is None:
        return None, NOT_RECORDED
    bars = len(trace) if isinstance(trace, list) else 0
    limit = _FIXED_BYTES + _ROW_BYTES * min(bars, MAX_ROWS)
    try:
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
    except (FileNotFoundError, NotADirectoryError):
        # Nothing there, or no folder for it: no series was ever written.
        return None, NOT_RECORDED
    except OSError:
        return None, UNREADABLE
    try:
        return _series(data, limit, job_id, run, trace), None
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError, RecursionError):
        return None, UNREADABLE


def _series(data: bytes, limit: int, job_id: str, run: dict, trace: object) -> dict:
    head = len(_HEAD)
    middle = head + 64 + len(_MIDDLE)
    if len(data) > limit or not data.startswith(_HEAD) or data[head + 64 : middle] != _MIDDLE or data[-1:] != b"}":
        raise ValueError("not a sealed series file")
    digest = data[head : head + 64].decode("ascii")
    body_bytes = data[middle:-1]
    if hashlib.sha256(body_bytes).hexdigest() != digest:
        raise ValueError("series file damaged")
    body = json.loads(body_bytes)
    if (
        type(body) is not dict
        or set(body) != _BODY_KEYS
        or body["schema_version"] != SCHEMA_VERSION
        or body["job_id"] != job_id
        or body["run_id"] != run["run_id"]
        or body["receipt_canonical_sha256"] != run["receipt_canonical_sha256"]
    ):
        raise ValueError("series of another job, run or receipt")
    rows = body["rows"]
    if type(rows) is not list or type(trace) is not list or not rows or len(rows) != len(trace):
        raise ValueError("series of other bars")
    months = _drawdowns_and_months(rows, trace, TF_MS[run["inputs"]["tf"]])
    return {
        "schema_version": SCHEMA_VERSION,
        "job_id": job_id,
        "basis": "backtest",
        "run_id": run["run_id"],
        "receipt_canonical_sha256": run["receipt_canonical_sha256"],
        "series_sha256": digest,
        "rows": rows,
        "months": months,
    }


def _drawdowns_and_months(rows: list, trace: list, interval: int) -> list[dict]:
    """Check each row against its trace bar, append its drawdown, and return the UTC months.

    A drawdown is ``(peak - mark) / peak * 100`` with the running peak from
    the first bar, as the receipt's ``max_drawdown_pct`` takes it, and
    ``None`` while the peak is at or below 0. A bar belongs to the UTC month
    of its open time. The first month starts from the first bar's mark and
    each later one from the mark before its first bar. A step between two
    bars in a row that is not exactly one bar (missing bars, a repeated time,
    bars closer together or further apart) leaves the month of its later bar
    without a return, and the month of its earlier bar too when that bar
    closes before its month ends.
    """
    months: list[dict] = []
    peak = previous_ts = previous_mark = None
    month: dict | None = None
    with localcontext(RISK_CONTEXT):
        for row, bar in zip(rows, trace, strict=True):
            if type(row) is not list or len(row) != 3:
                raise ValueError("not a series row")
            ts, equity, held = row
            if (
                type(ts) is not int
                or ts != bar["bar_ts"]
                or not _FIRST_MS <= ts < _LAST_MS
                or (previous_ts is not None and ts < previous_ts)
                or type(equity) is not str
                or type(held) is not str
                or not _MONEY.fullmatch(equity)
                or not _MONEY.fullmatch(held)
            ):
                raise ValueError("row does not match its bar")
            mark = Decimal(equity)
            if peak is None or mark > peak:
                peak = mark
            row.append(format((peak - mark) / peak * _HUNDRED, "f") if peak > 0 else None)
            broken = previous_ts is not None and ts - previous_ts != interval
            if month is None or ts >= month["end"]:
                if month is not None:
                    # Missing bars that start inside it leave a month without a return too.
                    missing_inside = broken and previous_ts + interval < month["end"]
                    months.append(_closed(month, previous_ts + interval, previous_mark, missing_inside))
                start, end, name = _month(ts)
                first = mark if previous_mark is None else previous_mark
                month = {"month": name, "start": start, "end": end, "first": first, "gap": broken, "opened": ts}
            elif broken:
                month["gap"] = True
            previous_ts, previous_mark = ts, mark
        months.append(_closed(month, previous_ts + interval, previous_mark, False))
    return months


def _closed(month: dict, covered_to: int, last: Decimal, missing_inside: bool) -> dict:
    gap = month["gap"] or missing_inside
    first = month["first"]
    return {
        "month": month["month"],
        # Its first bar opens after it begins, or its last bar does not close
        # exactly at its end: before it, or past it.
        "partial": month["opened"] != month["start"] or covered_to != month["end"],
        "gap": gap,
        "return_pct": None if gap or first <= 0 else format((last / first - 1) * _HUNDRED, "f"),
    }


def _month(ts: int) -> tuple[int, int, str]:
    """The UTC month holding ``ts``: its first and next month's first millisecond, and ``YYYY-MM``."""
    when = _EPOCH + ts * _MS
    start = datetime(when.year, when.month, 1, tzinfo=timezone.utc)
    end = datetime(when.year + when.month // 12, when.month % 12 + 1, 1, tzinfo=timezone.utc)
    return (start - _EPOCH) // _MS, (end - _EPOCH) // _MS, f"{when.year:04d}-{when.month:02d}"


def _path(home: Path, job_id: str) -> Path | None:
    # Built only from a well-formed job id, so a record cannot point outside the folder.
    if not isinstance(job_id, str) or _JOB_ID.fullmatch(job_id) is None:
        return None
    return home / EQUITY_DIRNAME / f"{job_id}.json"


def _time(value: object) -> int:
    if type(value) is not int or not _FIRST_MS <= value < _LAST_MS:
        raise ValueError("bar time outside the series bounds")
    return value


def _text(value: object) -> str:
    """Exact fixed-point text for ``value`` within the file's bounds.

    A leading digit more than 64 places before or 128 after the point is
    refused before formatting, so a value such as ``1E-100000`` never
    becomes 100,000 characters of text. Digits past 128 places after the
    point are refused once formatted.
    """
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError("mark is not a finite decimal")
    if not -_FRACTION_DIGITS <= value.adjusted() < _INTEGER_DIGITS:
        raise ValueError("mark outside the series bounds")
    text = format(value, "f")
    point = text.find(".")
    if point >= 0 and len(text) - point - 1 > _FRACTION_DIGITS:
        raise ValueError("mark outside the series bounds")
    return text
