"""Read-only coverage and last checks. No credential or provider calls."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from krellbot import config, journal
from krellbot.application import alerts, markets, prediction_runs
from krellbot.application.history_fetch import HISTORY_FETCH_VENUES
from krellbot.application.paper import _PAPER_SLIPPAGE_BPS, _PAPER_TAKER_BPS
from krellbot.application.research import FEE_MODEL
from krellbot.data.scheduled_venues import PUBLIC_CANDLE_HOSTS
from krellbot.data.spot_public import supported_spot_pairs
from krellbot.pack.venue_registry import PUBLIC_MARKETS, paper_venues
from krellbot.predictions.edge import MAX_AGE_MS
from krellbot.predictions.fees import FEE_MODEL_VERSION
from krellbot.predictions.public_http import _ALLOWED_HOSTS
from krellbot.service.container import TICK_PERIOD_SECONDS, next_tick_at
from krellbot.storage.database import StoreError

# Public feeds describe the others. Only list the instruments demonstrated by
# fixtures, even when the venue's public endpoint accepts more symbols.
_PAIRS = {
    "kraken": ("XXBTZUSD", "SUIUSD", "ETHUSD"),
    "coinbase": ("BTC-USD", "ETH-USD"),
    "binance": ("BTCUSDT",),
    "mexc": ("BTCUSDT",),
    "pionex": ("BTC-USDT",),
    "ourbit": ("BTCUSDT",),
    "toobit": ("BTCUSDT",),
    "xt": ("BTCUSDT",),
    "deepcoin": ("BTC-USDT",),
    "btcc": ("BTCUSDT",),
}


def coverage(version: int = 1) -> dict:
    """Public capabilities, without local state. This also pins the offline picker."""
    spot = {}
    for venue in sorted(paper_venues(version)):
        if venue in PUBLIC_MARKETS:
            hosted = venue == "hollaex"
            spot[venue] = {
                "instruments": {PUBLIC_MARKETS[venue]: ["1h", "4h", "1d"]},
                "source": "api.hollaex.com" if hosted else "api.hyperliquid.xyz",
                "coverage": "public",
                "file_only": False,
                "schedule": "hourly",
                "fee_basis": "hosted tier one, BTC on buys, USDT on sells" if hosted else "fixed USDC taker, per side",
                "fee_bps": None if hosted else 7,
                "slippage_bps": _PAPER_SLIPPAGE_BPS,
                "history_fetch": False,
            }
            continue
        public = venue in PUBLIC_CANDLE_HOSTS
        pairs = _PAIRS.get(venue) or supported_spot_pairs(venue)
        if venue == "coinbase" and version == 2:
            pairs = (*pairs, "SOL-USD", "LINK-USD")
        spot[venue] = {
            "instruments": {pair: ["1h"] if pair in ("ETHUSD", "ETH-USD") else ["1h", "4h", "1d"] for pair in pairs},
            "source": PUBLIC_CANDLE_HOSTS.get(venue, "local CSV"),
            "coverage": "public" if public else "file",
            "file_only": not public,
            "schedule": "hourly" if public else "none",
            "fee_basis": FEE_MODEL,
            "fee_bps": _PAPER_TAKER_BPS[venue],
            "slippage_bps": _PAPER_SLIPPAGE_BPS,
            "history_fetch": venue in HISTORY_FETCH_VENUES,
        }
    events = {}
    for provider in markets.PROVIDERS:
        kalshi = provider == "kalshi"
        events[provider] = {
            "source": sorted(_ALLOWED_HOSTS[provider]),
            "instrument": "market_id",
            "coverage": "binary",
            "file_only": False,
            "interval": "snapshot",
            "schedule": "rotation",
            "max_age_ms": MAX_AGE_MS,
            "fee_basis": "series and event taker schedule" if kalshi else "market taker rate",
            "fee_model": FEE_MODEL_VERSION if kalshi else "polymarket-usdc-taker-v1",
        }
    return {"spot": spot, "events": events}


def _spot_checks(home: Path, now: int) -> list[dict]:
    try:
        armed = [record for record in config.load_config(home).armed if record.mode == "paper"]
    except (OSError, ValueError):
        return []
    records = journal.read_records_lenient(home) if armed else []
    out = []
    for record in armed:
        ticks = [
            tick
            for tick in alerts.current_arm_ticks(records, record)
            if tick["ts"] <= now and tick["detail"].get("mode") == "paper"
        ]
        if ticks:
            out.append(
                {
                    "venue": record.venue,
                    "pair": record.pair,
                    "last_check_ms": int(1000 * ticks[-1]["ts"]),
                }
            )
    return out


def _event_checks(home: Path, now: int) -> list[dict]:
    try:
        runs = prediction_runs._read_runs(home / "ops.sqlite")
        latest: dict[tuple[str, str], int] = {}
        for run in runs:
            key = run["provider"], run["market_id"]
            stamp = run["last_check_ms"]
            if type(stamp) is int and 0 < stamp <= now * 1000:
                latest[key] = max(latest.get(key, 0), stamp)
        return [
            {"provider": provider, "market_id": market_id, "last_check_ms": stamp}
            for (provider, market_id), stamp in sorted(latest.items())
        ]
    except (ValueError, KeyError, TypeError, sqlite3.Error, OSError, StoreError):
        return []


def _next_tick(now: int, scheduler: dict) -> int:
    # OS units run at minute 1 local time. The container uses UTC, which
    # differs in zones with a half-hour or quarter-hour offset.
    if scheduler.get("kind") == "container":
        return next_tick_at(now)
    local = time.localtime(now)
    elapsed = local.tm_min * 60 + local.tm_sec
    return now + (60 - elapsed - 1) % TICK_PERIOD_SECONDS + 1


def capabilities(home: Path, *, now: int, scheduler: dict | None, version: int = 1) -> dict:
    enabled = (scheduler or {}).get("enabled")
    return {
        "schema_version": str(version),
        "as_of_ms": now * 1000,
        "coverage": coverage(version),
        "last_checks": {"spot": _spot_checks(home, now), "events": _event_checks(home, now)},
        "scheduler": {
            "enabled": enabled,
            "next_tick_ms": _next_tick(now, scheduler) * 1000 if enabled is True else None,
            "tick_interval_ms": TICK_PERIOD_SECONDS * 1000,
            "prediction_offline": markets.prediction_offline(),
            "max_prediction_runs": prediction_runs.MAX_SCHEDULED_RUNS,
        },
    }
