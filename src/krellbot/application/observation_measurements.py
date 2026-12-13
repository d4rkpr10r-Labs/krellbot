"""Local book age at delivery. Paired probes are never appended to the paper ledger."""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from pathlib import Path

from krellbot import paths
from krellbot.application.markets import _MARKET_IDS
from krellbot.data import spot_books
from krellbot.data.stream_snapshots import MAX_DELAY_MS, choose_mode
from krellbot.predictions.public_http import PredictionReadError

DAY = 86_400_000
LIMIT = 2048
FIELDS = {"provider", "key", "identity", "at_ms", "mode", "rest", "stream", "fallback"}
MODES = ("rest", "stream", "compare")


def _target(home, fixture):
    return Path(home) / "run" / ("fixture-book-age-v1.json" if fixture else "public-book-age-v1.json")


def _read(home, fixture):
    try:
        with _target(home, fixture).open("rb") as source:
            blob = source.read(1024 * 1024 + 1)
    except FileNotFoundError:
        return []
    if len(blob) > 1024 * 1024:
        raise ValueError
    rows = json.loads(blob, object_pairs_hook=spot_books._unique)
    if not isinstance(rows, list) or len(rows) > LIMIT:
        raise ValueError
    for row in rows:
        if not isinstance(row, dict) or row.keys() != FIELDS:
            raise ValueError
        p, key = row["provider"], row["key"]
        if (
            not isinstance(p, str)
            or not isinstance(key, str)
            or not (p in _MARKET_IDS and _MARKET_IDS[p].fullmatch(key) or spot_books.supported(p, key))
            or not isinstance(row["identity"], str)
            or not re.fullmatch("[0-9a-f]{64}", row["identity"])
            or row["mode"] not in MODES
            or type(row["fallback"]) is not bool
            or type(row["at_ms"]) is not int
            or not 0 <= row["at_ms"] < 2**53
            or any(
                row[t] is not None and (type(row[t]) is not int or not 0 <= row[t] < 2**53) for t in ("rest", "stream")
            )
        ):
            raise ValueError
    return rows


def _stats(values):
    unknown = values.count(None)
    return {
        "attempts": len(values),
        "unknown": unknown,
        "p95_ms": sorted(values)[math.ceil(0.95 * len(values)) - 1] if values and not unknown else None,
    }


def _selection(rows, now):
    pairs = []
    previous = -1
    for row in rows:
        if row["at_ms"] > now:
            return [], "rest"
        mode = row["mode"]
        if (
            row["fallback"]
            or not previous < row["at_ms"]
            or now - row["at_ms"] > DAY
            or any((row[t] is None or row[t] > MAX_DELAY_MS) for t in ("rest", "stream") if mode in (t, "compare"))
        ):
            pairs.clear()
        elif mode == "compare":
            pairs.append(row)
        previous = row["at_ms"]
    pairs = pairs[-30:]
    return pairs, choose_mode([p["rest"] for p in pairs], [p["stream"] for p in pairs])


def _group(rows):
    groups = {}
    for row in rows:
        groups.setdefault((row["provider"], row["key"], row["identity"]), []).append(row)
    return groups


def report(home, now=None, *, fixture=False):
    now = time.time_ns() // 1000000 if now is None else now
    items = []
    for (provider, key, identity), rows in sorted(_group(_read(home, fixture)).items()):
        pairs, mode = _selection(rows, now)
        items.append(
            {
                "provider": provider,
                "market": key,
                "identity": identity,
                "at_ms": rows[-1]["at_ms"],
                "scope": "provider_time" if provider == "polymarket" else "local_receipt",
                "rest": _stats([r["rest"] for r in rows if r["mode"] != "stream" or r["fallback"]]),
                "stream": _stats([r["stream"] for r in rows if r["mode"] != "rest"]),
                "pairs": len(pairs),
                "paired_p95_ms": {t: _stats([r[t] for r in pairs])["p95_ms"] for t in ("rest", "stream")},
                "fallbacks": sum(r["fallback"] for r in rows),
                "mode": mode,
            }
        )
    return {"source": "fixture" if fixture else "public_worker_v1", "items": items}


def _age(book, provider, key, now):
    if not isinstance(book, dict):
        return None
    if provider in _MARKET_IDS:
        if (book.get("provider"), book.get("market_id")) != (provider, key):
            return None
        stamp = book.get("observed_at_ms")
        if provider == "kalshi":
            # The REST HTTP Date can only reduce its observed time. Compare both local receipt stamps.
            stamp = book.get("received_at_ms", stamp)
    else:
        if (book.get("venue"), book.get("pair"), book.get("status")) != (provider, key, "observed"):
            return None
        stamp = book.get("observed_ms")
    return now - stamp if type(stamp) is int and 0 <= stamp <= now else None


class MeasuredBooks:
    """Single writer under the foreground worker lock. Reserve an unknown before every attempt."""

    def __init__(self, home, mode, stream, *, fixture=False):
        if mode not in (*MODES, "auto"):
            raise ValueError
        self.home, self.mode, self.stream, self.fixture = home, mode, stream, fixture
        self.clock = stream.clock
        self.counts = {"rest": 0, "stream": 0, "fallback": 0}

    def read(self, provider, key, rest, instrument=None):
        now = self.clock()
        identity = hashlib.sha256(json.dumps(instrument, sort_keys=True).encode()).hexdigest()
        try:
            rows = _read(self.home, self.fixture)
        except (ValueError, OSError, RecursionError):
            self.counts["rest"] += 1
            return rest()
        mode = self.mode
        if mode == "auto":
            _, mode = _selection(_group(rows).get((provider, key, identity), []), now)
        event = {
            "provider": provider,
            "key": key,
            "identity": identity,
            "at_ms": now,
            "mode": mode,
            "rest": None,
            "stream": None,
            "fallback": False,
        }
        rows = rows[-(LIMIT - 1) :] + [event]

        def save():
            _target(self.home, self.fixture).parent.mkdir(parents=True, exist_ok=True)
            paths.atomic_write(_target(self.home, self.fixture), json.dumps(rows, separators=(",", ":")).encode())

        def read_rest():
            self.counts["rest"] += 1
            book = rest()
            event["rest"] = _age(book, provider, key, self.clock())
            return book

        def fallback():
            if mode == "compare":
                return None
            event["fallback"] = True
            self.counts["fallback"] += 1
            return read_rest()

        save()
        try:
            if mode == "rest":
                return read_rest()
            baseline = read_rest() if mode == "compare" else None
            try:
                book = self.stream.read(provider, key, fallback, instrument)
            except PredictionReadError:
                if mode != "compare":
                    raise
                book = None
            if not event["fallback"] and book is not None:
                self.counts["stream"] += 1
                event["stream"] = _age(book, provider, key, self.clock())
            return baseline if mode == "compare" else book
        finally:
            save()
