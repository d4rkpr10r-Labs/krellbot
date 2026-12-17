"""How each venue the engine knows writes its own name (M46.H1).

One registry: venue id to the venue's own public spelling of its name
("OKX", "Crypto.com", "Binance.US"). The venue capability matrix
(``application.venue_capabilities``) serves it as each record's
``display_name``, and the workstation's screens read venue names from the
matrix instead of keeping their own maps.

Display only. A name never goes into a request, a stored value, a journal
record or a key: those keep the venue id.

It names exactly the venues the matrix lists. A venue that a venue registry
gains without a name here is served with ``display_name`` null, and
tests/test_venue_matrix_names_every_venue.py fails until it is named.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

VENUE_DISPLAY_NAMES: Mapping[str, str] = MappingProxyType(
    {
        "binance": "Binance",
        "binanceus": "Binance.US",
        "bingx": "BingX",
        "bitget": "Bitget",
        "bitmart": "BitMart",
        "btcc": "BTCC",
        "bybit": "Bybit",
        "coinbase": "Coinbase",
        "coinex": "CoinEx",
        "cryptocom": "Crypto.com",
        "deepcoin": "Deepcoin",
        "gate": "Gate",
        "hollaex": "HollaEx",
        "htx": "HTX",
        "hyperliquid": "Hyperliquid",
        "kraken": "Kraken",
        "kucoin": "KuCoin",
        "lbank": "LBank",
        "mexc": "MEXC",
        "okx": "OKX",
        "ourbit": "Ourbit",
        "phemex": "Phemex",
        "pionex": "Pionex",
        "toobit": "Toobit",
        "weex": "WEEX",
        "xt": "XT",
    }
)

__all__ = ["VENUE_DISPLAY_NAMES"]
