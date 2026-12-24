"""Bounded keyless L2 snapshots. Each request yields one observation or an explicit gap."""

import hashlib
import http.client
import json
import re
import threading
import time
import urllib.error
import urllib.request
from decimal import Decimal
from time import monotonic

from krellbot.predictions.public_http import MAX_BODY, _NoRedirect
from krellbot.tls import ssl_context

DEPTH = 50
# The longest one book read may take, from opening the connection to the last byte.
READ_S = 10
# The one public host each venue's book comes from. No other host is ever asked.
_HOSTS = {"coinbase": "api.exchange.coinbase.com", "kraken": "api.kraken.com"}
_SYMBOL = {"coinbase": re.compile("[A-Z0-9]{2,12}-[A-Z0-9]{2,12}"), "kraken": re.compile("[A-Z0-9]{4,20}")}
_AMOUNT = re.compile(r"[0-9]{1,12}(?:\.[0-9]{1,18})?")
# Kraken answers under its asset-pair key. For older assets the key puts an X or Z
# before each three-character code, so XBTUSD arrives as XXBTZUSD. A key with the
# prefix on one side only, such as USDTZUSD for USDTUSD, is refused: dropping one
# letter can name another market (AVAXUSD would read AVAUSD). Ask for Kraken's key.
_KRAKEN_KEY = re.compile("[XZ]([A-Z0-9]{3})[XZ]([A-Z0-9]{3})")


class RateLimited(OSError):
    """The exchange answered 429. ``retry_after`` is its Retry-After in whole seconds, or None."""

    def __init__(self, retry_after: int | None):
        super().__init__("The exchange asked for fewer requests")
        self.retry_after = retry_after


def _retry_after(headers) -> int | None:
    """A Retry-After given in seconds. An HTTP date or anything else gives None."""
    value = str(headers.get("Retry-After", "")).strip() if headers is not None else ""
    return int(value) if re.fullmatch("[0-9]{1,9}", value) else None


def supported(venue: str, pair: str) -> bool:
    return venue in _SYMBOL and bool(_SYMBOL[venue].fullmatch(pair))


def _fetch(host: str, path: str) -> bytes:
    """One GET through the same keyless public opener as prediction market reads.

    No redirect is followed, each socket wait times out after 5 seconds and
    a body over ``MAX_BODY`` is refused. Proxy settings apply as for every
    other public read.
    """
    if host not in _HOSTS.values():
        raise ValueError("Not a public spot book host")
    request = urllib.request.Request(
        f"https://{host}{path}", headers={"Accept": "application/json", "User-Agent": "Krellbot/spot-books"}
    )
    opener = urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPSHandler(context=ssl_context()))
    try:
        with opener.open(request, timeout=5) as response:
            if response.status != 200:
                raise OSError("Unexpected response status")
            raw = response.read(MAX_BODY + 1)
    except urllib.error.HTTPError as exc:
        exc.close()  # Including redirects. Never follow an exchange-supplied URL.
        if exc.code == 429:
            raise RateLimited(_retry_after(exc.headers)) from None
        raise OSError("The exchange refused the request") from None
    if len(raw) > MAX_BODY:
        raise ValueError("Response exceeds the size limit")
    return raw


# Per venue, each read that has started, with the time it must end by. Reads on one venue may
# overlap, as when a preview and a pass run at once, but none starts while one is past its time.
_reads: dict[str, list[tuple[threading.Thread, float]]] = {}
_reads_lock = threading.Lock()


def _fetch_by_deadline(venue: str, host: str, path: str) -> bytes:
    """Run ``_fetch`` on its own thread and stop waiting after ``READ_S`` seconds.

    Each socket wait ends after 5 seconds, but a reply that keeps arriving a
    few bytes at a time could hold a read far longer. A late read is a gap.
    """
    outcome = []

    def run():
        try:
            outcome.append((True, _fetch(host, path)))
        except BaseException as exc:  # noqa: BLE001 - raised again on the waiting thread
            outcome.append((False, exc))

    thread = threading.Thread(target=run, name=f"spot-book-{venue}", daemon=True)
    with _reads_lock:
        now = monotonic()
        reads = [(read, end) for read, end in _reads.get(venue, ()) if read.is_alive()]
        _reads[venue] = reads
        if any(end <= now for _, end in reads):
            raise TimeoutError("An earlier read from this exchange has not ended")
        reads.append((thread, now + READ_S))
        thread.start()
    thread.join(READ_S)
    if thread.is_alive():
        raise TimeoutError("The book read took too long")
    ok, value = outcome[0]
    if not ok:
        raise value
    return value


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError
    return data


def _finite(constant: str):
    raise ValueError("Non-finite JSON number")


def _kraken_names(key: str, pair: str) -> bool:
    """Whether Kraken's answer key names the requested pair: the pair itself or its asset-pair key."""
    legacy = _KRAKEN_KEY.fullmatch(key)
    return key == pair or (legacy is not None and "".join(legacy.groups()) == pair)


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
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_finite)
    if not isinstance(data, dict):
        raise TypeError
    sequence = None
    if venue == "kraken":
        # Kraken reports an unknown pair or a rate limit in the body of an HTTP 200 reply.
        # Any entry, even a warning beside a result, means the exchange sent no usable book.
        if isinstance(data.get("error"), list) and data["error"]:
            raise OSError("The exchange refused the request")
        result = data["result"]
        if data["error"] != [] or not isinstance(result, dict) or len(result) != 1:
            raise ValueError
        symbol = next(iter(result))
        if not _kraken_names(symbol, pair):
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


def observe(venue: str, pair: str, *, refused=None) -> dict:
    """One book read. ``refused`` is told of a rate limit reply, so a caller can honour its Retry-After.

    The row is the same either way.
    """
    if not supported(venue, pair):
        raise ValueError("Unsupported spot market")
    try:
        # Coinbase sends its whole aggregated book. Only the best DEPTH levels per side are kept.
        raw = (
            _fetch_by_deadline(venue, _HOSTS["coinbase"], f"/products/{pair}/book?level=2")
            if venue == "coinbase"
            else _fetch_by_deadline(venue, _HOSTS["kraken"], f"/0/public/Depth?pair={pair}&count={DEPTH}")
        )
        result = _decode(venue, pair, raw)
    except (ValueError, KeyError, TypeError, RecursionError):
        result = {"status": "gap", "gap": "invalid_book"}
    except (OSError, http.client.HTTPException) as exc:
        if refused is not None and isinstance(exc, RateLimited):
            refused(exc)
        result = {"status": "gap", "gap": "provider_unavailable"}
    return {
        "schema_version": "1",
        "venue": venue,
        "pair": pair,
        "observed_ms": time.time_ns() // 1_000_000,
        "max_levels_per_side": DEPTH,
        **result,
    }
