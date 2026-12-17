"""Closed v3 joint packs. Validate event, mapping, publication clock and public text together."""

from __future__ import annotations

import re
from decimal import Decimal

from .event_contract import check_event
from .spot_plan import _PRIVATE

_MAPPING = {"reference", "timezone", "cutoff_ms", "strike_usd", "comparison", "venue", "pair", "timeframe"}
_FEEDS = {"kraken": {"BTCUSD", "XBTUSD"}, "coinbase": {"BTC-USD"}}
_PRICE = re.compile(r"(?:0|[1-9][0-9]{0,14})(?:\.[0-9]{1,12})?")


def _price(value):
    if not isinstance(value, str) or not _PRICE.fullmatch(value) or Decimal(value) <= 0:
        raise ValueError("Specify a positive BTC/USD price.")
    return Decimal(value)


def _ms(n):
    if type(n) is not int or not 0 <= n < 253402300800000:
        raise ValueError("Expected UTC milliseconds.")
    return n


def _settings(terms):
    reference = terms["reference"]
    if (
        not isinstance(reference, str)
        or not 1 <= len(reference) <= 160
        or not reference.isprintable()
        or reference.strip().casefold() in ("", "unknown", "none", "unverified", "?", "n/a")
        or terms["timezone"] != "UTC"
        or not _ms(terms["cutoff_ms"])
        or terms["comparison"] not in ("above", "below")
        or terms["timeframe"] not in ("1h", "4h", "1d")
        or terms["pair"] not in _FEEDS.get(terms["venue"], set())
    ):
        raise ValueError("Choose an explicit BTC/USD reference, UTC cutoff and supported spot proxy.")
    _price(terms["strike_usd"])


_FIELDS = {
    "schema_version",
    "asset_class",
    "id",
    "model",
    "decision_ms",
    "as_of_ms",
    "spot_input",
    "event_contract",
    "rules_sha256",
}


def check_joint(pack):
    def bad(path):
        return [{"field": path, "message": "invalid or nonportable joint paper strategy field"}]

    if (
        not isinstance(pack, dict)
        or set(pack) != _FIELDS
        or type(pack["schema_version"]) is not int
        or pack["schema_version"] != 3
        or pack["asset_class"] != "joint"
        or pack["model"] != "btc_threshold_blend_v1"
        or not isinstance(pack["rules_sha256"], str)
        or not re.fullmatch("[0-9a-f]{64}", pack["rules_sha256"])
    ):
        return bad("<root>")
    terms, event = pack["spot_input"], pack["event_contract"]
    try:
        if not isinstance(terms, dict) or set(terms) != _MAPPING:
            return bad("spot_input")
        _settings(terms)
    except (TypeError, ValueError):
        return bad("spot_input")
    errors = check_event(event)
    if errors:
        return [{**e, "field": "event_contract." + e["field"]} for e in errors]
    if event["id"] != pack["id"]:
        return bad("id")
    prior = event["forecast"]
    for text in (prior["source"], prior["input_version"], terms["reference"]):
        if _PRIVATE.search(text) or "/" in text.upper().replace("BTC/USD", "") or "\\" in text:
            return bad("metadata")
    try:
        if (
            not prior["as_of_ms"]
            <= _ms(pack["as_of_ms"])
            <= _ms(pack["decision_ms"])
            < min(terms["cutoff_ms"], prior["expires_at_ms"])
        ):
            return bad("decision_ms")
    except ValueError:
        return bad("decision_ms")
    return []
