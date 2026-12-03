"""Read-only HyperCore spot candles for bridged Unit Bitcoin, quoted in USDC."""

from __future__ import annotations

import json
import time
import urllib.request
from decimal import InvalidOperation
from typing import Any

from krellbot.data.candles import TF_MS
from krellbot.data.spot_public import read_public_json, validated_candle
from krellbot.pack.model import Candle

_INFO = "https://api.hyperliquid.xyz/info"
_PAGE = 500


class SpotInfoTransport:
    """The info service encodes public read requests as JSON POSTs."""

    def spot_meta(self):
        return self._query({"type": "spotMeta"})

    def candle_snapshot(self, asset: str, interval: str, start_ms: int, end_ms: int):
        return self._query(
            {
                "type": "candleSnapshot",
                "req": {"coin": asset, "interval": interval, "startTime": start_ms, "endTime": end_ms},
            }
        )

    @staticmethod
    def _query(payload: dict) -> Any:
        req = urllib.request.Request(
            _INFO,
            data=json.dumps(payload).encode(),
            headers={
                "Content-Type": "application/json",
                "User-Agent": "krellbot/0.1",
            },
        )
        return read_public_json(req)


def _spot_name(meta: Any) -> str:
    """Resolve token and pair indices from this response, never from a ticker alias."""
    if (
        not isinstance(meta, dict)
        or not isinstance(meta.get("tokens"), list)
        or not isinstance(meta.get("universe"), list)
    ):
        raise ValueError("Hyperliquid: invalid spot metadata")
    indices = []
    for asset in ("UBTC", "USDC"):
        matches = [t["index"] for t in meta["tokens"] if t.get("name") == asset]
        if len(matches) != 1 or type(matches[0]) is not int or matches[0] < 0:
            raise ValueError("Hyperliquid: missing or ambiguous spot token")
        indices.append(matches[0])
    matches = [m for m in meta["universe"] if m.get("tokens") == indices]
    if len(set(indices)) != 2 or len(matches) != 1:
        raise ValueError("Hyperliquid: missing or ambiguous spot market")
    market = matches[0]
    index = market["index"]
    if type(index) is not int or index < 0 or market["name"] != f"@{index}":
        raise ValueError("Hyperliquid: inconsistent spot market index")
    return market["name"]


def fetch_ubtc_usdc(pair: str, timeframe: str, transport: SpotInfoTransport) -> list[Candle]:
    if pair != "UBTC-USDC" or timeframe not in TF_MS:
        raise ValueError("Hyperliquid: supported spot pair is UBTC-USDC")
    step = TF_MS[timeframe]
    now = time.time_ns() // 1_000_000
    start = (now // step - _PAGE) * step
    try:
        market = _spot_name(transport.spot_meta())
        rows = transport.candle_snapshot(market, timeframe, start, now)
        if not isinstance(rows, list) or len(rows) > _PAGE + 1:
            raise ValueError("Hyperliquid: invalid candle snapshot")
        candles = {}
        for row in rows:
            ts = row["t"]
            if row["s"] != market or row["i"] != timeframe or type(ts) is not int or row["T"] != ts + step - 1:
                raise ValueError("Hyperliquid: wrong market or time window")
            candle = validated_candle(ts, row["o"], row["h"], row["l"], row["c"], row["v"])
            if ts < start or ts + step > now:
                continue
            if candles.setdefault(ts, candle) != candle:
                raise ValueError("Hyperliquid: conflicting bars at one timestamp")
    except (KeyError, TypeError, AttributeError, InvalidOperation) as exc:
        raise ValueError("Hyperliquid: malformed spot response") from exc
    return sorted(candles.values(), key=lambda c: c.ts_ms)
