"""Immutable, local price-history imports. A candle or print cannot establish depth."""

import contextlib
import hashlib
import json
import os
import re
import stat
import threading
from bisect import bisect_left
from collections import OrderedDict
from pathlib import Path

from krellbot.data.kalshi_history import read_history
from krellbot.paths import atomic_write
from krellbot.predictions.public_http import PredictionReadError

_FORMAT = "kalshi-price-window-v1"
_DIGEST = re.compile(r"[a-f0-9]{64}")
_LIMIT = 4 * 1024 * 1024
_HOUR_MS = 3_600_000
_DAY_MS = 24 * _HOUR_MS


def _error(status=409):
    return PredictionReadError(status, "price_window_unavailable", "Preview this price window again.")


def _periods(candles):
    """Return each candle's period as (start_ms, end_ms]. Kalshi's end_period_ts is the inclusive end.

    Daily ends can fall at UTC or US Eastern midnight, so a daily candle starts at the previous end
    when that is at most 25 hours earlier, and otherwise 25 hours before its own end: a clock change
    never invents a gap. Other candles start one period before their end.
    """
    step = candles["period_minutes"] * 60_000
    shortest, longest = (step - _HOUR_MS, step + _HOUR_MS) if step == _DAY_MS else (step, step)
    periods = []
    previous = None
    for row in candles["rows"]:
        end = row["at_ms"]
        # Overlapping or closer ends cannot be aligned. Only the spring clock change shortens a day.
        if previous is not None and end - previous < step and end - previous != shortest:
            raise _error(502)
        start = end - longest if previous is None else max(previous, end - longest)
        periods.append((start, end))
        previous = end
    return periods


def _align(trades, candles):
    """Place each print in the window (start, end] once, in the present candle whose period holds it."""
    low, high = candles["start_ts"] * 1000, candles["end_ts"] * 1000
    # The reply can hold a candle ending at the start, which covers only earlier time, and prints
    # from the whole start and end seconds. A print at the start or after the end is outside.
    periods = [(start, end) for start, end in _periods(candles) if end > low]
    ends = [end for _, end in periods]
    groups = [{"end_ms": end, "trade_ids": []} for end in ends]
    unmatched, outside = [], []
    for trade in trades["rows"]:
        ts = trade["at_ms"]
        if not low < ts <= high:
            outside.append(trade["trade_id"])
            continue
        index = bisect_left(ends, ts)
        if index < len(ends) and ts > periods[index][0]:
            groups[index]["trade_ids"].append(trade["trade_id"])
        else:
            unmatched.append(trade["trade_id"])
    holes = []
    through = low
    for start, end in periods:
        if start > through:
            holes.append([through, start])
        through = end
    if through < high:
        holes.append([through, high])
    return groups, unmatched, outside, holes


def _replaceable(path: Path, sha: str) -> bool:
    """Whether an import may write the file named after this digest.

    Only a missing file, or a regular file whose bytes do not hash to its name, qualifies. A link,
    a folder or a file that matches its name is never replaced or removed.
    """
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return True
    if not stat.S_ISREG(info.st_mode):
        return False
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
    with os.fdopen(descriptor, "rb") as stream:
        raw = stream.read(_LIMIT + 1)
    return hashlib.sha256(raw).hexdigest() != sha


class Windows:
    """Retain eight bounded previews in the workstation process, separate from trading data."""

    def __init__(self):
        self._pending = OrderedDict()
        self._lock = threading.Lock()

    def preview(self, home, market, params, *, session, offline, transport):
        if set(params) != {"start_ts", "end_ts", "period_minutes"}:
            raise _error(400)
        source = {"offline": offline, "transport": transport}
        candles = read_history(home, market, {**params, "resource": "candles"}, **source)
        trades = read_history(
            home,
            market,
            {"start_ts": params["start_ts"], "end_ts": params["end_ts"], "resource": "trades"},
            **source,
        )
        alignment, unmatched, outside, holes = _align(trades, candles)
        window = {
            "format": _FORMAT,
            "market_id": market,
            "realism": "prices_only",
            "interval": "(start,end]",
            "candles": candles,
            "trades": trades,
            "alignment": alignment,
            "unmatched": unmatched,
            "outside": outside,
            "uncovered_ms": holes,
        }
        raw = json.dumps(window, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        if len(raw) > _LIMIT:
            raise _error(413)
        sha = hashlib.sha256(raw).hexdigest()
        aligned = sum(len(group["trade_ids"]) for group in alignment)
        summary = {
            "sha256": sha,
            "bytes": len(raw),
            "market_id": market,
            "origin": trades["origin"],
            "start_ts": candles["start_ts"],
            "end_ts": candles["end_ts"],
            "period_minutes": candles["period_minutes"],
            "realism": "prices_only",
            "trade_count": aligned + len(unmatched),
            "candle_count": len(alignment),
            "gap_count": len(holes),
            "uncovered_ms": holes,
            "unmatched_trades": len(unmatched),
            "aligned_trades": aligned,
            "outside_trades": len(outside),
            "coverage": {
                name: {key: section[key] for key in ("first_ms", "last_ms", "sources", "complete", "gaps")}
                for name, section in (("candles", candles), ("trades", trades))
            },
        }
        key = (session, market, sha)
        with self._lock:
            self._pending[key] = (summary, raw)
            self._pending.move_to_end(key)
            while len(self._pending) > 8:
                self._pending.popitem(last=False)
        return summary

    @staticmethod
    def _path(home: Path, sha: str) -> Path:
        if not isinstance(sha, str) or not _DIGEST.fullmatch(sha):
            raise _error(400)
        return home / "prediction-windows" / (sha + ".json")

    def save(self, home, market, sha, session):
        path = self._path(home, sha)
        with self._lock:
            pending = self._pending.get((session, market, sha))
            if not pending:
                raise _error()
            summary, raw = pending
            written = False
            try:
                # Files are named by their own hash, so one whose bytes do not match is broken.
                if _replaceable(path, sha):
                    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    written = True
                    atomic_write(path, raw)
                if self.download(home, market, sha) != raw:
                    raise _error()
            except (PredictionReadError, OSError):
                # Remove a broken file this import wrote, so a retry can succeed. A good file stays.
                if written:
                    with contextlib.suppress(OSError):
                        if _replaceable(path, sha):
                            path.unlink(missing_ok=True)
                raise
        return summary

    def download(self, home, market, sha):
        path = self._path(home, sha)
        if not path.is_file() or path.stat().st_size > _LIMIT:
            raise _error()
        with path.open("rb") as stream:
            raw = stream.read(_LIMIT + 1)
        if len(raw) > _LIMIT or hashlib.sha256(raw).hexdigest() != sha:
            raise _error()
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            raise _error() from None
        if not isinstance(data, dict) or data.get("format") != _FORMAT or data.get("market_id") != market:
            raise _error()
        return raw
