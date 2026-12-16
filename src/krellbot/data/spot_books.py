"""Bounded keyless L2 snapshots. Each request yields one observation or an explicit gap."""

import hashlib
import http.client
import json
import re
import time
from decimal import Decimal

from krellbot.tls import ssl_context

DEPTH = 50
_LIMIT = 4 * 1024 * 1024
_SYMBOL = {"coinbase": re.compile("[A-Z0-9]{2,12}-[A-Z0-9]{2,12}"), "kraken": re.compile("[A-Z0-9]{4,20}")}
_AMOUNT = re.compile(r"[0-9]{1,12}(?:\.[0-9]{1,18})?")
_KRAKEN_ALIAS = {"XBTUSD": "XXBTZUSD", "ETHUSD": "XETHZUSD", "XBTEUR": "XXBTZEUR", "ETHEUR": "XETHZEUR"}


def supported(venue: str, pair: str) -> bool:
    return venue in _SYMBOL and bool(_SYMBOL[venue].fullmatch(pair))


def _fetch(host: str, path: str) -> bytes:
    connection = http.client.HTTPSConnection(host, timeout=5, context=ssl_context())
    try:
        connection.request("GET", path, headers={"Accept": "application/json", "User-Agent": "Krellbot/spot-books"})
        response = connection.getresponse()
        if response.status != 200:  # Including redirects. Never follow an exchange-supplied URL.
            raise OSError
        raw = response.read(_LIMIT + 1)
        if len(raw) > _LIMIT:
            raise ValueError
        return raw
    finally:
        connection.close()


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError
    return data


def _levels(rows: list, *, asks: bool) -> list[list[str]]:
    if not isinstance(rows, list) or not rows:
        raise ValueError
    levels = []
    previous = None
    for row in rows:
        if not isinstance(row, list) or len(row) != 3 or type(row[2]) is not int or row[2] <= 0:
            raise ValueError
        if not all(isinstance(v, str) and _AMOUNT.fullmatch(v) and Decimal(v) > 0 for v in row[:2]):
            raise ValueError
        price = Decimal(row[0])
        if previous is not None and (previous >= price if asks else previous <= price):
            raise ValueError
        previous = price
        if len(levels) < DEPTH:
            levels.append(row[:2])
    return levels


def _decode(venue: str, pair: str, raw: bytes) -> dict:
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    if not isinstance(data, dict):
        raise TypeError
    sequence = None
    if venue == "kraken":
        result = data["result"]
        if data["error"] != [] or not isinstance(result, dict) or len(result) != 1:
            raise ValueError
        symbol = next(iter(result))
        if symbol not in (pair, _KRAKEN_ALIAS.get(pair)):
            raise ValueError
        data = result[symbol]
    else:
        if data.get("auction_mode", False) is not False or data.get("product_id", pair) != pair:
            raise ValueError
        if type(data["sequence"]) is not int or not 0 < data["sequence"] < 2**64:
            raise ValueError
        sequence = str(data["sequence"])
    asks = _levels(data["asks"], asks=True)
    bids = _levels(data["bids"], asks=False)
    if Decimal(bids[0][0]) >= Decimal(asks[0][0]):
        raise ValueError
    return {
        "status": "observed",
        "source_sequence": sequence,
        "asks": asks,
        "bids": bids,
        "truncated": any(len(data[side]) > DEPTH for side in ("asks", "bids")),
        "payload_sha256": hashlib.sha256(raw).hexdigest(),
    }


def observe(venue: str, pair: str) -> dict:
    if not supported(venue, pair):
        raise ValueError("Unsupported spot market")
    try:
        raw = (
            _fetch("api.exchange.coinbase.com", f"/products/{pair}/book?level=2")
            if venue == "coinbase"
            else _fetch("api.kraken.com", f"/0/public/Depth?pair={pair}&count={DEPTH}")
        )
        result = _decode(venue, pair, raw)
    except (ValueError, KeyError, TypeError, RecursionError):
        result = {"status": "gap", "gap": "invalid_book"}
    except (OSError, http.client.HTTPException):
        result = {"status": "gap", "gap": "provider_unavailable"}
    return {
        "schema_version": "1",
        "venue": venue,
        "pair": pair,
        "observed_ms": time.time_ns() // 1_000_000,
        "max_levels_per_side": DEPTH,
        **result,
    }
