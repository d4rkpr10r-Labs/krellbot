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


def record_watch_activity(home: Path, provider: str, market_id: str, prior_book: dict, latest_book: dict) -> None:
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
        atomic_write(path, json.dumps([provider, market_id, stamp]).encode())
    except (OSError, ValueError, ArithmeticError, TypeError, KeyError, IndexError):
        return


def recent_activity(home: Path, now: int):
    for path in (home / "run" / "watch-activity").glob("*.json"):
        try:
            provider, market, stamp = json.loads(path.read_bytes())
            if path.stem == _identity(provider, market) and type(stamp) is int and 0 <= now - stamp // 1000 < 86400:
                yield provider, market, stamp // 1000
        except (OSError, ValueError, TypeError):
            continue
