"""Public instrument rules for the BTC/USDT paper markets added in M45.2."""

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
    _unix_to_iso,
)

# Each route is fixed to the one qualified paper market. BitMart lists all symbols.
_ROUTES = {
    "bingx": ("BTC-USDT", "BTC-USDT", "https://open-api.bingx.com/openApi/spot/v1/common/symbols?symbol=BTC-USDT"),
    "coinex": ("BTCUSDT", "BTCUSDT", "https://api.coinex.com/v2/spot/market?market=BTCUSDT"),
    "bitmart": ("BTC-USDT", "BTC_USDT", "https://api-cloud.bitmart.com/spot/v1/symbols/details"),
    "weex": ("BTCUSDT", "BTCUSDT", "https://api-spot.weex.com/api/v3/exchangeInfo?symbol=BTCUSDT"),
}

# CoinEx and WEEX publish a base quantity minimum only. The paper simulator
# requires a positive quote minimum. Keep its local dust floor explicit.
_PAPER_QUOTE_FLOOR = "1"


def _amount(value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise TypeError("expected positive decimal")
    number = Decimal(str(value))
    if not number.is_finite() or number <= 0 or not -18 <= number.adjusted() <= 18:
        raise ValueError("invalid positive decimal")
    return number


def _step(precision: object) -> Decimal:
    if type(precision) is not int or not 0 <= precision <= 18:
        raise ValueError("invalid decimal precision")
    return Decimal(1).scaleb(-precision)


def _rows(venue, body):
    if venue == "weex":
        return body["symbols"]
    if type(body["code"]) is not int or body["code"] != (1000 if venue == "bitmart" else 0):
        raise ValueError("metadata request refused")
    return body["data"] if venue == "coinex" else body["data"]["symbols"]


def _fields(venue, row):
    """Return minimum base size, quote floor, base increment and price tick."""
    if venue == "bingx":
        if type(row["status"]) is not int or row["status"] != 1:
            raise ValueError("inactive spot symbol")
        if row["apiStateBuy"] is not True or row["apiStateSell"] is not True:
            raise ValueError("disabled spot market")
        # minQty is deprecated on spot. The minimum positive order still needs
        # one full quantity step and must clear the quoted minNotional.
        minimum = max(_amount(row["stepSize"]), _amount(row["minQty"])) if "minQty" in row else row["stepSize"]
        return minimum, row["minNotional"], row["stepSize"], row["tickSize"]
    if venue == "coinex":
        if (row["base_ccy"], row["quote_ccy"], row["status"]) != ("BTC", "USDT", "online"):
            raise ValueError("inactive or mismatched spot symbol")
        if row["is_api_trading_available"] is not True or _amount(row["taker_fee_rate"]) != Decimal("0.002"):
            raise ValueError("disabled market or unmodeled taker fee")
        return (
            row["min_amount"],
            _PAPER_QUOTE_FLOOR,
            _step(row["base_ccy_precision"]),
            _step(row["quote_ccy_precision"]),
        )
    if venue == "bitmart":
        if (row["base_currency"], row["quote_currency"], row["trade_status"]) != ("BTC", "USDT", "trading"):
            raise ValueError("inactive or mismatched spot symbol")
        # One PaperVenue costmin serves buys and sells. Apply the stricter minimum.
        quote_min = max(_amount(row["min_buy_amount"]), _amount(row["min_sell_amount"]))
        return row["base_min_size"], quote_min, row["quote_increment"], _step(row["price_max_precision"])
    if (row["baseAsset"], row["quoteAsset"], row["status"]) != ("BTC", "USDT", "TRADING"):
        raise ValueError("inactive or mismatched spot symbol")
    if row["enableTrade"] is not True or _amount(row["takerFeeRate"]) != Decimal("0.001"):
        raise ValueError("disabled market or unmodeled taker fee")
    return row["minTradeAmount"], _PAPER_QUOTE_FLOOR, row["stepSize"], row["tickSize"]


def fetch_btc_rules(venue, pair, transport, now, ttl_seconds) -> InstrumentRulesV1:
    expected, symbol, url = _ROUTES[venue]
    if pair != expected:
        raise InstrumentMetadataError(METADATA_UNAVAILABLE, venue, pair, "unsupported paper market")
    body = transport.get(url, {})
    try:
        rows = _rows(venue, body)
        if not isinstance(rows, list):
            raise TypeError("expected symbol list")
        key = "market" if venue == "coinex" else "symbol"
        matches = [item for item in rows if isinstance(item, dict) and item.get(key) == symbol]
        if len(matches) != 1:
            raise InstrumentMetadataError(METADATA_SYMBOL_MISMATCH, venue, pair, "expected exactly one matching market")
        row = matches[0]
        min_base, min_quote, lot, tick = (str(_amount(v)) for v in _fields(venue, row))
        delist_field = {"bingx": "offTime", "coinex": "delisted_at", "bitmart": "planned_down_time"}.get(venue)
        delist_ms = row.get(delist_field) if delist_field else None
        expires = now + ttl_seconds
        if delist_ms is not None:
            if type(delist_ms) is not int or delist_ms < 0:
                raise ValueError("invalid delisting timestamp")
            if delist_ms:
                expires = min(expires, delist_ms / 1000)
                if expires <= now:
                    raise ValueError("market delisted")
        digest = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
        return InstrumentRulesV1(
            schema_version=SCHEMA_VERSION,
            venue=venue,
            canonical_pair=pair,
            venue_symbol=symbol,
            base_asset="BTC",
            quote_asset="USDT",
            min_quantity=min_base,
            min_notional=min_quote,
            quantity_increment=lot,
            price_increment=tick,
            usable_until=_unix_to_iso(expires),
            source={
                "endpoint": url.split("?")[0],
                "retrieved_at": _unix_to_iso(now),
                "source_version": digest[:16],
                "payload_sha256": digest,
            },
        )
    except (TypeError, ValueError, KeyError, ArithmeticError, OverflowError) as exc:
        raise InstrumentMetadataError(
            METADATA_INVALID, venue, pair, "invalid public BTC/USDT instrument rules"
        ) from exc
