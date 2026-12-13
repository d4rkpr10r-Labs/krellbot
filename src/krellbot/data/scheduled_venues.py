"""The venues the scheduled tick fetches public candles from, and their hosts.

The tick (`krellbot tick`, the scheduler's entry) reads public candles for
every armed venue through `fetch_public_candles`. This module owns that
venue set so other readers name exactly the venues and hosts the tick
already contacts: the web history fetch (`application/history_fetch`) offers
only these hosts, and later milestones reuse the set. `cli._default_fetch`
dispatches here unchanged.

Each venue's host is read from its fetcher's own URL constant, so the list
cannot drift from what the fetchers actually call.
"""

from __future__ import annotations

from types import MappingProxyType
from urllib.parse import urlsplit

from krellbot import secrets as kb_secrets
from krellbot.data.binance_public import KLINES_URL as _BINANCE_KLINES_URL
from krellbot.data.coinbase_public import COINBASE_URL as _COINBASE_URL
from krellbot.data.kraken_public import OHLC_URL as _KRAKEN_OHLC_URL
from krellbot.data.mexc_public import KLINES_URL as _MEXC_KLINES_URL
from krellbot.data.spot_public import SPOT_FEEDS
from krellbot.pack.venue_registry import PUBLIC_MARKETS

# Venues with their own public candle fetcher, in dispatch order.
_OWN_FETCH_VENUES: tuple[str, ...] = ("kraken", "coinbase", "binance", "mexc")
# Public spot feeds (`data/spot_public`) the tick fetches: those that are paper or live venues.
_SPOT_FETCH_VENUES: tuple[str, ...] = tuple(
    venue for venue in SPOT_FEEDS if venue in kb_secrets.VENUES and venue not in _OWN_FETCH_VENUES
)

# The venues the scheduled tick fetches public candles for, in dispatch order.
SCHEDULED_FETCH_VENUES: tuple[str, ...] = _OWN_FETCH_VENUES + _SPOT_FETCH_VENUES

_CANDLE_URLS = {
    "kraken": _KRAKEN_OHLC_URL,
    "coinbase": _COINBASE_URL,
    "binance": _BINANCE_KLINES_URL,
    "mexc": _MEXC_KLINES_URL,
    **{venue: SPOT_FEEDS[venue].url for venue in _SPOT_FETCH_VENUES},
}

# The one public candle host each scheduled venue's fetch contacts.
PUBLIC_CANDLE_HOSTS = MappingProxyType(
    {venue: str(urlsplit(_CANDLE_URLS[venue]).hostname) for venue in SCHEDULED_FETCH_VENUES}
)


def fetch_public_candles(venue: str, pair: str, tf: str, transport, *, include_forming: bool = False):
    """Dispatch to the real public fetch for `venue`.

    `transport` is unused for Kraken (its public fetch talks urllib directly);
    it is required for Coinbase, Binance, and MEXC. Tests inject their own `fetch` so the real
    HTTP functions are never called from the test suite.

    ``include_forming`` keeps the in-progress bar for paper fill pricing; the
    default closed-only path stays for research / signal evaluation.
    """
    from krellbot.data import drop_future, fetch_coinbase_candles, fetch_kraken_ohlc

    if venue == "kraken":
        return fetch_kraken_ohlc(pair, tf, include_forming=include_forming)
    if venue == "coinbase":
        candles = fetch_coinbase_candles(pair, tf, transport)
        if include_forming:
            import time

            return drop_future(candles, time.time_ns() // 1_000_000)
        return candles
    if venue == "binance":
        from krellbot.data.binance_public import fetch_binance_candles

        return fetch_binance_candles(pair, tf, transport, include_forming=include_forming)
    if venue == "mexc":
        from krellbot.data.mexc_public import fetch_mexc_candles

        return fetch_mexc_candles(pair, tf, transport, include_forming=include_forming)
    from krellbot.data.spot_public import SPOT_FEEDS, fetch_spot_candles

    if (venue in PUBLIC_MARKETS and PUBLIC_MARKETS[venue] == pair) or (
        venue in SPOT_FEEDS and venue in kb_secrets.VENUES
    ):
        if venue == "hyperliquid":
            from krellbot.data.hyperliquid_public import fetch_ubtc_usdc

            candles = fetch_ubtc_usdc(pair, tf, transport)
        else:
            candles = fetch_spot_candles(venue, pair, tf, transport, include_forming=include_forming)
        if include_forming:
            import time

            from krellbot.data.candles import TF_MS

            # A paper tick must have a completed signal bar from the most
            # recently finished interval. Historical research has no such gate.
            now_ms = time.time_ns() // 1_000_000
            period = TF_MS[tf]
            if not any(period <= now_ms - candle.ts_ms < 2 * period for candle in candles):
                raise ValueError("stale public signal candles")
        return candles
    raise ValueError(f"unsupported venue for fetch: {venue!r}")


__all__ = ["PUBLIC_CANDLE_HOSTS", "SCHEDULED_FETCH_VENUES", "fetch_public_candles"]
