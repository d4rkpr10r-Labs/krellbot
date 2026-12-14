"""Exact bar marks alongside the receipt, with optional, read-only UTC period summaries."""

import hashlib
import json
import re
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from krellbot.data.candles import TF_MS
from krellbot.paths import atomic_write

_DIR = "research-equity-v1"
_DIGEST = re.compile("[a-f0-9]{64}")
_MONEY = re.compile(r"-?[0-9]{1,64}(?:\.[0-9]{1,128})?")


def _file(home: Path, run: dict, job_id: str) -> Path:
    key, digest = run["run_id"], run["receipt_canonical_sha256"]
    if not _DIGEST.fullmatch(key) or not _DIGEST.fullmatch(digest):
        raise ValueError
    return home / _DIR / key / hashlib.sha256(job_id.encode()).hexdigest() / (digest + ".json")


def _encode(body: dict) -> bytes:
    return json.dumps(body, separators=(",", ":"), allow_nan=False).encode()


def write(home: Path, run: dict | None, job_id: str, rows: list) -> None:
    """A chart write can fail independently of the receipt."""
    if not run:
        return
    try:
        path = _file(home, run, job_id)
        data = _encode(
            {
                "schema_version": "1",
                "run_id": run["run_id"],
                "receipt_canonical_sha256": run["receipt_canonical_sha256"],
                "job_id": job_id,
                "rows": rows,
            }
        )
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        atomic_write(path, b'{"sha256":"' + hashlib.sha256(data).hexdigest().encode() + b'","body":' + data + b"}")
    except (ValueError, KeyError, OSError, TypeError, RecursionError):
        return


def terms(home: Path, run: dict, job_id: str, trace: list) -> dict | None:
    """Use the starting benchmark mark for cash. Bind the full ordered bar clock."""
    return _load(home, run, job_id, trace, terms_only=True)


def read(home: Path, run: dict, job_id: str, trace: list) -> dict | None:
    return _load(home, run, job_id, trace, terms_only=False)


def _load(home: Path, run: dict, job_id: str, trace: list, *, terms_only: bool) -> dict | None:
    try:
        path = _file(home, run, job_id)
        if not isinstance(trace, list) or not trace or path.stat().st_size > 1024 + 512 * len(trace):
            return None
        document = json.loads(path.read_bytes())
        body = document["body"]
        if (
            body["schema_version"] != "1"
            or body["job_id"] != job_id
            or body["run_id"] != run["run_id"]
            or body["receipt_canonical_sha256"] != run["receipt_canonical_sha256"]
            or hashlib.sha256(_encode(body)).hexdigest() != document["sha256"]
            or not isinstance(body["rows"], list)
            or len(body["rows"]) != len(trace)
        ):
            return None
        for row, bar in zip(body["rows"], trace, strict=True):
            if not isinstance(row, list) or len(row) != 3 or row[0] != bar["bar_ts"]:
                return None
        if terms_only:
            cash = body["rows"][0][2]
            if not _MONEY.fullmatch(cash) or Decimal(cash) <= 0:
                return None
            clock = [row[0] for row in body["rows"]]
            if any(type(t) is not int or (i and t <= clock[i - 1]) for i, t in enumerate(clock)):
                return None
            return {
                "starting_cash": cash,
                "first_bar_ms": clock[0],
                "last_bar_ms": clock[-1],
                "bar_count": len(clock),
                "clock_sha256": hashlib.sha256(_encode({"bars": clock})).hexdigest(),
            }
        return {
            "schema_version": "1",
            "basis": "backtest",
            "run_id": run["run_id"],
            "receipt_canonical_sha256": run["receipt_canonical_sha256"],
            "series_sha256": document["sha256"],
            **summarize(body["rows"], run["inputs"]["tf"]),
        }
    except (ValueError, OSError, TypeError, KeyError, ArithmeticError, RecursionError):
        return None


def summarize(rows: list, tf: str) -> dict:
    """Peak-to-mark loss and monthly returns at UTC bar timestamps. Never bridge a gap."""
    interval = TF_MS[tf]
    peak = previous = previous_ms = None
    points = []
    months = []
    for ts, value, baseline in rows:
        if (
            type(ts) is not int
            or (previous_ms is not None and ts <= previous_ms)
            or not _MONEY.fullmatch(value)
            or not _MONEY.fullmatch(baseline)
        ):
            raise ValueError
        equity = Decimal(value)
        peak = equity if peak is None else max(peak, equity)
        loss = format((peak - equity) / peak * 100, "f") if peak > 0 else None
        points.append([ts, value, baseline, loss])
        date = datetime.fromtimestamp(ts / 1000, timezone.utc)
        month = date.strftime("%Y-%m")
        gap = previous_ms is not None and ts - previous_ms != interval
        if not months or months[-1]["month"] != month:
            if months and gap:
                months[-1].update(gap=True, return_pct=None)
            start = equity if previous is None else previous
            partial_start = date.day != 1 or bool(date.hour or date.minute or date.second or date.microsecond)
            months.append({"month": month, "gap": False})
        current = months[-1]
        current["gap"] |= gap
        current["partial"] = (
            partial_start or datetime.fromtimestamp((ts + interval) / 1000, timezone.utc).month == date.month
        )
        current["return_pct"] = format((equity / start - 1) * 100, "f") if start > 0 and not current["gap"] else None
        previous_ms, previous = ts, equity
    return {"rows": points, "months": months}
