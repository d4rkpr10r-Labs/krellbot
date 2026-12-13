"""Local discovery bookmarks. A saved label is never a quote, rule or execution input."""

from __future__ import annotations

import json
import time
from pathlib import Path

from krellbot import paths
from krellbot.application.markets import _MARKET_IDS, PROVIDERS
from krellbot.predictions.public_http import PredictionReadError
from krellbot.run.lock import TickLock


def watch_path(home: Path) -> Path:
    return home / "markets" / "watchlist-v1.json"


def _identity(row: dict) -> tuple[str, str]:
    provider, market = row["provider"], row["market_id"]
    if not isinstance(market, str) or not _MARKET_IDS[provider].fullmatch(market):
        raise ValueError
    return provider, market


def _valid(item: dict) -> bool:
    title = item["title"]
    return (
        item.keys() == {"provider", "market_id", "title", "saved_at_ms"}
        and isinstance(title, str)
        and title.isprintable()
        and len(title) <= 512
        and bool(title.strip())
        and type(item["saved_at_ms"]) is int
        and item["saved_at_ms"] > 0
    )


def _read(home: Path) -> dict:
    try:
        payload = json.loads(watch_path(home).read_bytes())
        if not isinstance(payload, dict) or type(payload.get("version")) is not int or payload["version"] != 1:
            raise ValueError
        items = payload["items"]
        if not isinstance(items, list) or not all(isinstance(i, dict) and _valid(i) for i in items):
            raise ValueError
        indexed = {_identity(i): i for i in items}
        if len(items) != len(indexed):
            raise ValueError
        return indexed
    except FileNotFoundError:
        return {}
    except (KeyError, ValueError, TypeError, OSError, RecursionError) as exc:
        raise PredictionReadError(409, "watchlist_unreadable", "Cannot read watchlist.") from exc


def _view(rows: dict) -> dict:
    return {
        "version": 1,
        "coverage": {p: sum(provider == p for provider, _ in rows) for p in PROVIDERS},
        "items": list(rows.values()),
    }


def saved_markets(home: Path) -> dict:
    return _view(_read(home))


def change_watchlist(home: Path, body: dict) -> dict:
    try:
        key = _identity(body)
        fields = {"action", "provider", "market_id"}
        if body["action"] == "save" and body.keys() == fields | {"title"}:
            item = {**body, "saved_at_ms": time.time_ns() // 1_000_000}
            del item["action"]
            if not _valid(item):
                raise ValueError
        elif body["action"] == "remove" and body.keys() == fields:
            item = None
        else:
            raise ValueError
    except (KeyError, ValueError, TypeError) as exc:
        raise PredictionReadError(400, "invalid_watch", "Choose a valid prediction market.") from exc
    with TickLock(home, "prediction-watchlist") as locked:
        if not locked:
            raise PredictionReadError(409, "watchlist_busy", "Watchlist busy.")
        rows = _read(home)
        if item is None:
            from krellbot.application.watch_activity import discard_pending

            try:
                discard_pending(home, *key)
            except OSError as exc:
                raise PredictionReadError(409, "watchlist_busy", "Cannot cancel pending activity.") from exc
            rows.pop(key, None)
        else:
            rows.setdefault(key, item)
        payload = {"version": 1, "items": list(rows.values())}
        watch_path(home).parent.mkdir(parents=True, exist_ok=True)
        paths.atomic_write(watch_path(home), (json.dumps(payload, sort_keys=True) + "\n").encode())
        return _view(rows)
