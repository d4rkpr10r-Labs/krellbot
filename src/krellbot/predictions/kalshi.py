"""Kalshi's production public-data adapter for the local workstation and paper engine."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone

from krellbot.data.kalshi_public import KalshiPublicClient, MalformedKalshiData, Observed, PublicTransport
from krellbot.domain.event_contract import EventContractMarket, settlement_evidence_error, trading_eligibility
from krellbot.domain.event_prices import BUY_NO, BUY_YES, SELL_NO, SELL_YES, decimal_text
from krellbot.predictions.discovery import category_label
from krellbot.predictions.fees import FeeSchedule, FeeUnavailable


def _iso(ms: int | None) -> str | None:
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _summary(market: EventContractMarket) -> dict:
    return {
        "provider": "kalshi",
        "market_id": market.id.market_ticker,
        "title": market.title or market.id.market_ticker,
        "event_ticker": market.event_ticker,
        "yes_label": market.yes_label,
        "status": market.lifecycle,
        "open_time": _iso(market.open_ts_ms),
        "close_time": _iso(market.close_ts_ms),
        "observed_at_ms": market.observed_at_ms,
    }


def _times(read: Observed) -> dict:
    return {
        "observed_at_ms": read.observed_at_ms,
        "received_at_ms": read.received_at_ms,
        "server_date": read.server_date,
    }


class KalshiPublic:
    def __init__(self, transport: PublicTransport, *, clock_ms: Callable[[], int] | None = None):
        self.client = KalshiPublicClient(transport, clock_ms=clock_ms)

    def list_markets(self, *, limit: int = 50, cursor: str | None = None) -> dict:
        read = self.client.list_markets(limit=limit, cursor="" if cursor is None else cursor)
        return {
            "markets": [{**_summary(p.market), **p.stats} for p in read.value.previews],
            "next_cursor": read.value.cursor or None,
            **_times(read),
        }

    def get_market(self, market_id: str) -> dict:
        read = self.client.get_preview(market_id)
        market = read.value.market
        event = self.client.get_event(market.event_ticker).value
        series = self.client.get_series(event.series_ticker).value
        reasons = list(trading_eligibility(market, now_ms=self.client.clock_ms()).reasons)
        # A paper run refuses this too, so the page that offers one says why.
        if problem := settlement_evidence_error(market):
            reasons.append(problem)
        return {
            **_summary(market),
            **read.value.stats,
            **_times(read),
            "title": event.title or market.title or market_id,
            "event_title": event.title,
            "series_ticker": series.ticker,
            "category": series.category,
            "rules": "\n\n".join(filter(None, (market.rules_primary, market.rules_secondary))),
            "expected_expiration_time": _iso(market.expected_expiration_ts_ms),
            "settlement_sources": [{"name": name, "url": url} for name, url in series.settlement_sources],
            "eligible": not reasons,
            "eligibility_reasons": reasons,
        }

    def get_paper_market(self, market_id: str) -> EventContractMarket:
        return self.client.get_market(market_id).value

    def get_paper_category(self, market: EventContractMarket) -> str | None:
        # The series, not the deprecated market category, is authoritative.
        cached = self.client.fee_category
        if cached is not None and cached[0] == market.event_ticker:
            return cached[1]
        event = self.client.get_event(market.event_ticker).value
        return category_label(self.client.get_series(event.series_ticker).value.category)

    def get_paper_fees(self, market_id: str) -> FeeSchedule | FeeUnavailable:
        try:
            return self.client.market_fees(market_id)
        except MalformedKalshiData:
            return FeeUnavailable("malformed_fee_schedule")

    def get_book(self, market_id: str) -> dict:
        read = self.client.get_orderbook(market_id)
        result = {"provider": "kalshi", "market_id": market_id, **_times(read)}
        for side, intent in (("yes_bids", SELL_YES), ("yes_asks", BUY_YES), ("no_bids", SELL_NO), ("no_asks", BUY_NO)):
            result[side] = [
                {"price": decimal_text(level.price), "quantity": decimal_text(level.qty)}
                for level in read.value.executable(intent)
            ]
        return result
