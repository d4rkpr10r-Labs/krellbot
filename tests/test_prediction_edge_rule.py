"""Decisions use a native executable book, an unexpired estimate and available cash."""

from dataclasses import replace
from decimal import Decimal

import pytest

from krellbot.pack.event_contract import pack_from_run
from krellbot.predictions.edge import MAX_AGE_MS, decide
from krellbot.predictions.fees import FeeSchedule, FeeUnavailable
from tests.test_event_paper_ledger import FEES, NOW, book, market


@pytest.fixture
def pack():
    return pack_from_run(
        {
            "run_id": "my-forecast",
            "provider": "kalshi",
            "market_id": "BINARY-A",
            "as_of_ms": NOW - 100,
            "expires_at_ms": NOW + 100,
            "source": "Independent fixture",
            "probability_yes": "0.8",
            "capital": "1",
            "quantity": "20",
            "minimum_edge": "0.05",
        }
    )


def choice(pack, **values):
    params = {
        "pack": pack,
        "market": market(),
        "book": book(bids=[("0.35", "20")], asks=[("0.4", "20")]),
        "fees": FEES,
        "available": Decimal(20),
        "now_ms": NOW,
        "book_observed_ms": NOW - 1,
    }
    return decide(**{**params, **values})


@pytest.mark.parametrize(
    ("field", "reason"),
    [
        ("non_finite", "invalid_prediction_pack"),
        ("future", "forecast_expired"),
        ("expired", "forecast_expired"),
        ("range", "invalid_prediction_pack"),
        ("stale", "stale_book"),
        ("empty", "empty_book"),
        ("crossed", "crossed_book"),
        ("inactive", "not_open"),
        ("mismatch", "market_identity_mismatch"),
        ("missing_fee", "fee_schedule_unavailable"),
    ],
)
def test_refusal_is_explicit(pack, field, reason):
    changes = {}
    if field in {"non_finite", "range"}:
        pack["forecast"]["probability_yes"] = "NaN" if field == "non_finite" else "1.01"
    elif field == "future":
        pack["forecast"]["as_of_ms"] = NOW + 10
    elif field == "expired":
        pack["forecast"]["expires_at_ms"] = NOW
    elif field == "stale":
        changes["book_observed_ms"] = NOW - MAX_AGE_MS - 1
    elif field == "empty":
        changes["book"] = book(bids=[], asks=[])
    elif field == "crossed":
        changes["book"] = book(bids=[("0.6", "10")], asks=[("0.5", "10")])
    elif field == "inactive":
        changes["market"] = replace(market(), lifecycle="closed", provider_status="closed")
    elif field == "mismatch":
        changes["market"] = market(ticker="OTHER")
    else:
        changes["fees"] = FeeUnavailable("unknown")
    result = choice(pack, **changes)
    assert result == {"status": "refused", "reason": reason}


def test_limit_and_quantity_respect_depth_cash_and_pack_caps(pack):
    result = choice(pack)
    assert result["status"] == "trade" and result["intent"] == "buy_yes"
    assert 0 < Decimal(result["quantity"]) <= Decimal("2.5")
    assert Decimal(result["estimated_cost"]) <= 1
    limited = choice(pack, book=book(asks=[("0.40", "0.5")]))
    assert Decimal(limited["quantity"]) == Decimal("0.5")
    assert choice(pack, available=Decimal("0.001"))["status"] == "no_trade"
    pack["forecast"]["probability_yes"] = "0.01"
    assert choice(pack)["intent"] == "buy_no"


def test_fee_can_remove_apparent_edge(pack):
    pack["forecast"]["probability_yes"] = "0.41"
    pack["minimum_edge"] = "0.001"
    assert choice(pack)["status"] == "trade"
    assert choice(pack, fees=FeeSchedule("quadratic", Decimal(1)))["status"] == "no_trade"
