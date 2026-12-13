"""Optional FIFO competition cannot recycle size across orders sharing a snapshot."""

from decimal import Decimal as D

import pytest

from krellbot.execution.spot_depth import walk_queue
from tests.test_depth_constrained_fills import BOOK

pytest_plugins = ["tests.test_depth_constrained_fills"]


def test_consumed_asks_do_not_reappear_or_double_charge_fees():
    result = walk_queue(BOOK, side="buy", quantity=D("1.5"), limit=None, fee_bps=10, ahead=D(0), repeats=3)
    assert [D(row["filled"]) for row in result["queue"]["orders"]] == [D("1.5"), D("0.5"), D(0)]
    assert [row["status"] for row in result["queue"]["orders"]] == ["filled", "partial", "unfilled"]
    assert D(result["requested"]) == D("4.5") and D(result["remaining"]) == D("2.5")
    assert D(result["cash_delta"]) == D("-200.7005") and D(result["fee"]) == D("0.2005")
    assert result["remaining_depth"]["asks"] == []
    assert result["remaining_depth"]["bids"] == BOOK["bids"]


def test_competing_market_order_consumes_first_without_charging_the_user():
    result = walk_queue(BOOK, side="sell", quantity=D(2), limit=D(98), fee_bps=100, ahead=D("1.5"), repeats=2)
    assert D(result["queue"]["ahead_filled"]) == D("1.5")
    assert [D(row["filled"]) for row in result["queue"]["orders"]] == [D(2), D("0.5")]
    assert D(result["cash_delta"]) == D(98) * D("2.5") * D("0.99")
    assert D(result["quantity_delta"]) == D("-2.5")
    full = walk_queue(BOOK, side="buy", quantity=D(1), limit=D(100), fee_bps=15, ahead=D(2), repeats=2)
    assert full["status"] == "unfilled" and D(full["fee"]) == 0


def test_consent_and_model_identity_are_explicit_and_bound_to_the_result(inspect):
    _, baseline = inspect(quantity="1")
    assert "queue" not in baseline and D(baseline["filled"]) == 1
    queue = {"model": "fifo_takers_v1", "ahead": "1", "repeats": 2}
    status, row = inspect(quantity="1", queue=queue)
    assert status == 200 and row["queue"]["model"] == queue["model"]
    assert D(row["requested"]) == 2 and D(row["filled"]) == 1 and D(row["remaining"]) == 1
    assert inspect(quantity="1", queue=queue)[1] == row
    assert inspect(quantity="1")[1] == baseline
    for digest in ("receipt_sha256", "ordered_fill_sha256", "ledger_delta_sha256"):
        assert baseline[digest] != row[digest]
    for bad in [
        None,
        True,
        {},
        dict(queue, ahead="-1"),
        dict(queue, ahead="1e9"),
        dict(queue, repeats=17),
        dict(queue, repeats=True),
        dict(queue, model="unversioned"),
        dict(queue, extra=1),
    ]:
        assert inspect(queue=bad)[0] == 400


@pytest.mark.parametrize("n", [0, True, 17])
def test_unsafe_counts_rejected(n):
    with pytest.raises(ValueError):
        walk_queue(BOOK, side="buy", quantity=D(2), limit=None, fee_bps=10, ahead=D(0), repeats=n)
