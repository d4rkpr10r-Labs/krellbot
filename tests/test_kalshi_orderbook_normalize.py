from decimal import Decimal

import pytest

from krellbot.data.kalshi_public import KalshiPublicClient, MalformedKalshiData
from krellbot.domain.event_prices import BUY_YES
from krellbot.predictions.kalshi import KalshiPublic
from tests.fakes.fake_kalshi import FakeKalshi


def _book(yes, no):
    return {"orderbook_fp": {"yes_dollars": yes, "no_dollars": no}}


def test_executable_levels_are_in_each_legs_price_and_sorted_best_first():
    raw = _book([["0.4100", "1.25"], ["0.3900", "2.50"]], [["0.5200", "0.01"], ["0.5300", "4.25"]])
    fake = FakeKalshi(raw)
    book = KalshiPublic(fake, clock_ms=lambda: 1234).get_book("KXTEST")
    assert fake.calls == [("/markets/KXTEST/orderbook", {"depth": "100"})]
    assert book["market_id"] == "KXTEST" and book["observed_at_ms"] == 1234
    assert book["yes_bids"] == [{"price": "0.4100", "quantity": "1.25"}, {"price": "0.3900", "quantity": "2.50"}]
    assert book["yes_asks"] == [{"price": "0.4700", "quantity": "4.25"}, {"price": "0.4800", "quantity": "0.01"}]
    assert book["no_bids"] == [{"price": "0.5300", "quantity": "4.25"}, {"price": "0.5200", "quantity": "0.01"}]
    assert book["no_asks"] == [{"price": "0.5900", "quantity": "1.25"}, {"price": "0.6100", "quantity": "2.50"}]


def test_empty_depth_keeps_book_empty_and_says_nothing_about_market_status():
    fake = FakeKalshi(_book([["0.0000", "0.00"]], []))
    wire = KalshiPublic(fake).get_book("UNKNOWN-TICKER")
    assert wire["yes_bids"] == wire["yes_asks"] == wire["no_bids"] == wire["no_asks"] == []
    assert "status" not in wire


@pytest.mark.parametrize(
    "raw",
    [
        {"orderbook": {"yes": [[40, 23]], "no": [[51, 12]]}},
        _book([["0.40", "-2.00"]], []),
        _book([[0.40, "2.00"]], []),
        _book([["0.40", "0.001"]], []),
        _book([["1.0000", "1.00"]], []),
        _book([["0.20", "1.00"], ["0.2000", "1.00"]], []),
        _book({}, []),
    ],
)
def test_malformed_depth_is_refused_without_falling_back_to_deprecated_quotes(raw):
    with pytest.raises(MalformedKalshiData):
        KalshiPublicClient(FakeKalshi(raw)).get_orderbook("KXTEST")


def test_orderbook_observations_retain_receipt_time_and_server_date():
    fake = FakeKalshi(_book([], [["0.6610", "3.00"]]), date="Tue, 01 Dec 2026 00:00:00 GMT")
    obs = KalshiPublicClient(fake, clock_ms=lambda: 1_796_083_245_150).get_orderbook("KXTEST")
    assert obs.value.best(BUY_YES).price == Decimal("0.3390")
    assert obs.received_at_ms == 1_796_083_245_150
    assert obs.server_date == fake.date
    assert obs.observed_at_ms == 1_796_083_200_000
