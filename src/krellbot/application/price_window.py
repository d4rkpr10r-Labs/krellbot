"""Immutable, local price-history imports. A candle or print cannot establish depth."""

import hashlib
import json
import re
import threading
from bisect import bisect_right
from collections import OrderedDict
from itertools import pairwise
from pathlib import Path

from krellbot.data.kalshi_history import read_history
from krellbot.paths import atomic_write
from krellbot.predictions.public_http import PredictionReadError

_FORMAT = "kalshi-price-window-v1"
_DIGEST = re.compile(r"[a-f0-9]{64}")
_LIMIT = 4 * 1024 * 1024


def _error(status=409):
    return PredictionReadError(status, "price_window_unavailable", "Preview this price window again.")


def _align(trades, candles):
    """Match each print once to a present candle, using [start, end)."""
    step = candles["period_minutes"] * 60_000
    ends = [row["at_ms"] for row in candles["rows"]]
    if any(b - a < step for a, b in pairwise(ends)):
        raise _error(502)
    groups = [{"end_ms": end, "trade_ids": []} for end in ends]
    unmatched = []
    for trade in trades["rows"]:
        ts = trade["at_ms"]
        index = bisect_right(ends, ts)
        if index < len(ends) and ts >= ends[index] - step:
            groups[index]["trade_ids"].append(trade["trade_id"])
        else:
            unmatched.append(trade["trade_id"])
    # Count holes in covered time, independently of whether the provider
    # returned the preceding candle ending exactly at the requested start.
    through = candles["start_ts"] * 1000
    holes = []
    for end in ends:
        if end - step > through:
            holes.append([through, end - step])
        through = end
    if through < candles["end_ts"] * 1000:
        holes.append([through, candles["end_ts"] * 1000])
    return groups, unmatched, holes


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
        alignment, unmatched, holes = _align(trades, candles)
        window = {
            "format": _FORMAT,
            "market_id": market,
            "realism": "prices_only",
            "interval": "[start,end)",
            "candles": candles,
            "trades": trades,
            "alignment": alignment,
            "unmatched": unmatched,
            "uncovered_ms": holes,
        }
        raw = json.dumps(window, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        if len(raw) > _LIMIT:
            raise _error(413)
        sha = hashlib.sha256(raw).hexdigest()
        summary = {
            "sha256": sha,
            "bytes": len(raw),
            "market_id": market,
            "origin": trades["origin"],
            "start_ts": candles["start_ts"],
            "end_ts": candles["end_ts"],
            "period_minutes": candles["period_minutes"],
            "realism": "prices_only",
            "trade_count": len(trades["rows"]),
            "candle_count": len(candles["rows"]),
            "gap_count": len(holes),
            "uncovered_ms": holes,
            "unmatched_trades": len(unmatched),
            "aligned_trades": len(trades["rows"]) - len(unmatched),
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
            written = not path.exists()
            if written:
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                atomic_write(path, raw)
            try:
                if self.download(home, market, sha) != raw:
                    raise _error()
            except (PredictionReadError, OSError):
                # Never keep a file this import wrote but could not verify, so a retry can succeed.
                # Someone else's file stays: the import refuses to replace it.
                if written:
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
