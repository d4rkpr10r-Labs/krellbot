"""List estimates and recorded categories with fake, read-only public providers."""

from decimal import Decimal, localcontext

import pytest

from krellbot.domain.event_contract import EventContractMarket
from krellbot.predictions.kalshi import KalshiPublic
from krellbot.predictions.polymarket import PolymarketPublic
from tests.fakes.fake_kalshi import FakeKalshi, binary_market
from tests.test_kalshi_public_markets import EVENT, MARKET, SERIES, SERIES_CHANGES
from tests.test_polymarket_public_binary_markets import NOW, Transport


def test_kalshi_list_and_detail_keep_exact_indications_without_an_order_book_read():
    raw = binary_market(
        volume_fp="9007199254740993.00",
        volume_24h_fp="0.00",
        yes_bid_dollars="0.4000",
        yes_ask_dollars="0.4140",
        last_price_dollars="0.4100",
        yes_bid_size_fp="12.55",
        yes_ask_size_fp="3.13",
        created_time="2026-11-01T15:00:00Z",
        liquidity_dollars="0",
        category="Retired",
        title="Retired",
    )
    fake = FakeKalshi({"markets": [raw], "cursor": ""}, {"market": raw}, EVENT, SERIES)
    client = KalshiPublic(fake, clock_ms=lambda: NOW)
    with localcontext() as context:
        context.prec = 2
        (item,) = client.list_markets()["markets"]
        assert "category" not in item and item["title"] == raw["yes_sub_title"]
        assert len(fake.calls) == 1
        detail = client.get_market(MARKET)
    for row in (item, detail):
        assert row["volume"] == "9007199254740993.00"
        assert row["volume_24h"] == "0.00"
        assert row["liquidity"] == "15.68"
        assert (row["yes_bid"], row["yes_ask"], row["spread"]) == ("0.4000", "0.4140", "0.0140")
        assert row["last_price"] == "0.4100" and row["created_time"].startswith("2026-11-01T15:00:00")
        assert row["open_time"].startswith("2026-11-30")
    assert len(fake.calls) == 4


@pytest.mark.parametrize("amount", ["0", "-1", "2e4", True, None, "invalid"])
def test_kalshi_summary_does_not_claim_a_quote_at_unavailable_size(amount):
    raw = binary_market(yes_bid_dollars="0.40", yes_ask_dollars="0.50", yes_bid_size_fp="1", yes_ask_size_fp=amount)
    client = KalshiPublic(FakeKalshi({"markets": [raw], "cursor": ""}))
    (item,) = client.list_markets()["markets"]
    assert item["yes_bid"] == "0.40"
    assert "yes_ask" not in item and "spread" not in item


def test_category_is_bound_to_the_series_retained_from_the_fee_lookup():
    raw = {"market": binary_market(category="Retired")}
    fake = FakeKalshi(raw, raw, EVENT, SERIES, SERIES_CHANGES, {"event_fee_changes": [], "cursor": ""})
    client = KalshiPublic(fake, clock_ms=lambda: NOW)
    market = client.get_paper_market(MARKET)
    client.get_paper_fees(MARKET)
    assert client.get_paper_category(market) == SERIES["series"]["category"]
    assert len(fake.calls) == 6


def test_gamma_summary_is_for_the_labelled_outcome_and_exposes_category_and_dates():
    fake = Transport()
    fake.row.update(
        outcomes=["Yes", "No"],
        bestAsk=Decimal("0.5678"),
        bestBid=Decimal("0.51"),
        lastTradePrice=Decimal("0.54"),
        liquidity="3600.34",
        volumeNum=987,
        volume24hr=0,
        events=[{"id": "44", "category": "Weather"}],
        createdAt="2026-01-02T08:00:00+02:00",
    )
    client = PolymarketPublic(fake, now_ms=lambda: NOW)
    (item,) = client.list_markets()["markets"]
    assert len(fake.urls) == 1
    for row in (item, client.get_market("123")):
        assert row["category"] == "Weather" and row["event_ticker"] == "44"
        assert row["created_time"] == "2026-01-02T06:00:00Z"
        assert row["volume"] == "987" and row["volume_24h"] == "0" and row["liquidity"] == "3600.34"
        assert row["last_price"] == "0.54"
        assert (row["yes_bid"], row["yes_ask"], row["spread"]) == ("0.51", "0.5678", "0.0578")
    market = client.get_paper_market("123")
    assert EventContractMarket.from_dict(market.to_dict()).category == "Weather"
    fake.row["outcomes"] = ["No", "Yes"]
    assert not {"yes_bid", "yes_ask", "last_price", "spread"}.intersection(client.get_market("123"))


def test_invalid_optional_statistics_or_crossed_quotes_do_not_become_prices_or_block_the_page():
    fake = Transport()
    fake.row.update(
        outcomes=["Yes", "No"],
        bestAsk="0.23",
        bestBid="0.24",
        liquidity="NaN",
        volume=-1,
        category="Games\u202e",
        createdAt="missing",
        volume24hr=True,
        negRisk=True,
    )
    client = PolymarketPublic(fake, now_ms=lambda: NOW)
    detail = client.get_market("123")
    for key in ("yes_bid", "yes_ask", "spread", "volume", "liquidity", "volume_24h", "category", "created_time"):
        assert key not in detail
    assert detail["eligible"] is False
