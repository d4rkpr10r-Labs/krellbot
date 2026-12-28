"""Read Kalshi's unauthenticated REST endpoints and normalize their fixed-point data.

The injected GET transport owns timeouts and HTTP errors, including 404 and 429.
Only provider-native identifiers and encoded query parameters enter request URLs.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from typing import Any, Generic, Protocol, TypeVar
from urllib.parse import quote, urlencode

from krellbot.domain.event_contract import (
    KALSHI,
    PRODUCTION,
    EventContractId,
    EventContractMarket,
    kalshi_payoff,
    lifecycle_from_kalshi,
)
from krellbot.domain.event_prices import (
    EventContractBook,
    PriceBand,
    PriceGrid,
    QuantityRule,
    parse_fixed_point,
    require_decimal,
)
from krellbot.predictions.discovery import activity, category_label
from krellbot.predictions.fees import (
    EventFees,
    FeeChange,
    FeeSchedule,
    FeeUnavailable,
    SeriesFees,
    resolve_fee_schedule,
)

BASE_URL = "https://external-api.kalshi.com/trade-api/v2"
PAGE_CAP = 8
T = TypeVar("T")
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class PublicTransport(Protocol):
    def get_json(self, url: str) -> Any: ...


class MalformedKalshiData(ValueError):
    """A response cannot safely be interpreted under the public API contract."""


@dataclass(frozen=True)
class Observed(Generic[T]):
    value: T
    received_at_ms: int
    server_date: str | None

    @property
    def observed_at_ms(self) -> int:
        if self.server_date is None:
            return self.received_at_ms
        try:
            parsed = parsedate_to_datetime(self.server_date)
            if parsed.tzinfo is None:
                raise ValueError
            return min(_millis(parsed), self.received_at_ms)
        except (TypeError, ValueError, OverflowError) as exc:
            raise MalformedKalshiData("invalid HTTP Date") from exc


@dataclass(frozen=True)
class MarketPreview:
    market: EventContractMarket
    stats: dict[str, str]


@dataclass(frozen=True)
class MarketPage:
    previews: tuple[MarketPreview, ...]
    cursor: str

    @property
    def markets(self) -> tuple[EventContractMarket, ...]:
        return tuple(item.market for item in self.previews)


@dataclass(frozen=True)
class KalshiEvent:
    ticker: str
    series_ticker: str
    title: str


@dataclass(frozen=True)
class KalshiSeries:
    ticker: str
    category: str
    fee_type: str
    fee_multiplier: Decimal
    settlement_sources: tuple[tuple[str, str], ...]


def _millis(value: datetime) -> int:
    return (value - EPOCH) // timedelta(milliseconds=1)


def _time(value: Any) -> int:
    if not isinstance(value, str):
        raise TypeError("expected a provider timestamp")
    iso = value.removesuffix("Z") + "+00:00" if value.endswith("Z") else value
    # Python 3.10 accepts exactly 3 or 6 fractional digits in fromisoformat.
    iso = re.sub(r"\.(\d+)(?=[+-]\d\d:\d\d$)", lambda m: "." + m[1][:6].ljust(6, "0"), iso)
    parsed = datetime.fromisoformat(iso)
    if parsed.utcoffset() is None:
        raise ValueError("provider timestamp has no UTC offset")
    return _millis(parsed)


def _optional_time(value: Any) -> int | None:
    return None if value is None else _time(value)


def _ticker(value: str) -> str:
    return EventContractId(KALSHI, PRODUCTION, value).market_ticker


def _text(value: Any) -> str:
    if not isinstance(value, str) or len(value) > 32000:
        raise ValueError("expected bounded text")
    return value


def _rows(value: Any) -> list:
    if not isinstance(value, list):
        raise TypeError("expected a list")
    return value


def _cursor(value: Any) -> str:
    if not isinstance(value, str) or len(value) > 4096 or any(ord(c) < 32 for c in value):
        raise ValueError("invalid Kalshi cursor")
    return value


def _dollars(field: str, value: Any) -> Decimal:
    return parse_fixed_point(field, value, max_places=6)


def _multiplier(value: Any) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (Decimal, int)):
        raise TypeError("fee_multiplier must be an exact JSON number")
    return require_decimal("fee_multiplier", Decimal(value))


def _market(raw: dict, observed_at_ms: int) -> EventContractMarket:
    notional = _dollars("notional", raw["notional_value_dollars"])
    bands = tuple(
        PriceBand(*(_dollars(field, item[field]) for field in ("start", "end", "step")))
        for item in _rows(raw["price_ranges"])
    )
    settlement = raw.get("settlement_value_dollars")
    return EventContractMarket(
        id=EventContractId(KALSHI, PRODUCTION, raw["ticker"]),
        event_ticker=raw["event_ticker"],
        series_ticker=None,
        # Market.title was deprecated. The event supplies its question in the detail view.
        title=raw["yes_sub_title"],
        yes_label=raw["yes_sub_title"],
        provider_status=raw["status"],
        lifecycle=lifecycle_from_kalshi(raw["status"]),
        open_ts_ms=_time(raw["open_time"]),
        close_ts_ms=_time(raw["close_time"]),
        expected_expiration_ts_ms=_optional_time(raw.get("expected_expiration_time")),
        latest_expiration_ts_ms=_time(raw["latest_expiration_time"]),
        settled_ts_ms=_optional_time(raw.get("settlement_ts")),
        can_close_early=raw["can_close_early"],
        payoff=kalshi_payoff(raw["market_type"], notional),
        price_grid=PriceGrid(bands, payout=notional),
        quantity_rule=QuantityRule(),
        result=raw["result"],
        settlement_value=None if settlement is None else _dollars("settlement", settlement),
        settlement_bounds=raw["settlement_bounds_type"],
        is_combination=bool(raw.get("mve_collection_ticker") or raw.get("mve_selected_legs")),
        exchange_index=raw.get("exchange_index"),
        rules_primary=raw["rules_primary"],
        rules_secondary=raw["rules_secondary"],
        observed_at_ms=observed_at_ms,
    )


def _preview(raw: dict, observed_at_ms: int) -> MarketPreview:
    market = _market(raw, observed_at_ms)
    stats = activity(
        volume=raw.get("volume_fp"),
        volume_24h=raw.get("volume_24h_fp"),
        last=raw.get("last_price_dollars"),
        bid=raw.get("yes_bid_dollars"),
        ask=raw.get("yes_ask_dollars"),
        sizes=(raw.get("yes_bid_size_fp"), raw.get("yes_ask_size_fp")),
    )
    try:
        if raw.get("created_time"):
            stats["created_time"] = (EPOCH + timedelta(milliseconds=_time(raw["created_time"]))).isoformat()
    except (ValueError, TypeError, OverflowError):
        pass  # Listing date is optional. Opening and closing times remain required above.
    return MarketPreview(market, stats)


def _book_levels(rows: Any) -> Iterator[tuple[Decimal, Decimal]]:
    for row in _rows(rows):
        price, quantity = _rows(row)
        price = _dollars("book price", price)
        qty = parse_fixed_point("book quantity", quantity, max_places=2)
        if qty != 0:
            yield price, qty


def _read_identified(raw: dict, field: str, requested: str) -> None:
    if raw[field] != requested:
        raise ValueError("provider identity differs from request")


class KalshiPublicClient:
    def __init__(self, transport: PublicTransport, *, clock_ms: Callable[[], int] | None = None):
        self.transport = transport
        self.clock_ms = clock_ms or (lambda: time.time_ns() // 1_000_000)
        self.fee_category: tuple[str, str | None] | None = None

    def _read(self, path: str, params: dict[str, str], parse: Callable[[dict, int], T]) -> Observed[T]:
        url = BASE_URL + path + ("?" + urlencode(params) if params else "")
        read_metadata = getattr(self.transport, "get_json_with_metadata", None)
        if read_metadata is None:
            body, date = self.transport.get_json(url), None
        else:
            body, date = read_metadata(url)
        receipt = self.clock_ms()
        try:
            if not isinstance(body, dict):
                raise TypeError("expected a response object")
            obs = Observed(body, receipt, date)
            return Observed(parse(body, obs.observed_at_ms), receipt, date)
        except (KeyError, ValueError, TypeError, ArithmeticError) as exc:
            raise MalformedKalshiData(f"Malformed Kalshi response from {path}") from exc

    def list_markets(self, *, status: str = "open", limit: int = 50, cursor: str = "") -> Observed[MarketPage]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise ValueError("limit must be between 1 and 1000")
        if status not in ("open", "paused", "unopened", "closed", "settled"):
            raise ValueError("invalid Kalshi status filter")
        params = {"status": status, "limit": str(limit), "mve_filter": "exclude"}
        if _cursor(cursor):
            params["cursor"] = cursor

        def page(body: dict, at: int) -> MarketPage:
            following = _cursor(body["cursor"])
            if cursor and following == cursor:
                raise ValueError("repeated market cursor")
            rows = _rows(body["markets"])
            if len(rows) > limit:
                raise ValueError("provider exceeded requested page size")
            previews = tuple(_preview(row, at) for row in rows)
            return MarketPage(tuple(p for p in previews if not p.market.is_combination), following)

        return self._read("/markets", params, page)

    def iter_market_pages(self, *, status: str = "open", limit: int = 50) -> Iterator[Observed[MarketPage]]:
        cursor = ""
        seen: set[str] = set()
        for _ in range(PAGE_CAP):
            page = self.list_markets(status=status, limit=limit, cursor=cursor)
            cursor = page.value.cursor
            if cursor and cursor in seen:
                raise MalformedKalshiData("repeated market cursor")
            yield page
            if not cursor:
                return
            seen.add(cursor)
        raise MalformedKalshiData("market pagination limit exceeded")

    def _read_market(self, ticker: str, project: Callable[[dict, int], T]) -> Observed[T]:
        def parse(body: dict, at: int) -> T:
            raw = body["market"]
            _read_identified(raw, "ticker", ticker)
            return project(raw, at)

        return self._read("/markets/" + quote(_ticker(ticker), safe=""), {}, parse)

    def get_market(self, ticker: str) -> Observed[EventContractMarket]:
        return self._read_market(ticker, _market)

    def get_preview(self, ticker: str) -> Observed[MarketPreview]:
        return self._read_market(ticker, _preview)

    def get_orderbook(self, ticker: str) -> Observed[EventContractBook]:
        def parse(body: dict, _: int) -> EventContractBook:
            book = body["orderbook_fp"]
            return EventContractBook.from_leg_bids(_book_levels(book["yes_dollars"]), _book_levels(book["no_dollars"]))

        return self._read("/markets/" + quote(_ticker(ticker), safe="") + "/orderbook", {"depth": "100"}, parse)

    def get_event(self, ticker: str) -> Observed[KalshiEvent]:
        def parse(body: dict, _: int) -> KalshiEvent:
            raw = body["event"]
            _read_identified(raw, "event_ticker", ticker)
            return KalshiEvent(ticker, _ticker(raw["series_ticker"]), _text(raw["title"]))

        return self._read("/events/" + quote(_ticker(ticker), safe=""), {}, parse)

    def get_series(self, ticker: str) -> Observed[KalshiSeries]:
        def parse(body: dict, _: int) -> KalshiSeries:
            raw = body["series"]
            _read_identified(raw, "ticker", ticker)
            sources = raw["settlement_sources"]
            return KalshiSeries(
                ticker,
                _text(raw["category"]),
                _text(raw["fee_type"]),
                _multiplier(raw["fee_multiplier"]),
                tuple((_text(s["name"]), _text(s["url"])) for s in _rows([] if sources is None else sources)),
            )

        return self._read("/series/" + quote(_ticker(ticker), safe=""), {}, parse)

    def market_fees(self, ticker: str) -> FeeSchedule | FeeUnavailable:
        # Parse the optional waiver only for pricing. Settlement must still
        # work even if the provider sends a malformed fee timestamp.
        def parse(body, at):
            raw = body["market"]
            _read_identified(raw, "ticker", ticker)
            market = _market(raw, at)
            return market.event_ticker, _optional_time(raw.get("fee_waiver_expiration_time"))

        context = self._read("/markets/" + quote(_ticker(ticker), safe=""), {}, parse)
        event_ticker, waiver_until_ms = context.value
        return self.fee_schedule(event_ticker, waiver_until_ms=waiver_until_ms)

    def fee_schedule(self, event_ticker: str, *, waiver_until_ms: int | None = None) -> FeeSchedule | FeeUnavailable:
        """Estimate fees applicable now; replay should persist the schedule with its decision."""
        self.fee_category = None
        event = self.get_event(event_ticker).value
        series = self.get_series(event.series_ticker)
        self.fee_category = (event_ticker, category_label(series.value.category))
        try:

            def series_changes(body: dict, _: int) -> tuple[FeeChange, ...]:
                changes = []
                for row in _rows(body["series_fee_change_arr"]):
                    _read_identified(row, "series_ticker", event.series_ticker)
                    changes.append(
                        FeeChange(
                            _text(row["fee_type"]), _multiplier(row["fee_multiplier"]), _time(row["scheduled_ts"])
                        )
                    )
                return tuple(changes)

            upcoming = self._read("/series/fee_changes", {"series_ticker": event.series_ticker}, series_changes).value
            current = SeriesFees(series.value.fee_type, series.value.fee_multiplier, series.observed_at_ms, upcoming)
            history = self._event_fee_history(event)
            # Event history contains overrides AND explicit clears; response order is not authoritative.
            return resolve_fee_schedule(
                current, EventFees(None, None, 0, history), at_ms=self.clock_ms(), waiver_until_ms=waiver_until_ms
            )
        except (MalformedKalshiData, ValueError, TypeError):
            return FeeUnavailable("malformed_fee_schedule")

    def _event_fee_history(self, event: KalshiEvent) -> tuple[FeeChange, ...]:
        params = {"event_ticker": event.ticker, "limit": "100"}
        changes: dict[int, FeeChange] = {}
        cursors: set[str] = set()

        def parse(body: dict, _: int) -> str:
            for row in _rows(body["event_fee_changes"]):
                _read_identified(row, "event_ticker", event.ticker)
                _read_identified(row, "series_ticker", event.series_ticker)
                # A documented clear has both fields null, not missing.
                kind, multiplier = row["fee_type_override"], row["fee_multiplier_override"]
                if (kind is None) != (multiplier is None):
                    raise ValueError("partial event fee override")
                at = _time(row["scheduled_ts"])
                change = FeeChange(kind, None if multiplier is None else _multiplier(multiplier), at)
                if at in changes and changes[at] != change:
                    raise ValueError("ambiguous simultaneous fee changes")
                changes[at] = change
            return _cursor(body["cursor"])

        for _ in range(PAGE_CAP):
            cursor = self._read("/events/fee_changes", params, parse).value
            if not cursor:
                return tuple(changes.values())
            if cursor in cursors:
                raise MalformedKalshiData("repeated fee cursor")
            cursors.add(cursor)
            params["cursor"] = cursor
        raise MalformedKalshiData("fee pagination limit exceeded")
