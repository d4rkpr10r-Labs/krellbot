"""Phemex's integer wire format for the BTC/USDT spot market."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal

from krellbot.data.instruments import (
    METADATA_INVALID,
    METADATA_SYMBOL_MISMATCH,
    METADATA_UNAVAILABLE,
    SCHEMA_VERSION,
    InstrumentMetadataError,
    InstrumentRulesV1,
    Transport,
    _unix_to_iso,
)

PRODUCTS_URL = "https://api.phemex.com/public/products"
# Phemex specifies Ep using product priceScale and Ev using currency valueScale.
# These are the published wire scales for sBTCUSDT. Display and tick precision
# are separate. Reject a changed product definition before admitting paper fills.
PRICE_SCALE = 8
BTC_VALUE_SCALE = 8


def _uint(value: object) -> int:
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError("Phemex expected an unsigned integer within the signed 64-bit wire range")
    return value


def _scaled(value: int, scale: int) -> Decimal:
    return Decimal(value).scaleb(-scale)


def decode_kline(row: list, resolution: int) -> tuple:
    if len(row) != 9:
        raise ValueError("Phemex kline requires nine integer fields")
    ts, interval, _last_close, op, high, low, close, volume, _turnover = map(_uint, row)
    if interval != resolution or ts >= 253402300800 or ts % resolution:
        raise ValueError("Phemex kline interval or opening time does not match the request")
    prices = [_scaled(field, PRICE_SCALE) for field in (op, high, low, close)]
    return ts, *prices, _scaled(volume, BTC_VALUE_SCALE)


def fetch_rules(pair: str, transport: Transport, now: float, ttl_seconds: int) -> InstrumentRulesV1:
    if pair != "BTCUSDT":
        raise InstrumentMetadataError(METADATA_UNAVAILABLE, "phemex", pair, "unsupported Phemex spot pair")
    payload = transport.get(PRODUCTS_URL, {})
    if not isinstance(payload, dict) or type(payload.get("code")) is not int or payload["code"] != 0:
        raise InstrumentMetadataError(METADATA_UNAVAILABLE, "phemex", pair, "Phemex public products unavailable")
    try:
        products = payload["data"]["products"]
        currencies = payload["data"]["currencies"]
        if not isinstance(products, list) or not isinstance(currencies, list):
            raise TypeError("products and currencies must be lists")
        matches = [item for item in products if item["symbol"] == "sBTCUSDT"]
        if len(matches) != 1:
            raise InstrumentMetadataError(METADATA_SYMBOL_MISMATCH, "phemex", pair, "expected exactly one sBTCUSDT")
        product = matches[0]
        if (
            product["type"] != "Spot"
            or product["status"] != "Listed"
            or product["baseCurrency"] != "BTC"
            or product["quoteCurrency"] != "USDT"
            or _uint(product["priceScale"]) != PRICE_SCALE
        ):
            raise ValueError("mismatched, inactive or rescaled spot product")
        scales = {}
        for item in currencies:
            code = item["currency"]
            if code in ("BTC", "USDT"):
                if code in scales or item["status"] != "Listed":
                    raise ValueError("ambiguous or inactive settlement currency")
                scales[code] = _uint(item["valueScale"])
        if scales["BTC"] != BTC_VALUE_SCALE or scales["USDT"] > 18:
            raise ValueError("unsupported currency scale")
        # baseTickSizeEv is the smallest expressible base order. Price has its
        # own precision; quoteTickSizeEv governs quote order size, not price.
        quantity_step = _scaled(_uint(product["baseTickSizeEv"]), scales["BTC"])
        min_notional = _scaled(_uint(product["minOrderValueEv"]), scales["USDT"])
        price_digits = _uint(product["pricePrecision"])
        if min(quantity_step, min_notional) <= 0 or price_digits > PRICE_SCALE:
            raise ValueError("invalid minimum or price precision")
    except (KeyError, TypeError, ValueError) as exc:
        raise InstrumentMetadataError(METADATA_INVALID, "phemex", pair, "invalid Phemex spot product rules") from exc

    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
    return InstrumentRulesV1(
        schema_version=SCHEMA_VERSION,
        venue="phemex",
        canonical_pair=pair,
        venue_symbol=product["symbol"],
        base_asset=product["baseCurrency"],
        quote_asset=product["quoteCurrency"],
        min_quantity=format(quantity_step, "f"),
        min_notional=format(min_notional, "f"),
        quantity_increment=format(quantity_step, "f"),
        price_increment=format(_scaled(1, price_digits), "f"),
        source={
            "endpoint": PRODUCTS_URL,
            "retrieved_at": _unix_to_iso(now),
            "source_version": digest[:16],
            "payload_sha256": digest,
        },
        usable_until=_unix_to_iso(now + ttl_seconds),
    )
