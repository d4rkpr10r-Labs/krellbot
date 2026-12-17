"""Track large changes between consecutive public YES books of a watched contract."""

from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal
from pathlib import Path

from krellbot.paths import atomic_write

KIND = "watchlist_unusual_activity"


def _identity(provider: str, market_id: str) -> str:
    if provider not in ("kalshi", "polymarket") or not re.fullmatch(r"[a-zA-Z0-9._:-]{1,256}", market_id):
        raise ValueError("Invalid watch")
    return hashlib.sha256(f"{provider}:{market_id}".encode()).hexdigest()[:16]


def _midpoint(provider: str, market_id: str, book: dict) -> Decimal:
    if book["provider"] != provider or book["market_id"] != market_id or type(book["observed_at_ms"]) is not int:
        raise ValueError("Invalid observation")
    bid = max(Decimal(row["price"]) for row in book["yes_bids"] if Decimal(row["quantity"]) > 0)
    ask = min(Decimal(row["price"]) for row in book["yes_asks"] if Decimal(row["quantity"]) > 0)
    if not 0 <= bid <= ask <= 1:
        raise ValueError("Invalid book")
    return (bid + ask) / 2


def record_watch_activity(
    home: Path, provider: str, market_id: str, prior_book: dict, latest_book: dict, *, saved_at: int | None = None
) -> None:
    """The watch collector supplies consecutive observations. No market fetch or order here."""
    try:
        key = _identity(provider, market_id)
        delta = _midpoint(provider, market_id, latest_book) - _midpoint(provider, market_id, prior_book)
        stamp = latest_book["observed_at_ms"]
        if abs(delta) < Decimal("0.10") or not 0 <= prior_book["observed_at_ms"] < stamp:
            return
        path = home / "run" / "watch-activity" / f"{key}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and json.loads(path.read_bytes())[2] >= stamp:
            return
        atomic_write(path, json.dumps([provider, market_id, stamp, saved_at]).encode())
    except (OSError, ValueError, ArithmeticError, TypeError, KeyError, IndexError):
        return


def recent_activity(home: Path, now: int):
    for provider, market, stamp, _ in recent_markers(home, now):
        yield provider, market, stamp


def recent_markers(home: Path, now: int):
    for path in (home / "run" / "watch-activity").glob("*.json"):
        try:
            raw = path.read_bytes()
            marker = json.loads(raw)
            if not isinstance(marker, list) or len(marker) not in (3, 4):
                continue
            provider, market, stamp = marker[:3]
            if path.stem == _identity(provider, market) and type(stamp) is int and 0 <= now - stamp // 1000 < 86400:
                yield provider, market, stamp // 1000, hashlib.sha256(raw).hexdigest()[:16]
        except (OSError, ValueError, TypeError):
            continue


def discard_pending(home: Path, provider: str, market: str) -> None:
    """Caller owns the watch lock. Invalidate even a same-millisecond re-save."""
    path = home / "run" / "watch-activity" / f"{_identity(provider, market)}.json"
    path.unlink(missing_ok=True)


def deliverable(home: Path, provider: str, market: str, marker_id: str) -> bool:
    """Check the exact watch again, releasing the lock before the sender runs."""
    from krellbot.application import watchlist
    from krellbot.predictions.public_http import PredictionReadError
    from krellbot.run.lock import TickLock

    try:
        with TickLock(home, "prediction-watchlist") as locked:
            if not locked:
                return False
            path = home / "run" / "watch-activity" / f"{_identity(provider, market)}.json"
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest()[:16] != marker_id:
                return False
            venue, key, stamp, generation = json.loads(raw)
            if (venue, key) != (provider, market) or type(stamp) is not int:
                return False
            if generation is None:
                return not watchlist.watch_path(home).exists()
            current = watchlist._read(home).get((provider, market))
            return type(generation) is int and current is not None and current["saved_at_ms"] == generation
    except (OSError, ValueError, TypeError, PredictionReadError, RecursionError):
        return False
