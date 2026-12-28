"""Public Polymarket Gamma markets and CLOB books, read via an injected JSON transport.

Gamma's numeric market ID is the instrument ticker. Its condition ID and two
asset IDs bind each market to its CLOB evidence. All levels use their native
outcome's price. Provider text and resolution-source URLs are display data.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Protocol
from urllib.parse import urlencode

from krellbot.domain.event_contract import (
    BINARY_UNIT,
    MAX_TEXT_CHARS,
    POLYMARKET,
    PRODUCTION,
    SETTLEMENT_BOUNDS_DEFAULT,
    UNSUPPORTED_PAYOFF,
    EventContractId,
    EventContractMarket,
    Payoff,
    lifecycle_from_polymarket,
)
from krellbot.domain.event_prices import (
    MAX_PLACES,
    Level,
    PriceBand,
    PriceGrid,
    QuantityRule,
    decimal_text,
    parse_fixed_point,
)
from krellbot.predictions.discovery import activity, category_label
from krellbot.predictions.fees import FeeUnavailable
from krellbot.predictions.polymarket_fees import PaperFeeRate

GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"
_MARKET_ID = re.compile(r"[1-9][0-9]{0,19}")
_CONDITION_ID = re.compile(r"0x[0-9a-fA-F]{64}")
_ASSET_ID = re.compile(r"[1-9][0-9]{0,77}")
_CURSOR = re.compile(r"[a-zA-Z0-9_.=\-]{1,2048}")


class Transport(Protocol):
    def get_json(self, url: str) -> object: ...


class PolymarketDataError(ValueError):
    """The public response cannot be bound to a supported market observation."""


class UnsupportedMarket(PolymarketDataError):
    """A valid Gamma market outside the supported two-token Yes/No subset."""


def _identifier(value: object, pattern: re.Pattern, field: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise PolymarketDataError(f"Polymarket: invalid {field}")
    return value


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or len(value) > MAX_TEXT_CHARS:
        raise PolymarketDataError(f"Polymarket: invalid {field}")
    return value


def _date(value: object) -> datetime:
    text = _text(value, "date")
    dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise PolymarketDataError("Polymarket: missing timezone")
    return dt.astimezone(timezone.utc)


def _date_ms(value: object) -> int:
    delta = _date(value) - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (delta.days * 86400 + delta.seconds) * 1000 + delta.microseconds // 1000


def _array(value: object) -> list:
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, list):
        raise PolymarketDataError("Polymarket: expected an array")
    return value


def _identity(row: dict) -> dict:
    version = "v1" if row.get("version") is None else row["version"]
    if version not in ("v1", "v2"):
        raise UnsupportedMarket("Polymarket: unsupported protocol version")
    outcomes = _array(row.get("outcomes"))
    if len(outcomes) != 2 or not all(isinstance(label, str) for label in outcomes):
        raise UnsupportedMarket("Polymarket: market is not binary Yes/No")
    labels = [label.casefold() for label in outcomes]
    if sorted(labels) != ["no", "yes"]:
        raise UnsupportedMarket("Polymarket: unsupported outcome labels")
    field = "positionIds" if version == "v2" else "clobTokenIds"
    if not row.get(field) or not row.get("conditionId"):
        raise UnsupportedMarket("Polymarket: market has no outcome identifiers")
    ids = _array(row[field])
    if len(ids) != 2:
        raise PolymarketDataError("Polymarket: expected two outcome identifiers")
    for asset in ids:
        _identifier(asset, _ASSET_ID, "outcome identifier")
        if int(asset) >= 2**256:
            raise PolymarketDataError("Polymarket: outcome identifier exceeds uint256")
    if ids[0] == ids[1]:
        raise PolymarketDataError("Polymarket: duplicate outcome identifier")
    return {
        "provider": POLYMARKET,
        "market_id": _identifier(row.get("id"), _MARKET_ID, "market ID"),
        "condition_id": _identifier(row["conditionId"], _CONDITION_ID, "condition ID").lower(),
        "version": version,
        "yes_asset_id": ids[labels.index("yes")],
        "no_asset_id": ids[labels.index("no")],
    }


def valid_recorded_identity(instrument: dict, market_id: str) -> bool:
    """Require the same canonical identifiers and uint256 bounds as a public read."""
    if not isinstance(instrument, dict):
        return False
    try:
        key = "positionIds" if instrument["version"] == "v2" else "clobTokenIds"
        expected = _identity(
            {
                "id": market_id,
                "conditionId": instrument["condition_id"],
                "version": instrument["version"],
                "outcomes": ["Yes", "No"],
                key: [instrument["yes_asset_id"], instrument["no_asset_id"]],
            }
        )
    except (KeyError, ValueError):
        return False
    return instrument == expected


def _signal(row: dict) -> str:
    resolution_key = "resolutionStatus" if row.get("version") == "v2" else "umaResolutionStatus"
    resolution = row.get(resolution_key)
    if resolution in ("proposed", "disputed"):
        return resolution
    if row.get("closed") is True:
        return "closed"
    if resolution not in (None, "", "active", "unresolved"):
        return "unknown"
    if row.get("closed") is not False or row.get("active") is not True:
        return "unknown"
    if row.get("archived", False) is not False or row.get("enableOrderBook") is not True:
        return "not_accepting_orders"
    if row.get("acceptingOrders") is True:
        return "accepting_orders"
    return "not_accepting_orders" if row.get("acceptingOrders") is False else "unknown"


def _event(row: dict) -> dict:
    events = row.get("events")
    if isinstance(events, list) and len(events) == 1 and isinstance(events[0], dict):
        return events[0]
    return {}


def _statistics(row: dict) -> dict:
    # Gamma quotes refer to the first outcome. Never present a NO quote as
    # YES or infer the other token's prices from these market-level numbers.
    yes_first = _array(row["outcomes"])[0].casefold() == "yes"
    stats = activity(
        volume=row.get("volume") if row.get("volume") is not None else row.get("volumeNum"),
        volume_24h=row.get("volume24hr"),
        liquidity=row.get("liquidity") if row.get("liquidity") is not None else row.get("liquidityNum"),
        last=row.get("lastTradePrice") if yes_first else None,
        bid=row.get("bestBid") if yes_first else None,
        ask=row.get("bestAsk") if yes_first else None,
    )
    event = _event(row)
    label = category_label(row.get("category")) or category_label(event.get("category"))
    if label:
        stats["category"] = label
    event_id = event.get("id")
    if isinstance(event_id, str) and _MARKET_ID.fullmatch(event_id):
        stats["event_ticker"] = event_id
    for key, name in (("startDate", "open_time"), ("createdAt", "created_time")):
        try:
            if row.get(key):
                stats[name] = _date(row[key]).isoformat().replace("+00:00", "Z")
        except (ValueError, OverflowError):
            continue  # Optional for discovery. Paper still validates the trading window.
    return stats


def _summary(row: dict) -> dict:
    title = _text(row.get("question"), "question")
    if not title.strip():
        raise PolymarketDataError("Polymarket: missing question")
    end = row.get("endDate")
    return {
        **_identity(row),
        **_statistics(row),
        "title": title,
        "status": lifecycle_from_polymarket(_signal(row)),
        "close_time": None if end is None else _date(end).isoformat().replace("+00:00", "Z"),
    }


def _amount(value: object, field: str) -> Decimal:
    # The JSON transport parses non-integer numeric tokens as Decimal, preserving their wire precision.
    if not isinstance(value, (int, Decimal, str)) or isinstance(value, bool):
        raise PolymarketDataError(f"Polymarket: expected exact {field}")
    return parse_fixed_point(field, str(value), max_places=MAX_PLACES)


def _levels(rows: object, *, bids: bool) -> list[dict]:
    if not isinstance(rows, list) or len(rows) > 10_000:
        raise PolymarketDataError("Polymarket: invalid book levels")
    side: dict[Decimal, Level] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise PolymarketDataError("Polymarket: invalid book level")
        price = _amount(row.get("price"), "price")
        size = _amount(row.get("size"), "size")
        if not 0 < price < 1 or size < 0 or price in side:
            raise PolymarketDataError("Polymarket: invalid or duplicate book level")
        if size:
            side[price] = Level(price, size)
    return [{"price": decimal_text(p), "quantity": decimal_text(side[p].qty)} for p in sorted(side, reverse=bids)]


class PolymarketPublic:
    def __init__(self, transport: Transport, *, now_ms: Callable[[], int] | None = None) -> None:
        self.transport = transport
        self.now_ms = now_ms or (lambda: time.time_ns() // 1_000_000)

    def list_markets(self, *, limit: int = 25, cursor: str | None = None) -> dict:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Polymarket: limit must be between 1 and 100")
        params = [("closed", "false"), ("limit", str(limit)), ("version", "v1"), ("version", "v2")]
        if cursor is not None:
            params.append(("after_cursor", _identifier(cursor, _CURSOR, "page cursor")))
        page = self.transport.get_json(f"{GAMMA}/markets/keyset?{urlencode(params)}")
        if not isinstance(page, dict) or not isinstance(page.get("markets"), list) or len(page["markets"]) > limit:
            raise PolymarketDataError("Polymarket: invalid market page")
        markets = []
        seen = set()
        for row in page["markets"]:
            if not isinstance(row, dict):
                raise PolymarketDataError("Polymarket: invalid market")
            try:
                market = _summary(row)
            except UnsupportedMarket:
                continue
            if market["market_id"] in seen:
                raise PolymarketDataError("Polymarket: duplicate market ID")
            seen.add(market["market_id"])
            markets.append(market)
        next_cursor = page.get("next_cursor")
        if next_cursor is not None:
            _identifier(next_cursor, _CURSOR, "next cursor")
            if cursor == next_cursor:
                raise PolymarketDataError("Polymarket: repeated cursor")
        return {"markets": markets, "next_cursor": next_cursor}

    def _row(self, market_id: str) -> dict[str, Any]:
        _identifier(market_id, _MARKET_ID, "market ID")
        row = self.transport.get_json(f"{GAMMA}/markets/{market_id}")
        if not isinstance(row, dict) or row.get("id") != market_id:
            raise PolymarketDataError("Polymarket: market response does not match request")
        return row

    def get_market(self, market_id: str) -> dict:
        row = self._row(market_id)
        return {
            **_summary(row),
            "rules": _text(row.get("description") or "", "rules"),
            "resolution_source": _text(row.get("resolutionSource") or "", "resolution source"),
            "fees_enabled": row.get("feesEnabled") if type(row.get("feesEnabled")) is bool else None,
            **(
                {"eligible": False, "eligibility_reasons": ["negative_risk_market"]}
                if row.get("negRisk") is True
                else {}
            ),
        }

    def get_book(self, market_id: str) -> dict:
        return self.get_recording_book(market_id)[0]

    def get_recording_book(self, market_id: str) -> tuple[dict, dict]:
        """Retain the exact identity used to check each native CLOB response."""
        market = _identity(self._row(market_id))
        result = {"provider": POLYMARKET, "market_id": market_id}
        stamps = []
        for leg in ("yes", "no"):
            asset = market[f"{leg}_asset_id"]
            book = self.transport.get_json(f"{CLOB}/book?token_id={asset}")
            if not isinstance(book, dict) or book.get("asset_id") != asset or not isinstance(book.get("market"), str):
                raise PolymarketDataError("Polymarket: order book does not match outcome")
            if book["market"].lower() != market["condition_id"]:
                raise PolymarketDataError("Polymarket: order book does not match condition")
            stamp = book.get("timestamp")
            if not re.fullmatch(r"[1-9][0-9]{0,15}", str(stamp)):
                raise PolymarketDataError("Polymarket: invalid order book timestamp")
            if int(stamp) > self.now_ms():
                raise PolymarketDataError("Polymarket: future order book timestamp")
            stamps.append(int(stamp))
            result[f"{leg}_bids"] = _levels(book.get("bids"), bids=True)
            result[f"{leg}_asks"] = _levels(book.get("asks"), bids=False)
        result["observed_at_ms"] = min(stamps)
        return result, market

    def _winner(self, market: dict) -> str:
        """An explicit, single winning token from a closed, identity-matched CLOB market."""
        clob = self.transport.get_json(f"{CLOB}/markets/{market['condition_id']}")
        if not isinstance(clob, dict) or str(clob.get("condition_id")).lower() != market["condition_id"]:
            raise PolymarketDataError("Polymarket: result condition mismatch")
        if clob.get("closed") is not True:
            return ""
        tokens = clob.get("tokens")
        if not isinstance(tokens, list) or len(tokens) != 2:
            raise PolymarketDataError("Polymarket: unsupported result tokens")
        by_leg = {}
        for token in tokens:
            if not isinstance(token, dict) or not isinstance(token.get("outcome"), str):
                raise PolymarketDataError("Polymarket: malformed result token")
            leg = token["outcome"].casefold()
            if leg not in ("yes", "no") or leg in by_leg or token.get("token_id") != market[f"{leg}_asset_id"]:
                raise PolymarketDataError("Polymarket: result token mismatch")
            if type(token.get("winner")) is not bool:
                return ""
            by_leg[leg] = token["winner"]
        winners = [leg for leg, won in by_leg.items() if won]
        return winners[0] if len(winners) == 1 else ""

    def get_paper_market(self, market_id: str) -> EventContractMarket:
        return self.get_recording_market(market_id)[0]

    def get_recording_market(self, market_id: str) -> tuple[EventContractMarket, dict]:
        """Pair the contract with its Gamma token mapping from the very same read."""
        row = self._row(market_id)
        market = _summary(row)
        events = row.get("events")
        if not isinstance(events, list) or len(events) != 1 or not isinstance(events[0], dict):
            raise PolymarketDataError("Polymarket: paper market needs one identified event")
        event = _identifier(events[0].get("id"), _MARKET_ID, "event ID")
        signal = _signal(row)
        result = ""
        resolution_key = "resolutionStatus" if market["version"] == "v2" else "umaResolutionStatus"
        if signal == "closed" and row.get(resolution_key) == "resolved":
            result = self._winner(market)
            if result:
                signal = "resolved_winner"
        tick = _amount(row.get("orderPriceMinTickSize"), "price tick")
        if tick not in {Decimal("0.1"), Decimal("0.01"), Decimal("0.001"), Decimal("0.0001")}:
            raise PolymarketDataError("Polymarket: unsupported price tick")
        if type(row.get("negRisk")) is not bool:
            raise PolymarketDataError("Polymarket: missing negative-risk flag")
        payoff = (
            Payoff(UNSUPPORTED_PAYOFF, Decimal(1), currency="pUSD", unsupported_reason="negative_risk_market")
            if row["negRisk"]
            else Payoff(BINARY_UNIT, Decimal(1), currency="pUSD")
        )
        return EventContractMarket(
            id=EventContractId(POLYMARKET, PRODUCTION, market_id),
            event_ticker=event,
            category=market.get("category"),
            series_ticker=None,
            title=market["title"],
            yes_label="Yes",
            provider_status=signal,
            lifecycle=lifecycle_from_polymarket(signal),
            open_ts_ms=_date_ms(row.get("startDate")),
            close_ts_ms=_date_ms(row.get("endDate")),
            expected_expiration_ts_ms=None,
            latest_expiration_ts_ms=None,
            settled_ts_ms=None,
            can_close_early=True,
            payoff=payoff,
            price_grid=PriceGrid((PriceBand(Decimal(0), Decimal(1), tick),)),
            quantity_rule=QuantityRule(step=Decimal("0.01"), minimum=_amount(row.get("orderMinSize"), "minimum size")),
            result=result,
            settlement_value=None,
            settlement_bounds=SETTLEMENT_BOUNDS_DEFAULT,
            is_combination=False,
            exchange_index=None,
            rules_primary=_text(row.get("description") or "", "rules"),
            rules_secondary=_text(row.get("resolutionSource") or "", "resolution source"),
            observed_at_ms=self.now_ms(),
        ), _identity(row)

    def get_paper_fees(self, market_id: str) -> PaperFeeRate | FeeUnavailable:
        row = self._row(market_id)
        _identity(row)
        if row.get("feesEnabled") is False:
            return PaperFeeRate(rate=Decimal(0))
        schedule = row.get("feeSchedule")
        if row.get("feesEnabled") is not True or not isinstance(schedule, dict):
            return FeeUnavailable("missing_polymarket_fee_schedule")
        if (
            type(schedule.get("exponent")) is bool
            or schedule.get("exponent") != 1
            or schedule.get("takerOnly") is not True
        ):
            return FeeUnavailable("unsupported_polymarket_fee_schedule")
        try:
            rate = _amount(schedule.get("rate"), "fee rate")
        except ValueError:
            return FeeUnavailable("invalid_polymarket_fee_rate")
        if not 0 <= rate <= 1:
            return FeeUnavailable("invalid_polymarket_fee_rate")
        return PaperFeeRate(rate=rate)
