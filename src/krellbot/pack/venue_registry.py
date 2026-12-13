"""Opt-in paper extension. Legacy venue and credential admission are independent."""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources
from types import MappingProxyType

PUBLIC_MARKETS = MappingProxyType({"hyperliquid": "UBTC-USDC", "hollaex": "BTC-USDT"})


@lru_cache(maxsize=1)
def _original():
    raw = resources.files(__package__).joinpath("schema.json").read_text(encoding="utf-8")
    return frozenset(json.loads(raw)["$defs"]["market"]["properties"]["venue"]["enum"])


def paper_venues(version: int = 1) -> frozenset[str]:
    if type(version) is not int or version not in (1, 2):
        raise ValueError("unknown paper market registry")
    return _original() if version == 1 else _original().union(PUBLIC_MARKETS)


def extension_schema(original):
    """New rows require an explicit selector. Existing packs keep their original document."""
    markets = {
        "type": "array",
        "minItems": 1,
        "maxItems": 1,
        "items": {"enum": [{"venue": venue, "pair": pair} for venue, pair in PUBLIC_MARKETS.items()]},
    }
    return {
        **original,
        "$id": "https://krellbot.dev/schemas/pack-v1-public-markets-v2.json",
        "required": [*original["required"], "venue_registry_version"],
        "properties": {**original["properties"], "venue_registry_version": {"const": 2}, "markets": markets},
    }
