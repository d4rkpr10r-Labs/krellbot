"""Optional FIFO competition cannot recycle size across orders sharing a snapshot."""

import random
import sqlite3
from collections import Counter
from decimal import ROUND_FLOOR, Context, Subnormal, localcontext
from decimal import Decimal as D
from fractions import Fraction

import pytest

from krellbot.application.observation_store import ObservationStore
from krellbot.execution.spot_depth import walk, walk_queue
from tests.test_depth_constrained_fills import BOOK, _record
from tests.test_paper_vs_replay_attribution import _tree

pytest_plugins = ["tests.test_depth_constrained_fills"]

QUEUE = {"model": "fifo_takers_v1", "ahead": "1", "repeats": 2}


def test_consumed_asks_do_not_reappear_or_double_charge_fees():
    result = walk_queue(BOOK, side="buy", quantity=D("1.5"), limit=None, fee_bps=10, ahead=D(0), repeats=3)
    assert [D(row["filled"]) for row in result["queue"]["orders"]] == [D("1.5"), D("0.5"), D(0)]
    assert [row["status"] for row in result["queue"]["orders"]] == ["filled", "partial", "unfilled"]
    # The total speaks for every order together, not for the first one, which filled.
    assert result["status"] == "partial"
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


@pytest.mark.parametrize(
    "caller",
    [Context(prec=5, rounding=ROUND_FLOOR, traps=[]), Context(Emax=1, traps=[]), Context(Emin=0, traps=[Subnormal])],
)
def test_a_callers_decimal_context_never_changes_the_queue(caller):
    args = {"side": "buy", "quantity": D("1.5"), "limit": None, "fee_bps": 10, "ahead": D("0.25"), "repeats": 3}
    plain = walk_queue(BOOK, **args)
    with localcontext(caller):
        assert walk_queue(BOOK, **args) == plain
    assert D(plain["notional"]) == D("175.5") and D(plain["fee"]) == D("0.1755")


def test_size_left_after_earlier_orders_empty_the_levels_still_names_what_stopped_it():
    def reasons(quantity, limit, ahead, repeats, side="buy"):
        row = walk_queue(
            BOOK, side=side, quantity=D(quantity), limit=limit and D(limit), fee_bps=10, ahead=D(ahead), repeats=repeats
        )
        return [order["unfilled_because"] for order in row["queue"]["orders"]], row["unfilled_because"]

    # The last recorded level sits at or beyond the limit, so any deeper level is past it, even once
    # an earlier order or the competing order has taken every recorded level.
    assert reasons(2, "101", 0, 2) == ([None, "limit_price"], "limit_price")
    assert reasons(1, "100", 2, 1) == (["limit_price"], "limit_price")
    assert reasons(1, "98.5", 4, 1, "sell") == (["limit_price"], "limit_price")
    # With no limit, or one past the last recorded level, the recorded levels ran out.
    assert reasons(2, None, 0, 2) == ([None, "end_of_recorded_depth"], "end_of_recorded_depth")
    assert reasons(1, "102", 2, 1) == (["end_of_recorded_depth"], "end_of_recorded_depth")
    assert reasons("0.5", None, 0, 4) == ([None] * 4, None)


def _levels(rng, best, step):
    return [[str(best + step * i), format(D(rng.randint(1, 24)) / 8, "f")] for i in range(rng.randint(1, 5))]


def test_each_displayed_unit_is_taken_at_most_once_and_never_beats_one_combined_order():
    rng = random.Random(707)
    for _ in range(400):
        book = {"asks": _levels(rng, 100, 1), "bids": _levels(rng, 99, -1)}
        side = rng.choice(["buy", "sell"])
        take = "asks" if side == "buy" else "bids"
        prices = [D(price) for price, _ in book[take]]
        limit = rng.choice([None, rng.choice(prices), rng.choice(prices) + D("0.5"), rng.choice(prices) - D("0.5")])
        quantity, repeats = D(rng.randint(1, 24)) / 8, rng.randint(1, 16)
        ahead = rng.choice([D(0), D(rng.randint(1, 40)) / 8])
        fee_bps = rng.randint(0, 10_000)
        args = {"side": side, "quantity": quantity, "limit": limit, "fee_bps": fee_bps}
        row = walk_queue(book, **args, ahead=ahead, repeats=repeats)
        assert walk_queue(book, **args, ahead=ahead, repeats=repeats) == row
        queue = row["queue"]
        shown = {D(price): D(size) for price, size in book[take]}
        taken = Counter()
        for leg in queue["ahead_legs"] + row["legs"]:
            taken[D(leg["price"])] += D(leg["quantity"])
        left = {D(price): D(size) for price, size in row["remaining_depth"][take]}
        for price, size in shown.items():
            assert taken[price] + left.get(price, 0) == size
        assert set(taken) <= set(shown) and all(D(leg["fee"]) == 0 for leg in queue["ahead_legs"])
        short = False
        for position, order in enumerate(queue["orders"], 1):
            legs = [leg for leg in row["legs"] if leg["order"] == position]
            assert sum(D(leg["quantity"]) for leg in legs) == D(order["filled"])
            assert D(order["filled"]) + D(order["remaining"]) == quantity
            assert not (short and legs)
            short = short or D(order["remaining"]) > 0
        for leg in row["legs"]:
            price = D(leg["price"])
            assert limit is None or (price <= limit if side == "buy" else price >= limit)
            assert Fraction(leg["fee"]) == Fraction(leg["price"]) * Fraction(leg["quantity"]) * fee_bps / 10000
        assert D(row["requested"]) == quantity * repeats
        assert D(row["filled"]) == sum(D(order["filled"]) for order in queue["orders"])
        # Queued orders together take exactly what one order for their combined size would take after
        # the competing order, level for level.
        rest = walk(book, side=side, quantity=ahead, limit=None, fee_bps=0)["remaining_depth"] if ahead else book
        combined = walk(rest, **dict(args, quantity=quantity * repeats))
        for key in ("filled", "notional", "fee", "cash_delta", "quantity_delta"):
            assert D(row[key]) == D(combined[key])
        assert row["status"] == combined["status"]
        assert left == {D(price): D(size) for price, size in combined["remaining_depth"][take]}
        if not ahead:
            assert row["unfilled_because"] == combined["unfilled_because"]


@pytest.mark.parametrize(
    "bad",
    [[["100", "1"], ["99", "2"]], [["100", "1"], ["100", "2"]], [["100", "-1"]], [["100", 1.1]], [["99", "2"]]],
)
@pytest.mark.parametrize("ahead", [D(0), D(1)])
def test_queued_orders_decline_unsorted_duplicate_negative_lossy_and_crossed_depth(bad, ahead):
    with pytest.raises(ValueError):
        walk_queue(dict(BOOK, asks=bad), side="buy", quantity=D(1), limit=None, fee_bps=10, ahead=ahead, repeats=2)


def test_consent_and_model_identity_are_explicit_and_bound_to_the_result(home, inspect):
    before = _tree(home)
    _, baseline = inspect(quantity="1")
    assert "queue" not in baseline and D(baseline["filled"]) == 1
    status, row = inspect(quantity="1", queue=QUEUE)
    assert status == 200 and row["queue"]["model"] == QUEUE["model"]
    assert row["fill_model"] == baseline["fill_model"] and row["fill_model"]["size"] == "observed_depth_only"
    assert D(row["requested"]) == 2 and D(row["filled"]) == 1 and D(row["remaining"]) == 1
    assert row["unfilled_because"] == "end_of_recorded_depth"
    assert inspect(quantity="1", queue=QUEUE)[1] == row
    assert inspect(quantity="1")[1] == baseline
    for digest in ("receipt_sha256", "ordered_fill_sha256", "ledger_delta_sha256"):
        assert baseline[digest] != row[digest]
    for bad in [
        None,
        True,
        {},
        dict(QUEUE, ahead="-1"),
        dict(QUEUE, ahead="1e9"),
        dict(QUEUE, ahead=1),
        dict(QUEUE, repeats=17),
        dict(QUEUE, repeats=True),
        dict(QUEUE, model="unversioned"),
        dict(QUEUE, extra=1),
    ]:
        assert inspect(queue=bad)[0] == 400
    assert inspect(token="", queue=QUEUE)[0] == 403
    assert _tree(home) == before


def test_answers_echo_each_typed_amount_as_sent_so_the_page_can_match_it(inspect):
    # The page compares these echoes with what it sent as text, so "01" must come back as "01", not "1".
    status, single = inspect(quantity="01")
    assert status == 200 and single["requested"] == "01" and D(single["filled"]) == 1
    status, shared = inspect(quantity="01", queue=dict(QUEUE, ahead="01"))
    assert status == 200 and D(shared["requested"]) == 2 and D(shared["queue"]["ahead_filled"]) == 1
    assert shared["queue"]["ahead"] == "01" and shared["queue"]["order_quantity"] == "01"


def test_queued_orders_refuse_every_snapshot_one_order_refuses(home, inspect):
    (last,) = ObservationStore(home).history("spot-coinbase", "ETH-USD", limit=1)
    sample, at = last["sample"], last["observed_ms"]
    rows = [
        (at + 1, dict(sample, asks=[["98.5", "1"]], observed_ms=at + 1), None),
        (at + 2, dict(sample, asks=[["101", "1"], ["100", "1"]], observed_ms=at + 2), None),
        (at + 3, None, "source_regression"),
    ]
    _record(home, "spot-coinbase", "ETH-USD", rows)
    before = _tree(home)
    for sequence in (2, 3, 5, 6, 7, 99):
        for queue in (None, QUEUE):
            status, body = inspect(sequence=sequence, **({"queue": queue} if queue else {}))
            assert status == 409 and "filled" not in body
    # Two snapshots of the same recorded book: each scenario reads only the one it names.
    first, later = (inspect(sequence=n, quantity="1.5", queue=dict(QUEUE, ahead="0", repeats=3))[1] for n in (1, 4))
    assert [D(order["filled"]) for order in first["queue"]["orders"]] == [D("1.5"), D("0.5"), 0]
    assert later["queue"] == first["queue"] and later["gap"] == "missed_interval"
    assert _tree(home) == before


def test_estimates_close_every_archive_handle_they_open_whether_they_answer_or_refuse(inspect, monkeypatch):
    opened = []
    connect = ObservationStore._connect

    def tracked(self):
        opened.append(connect(self))
        return opened[-1]

    monkeypatch.setattr(ObservationStore, "_connect", tracked)
    for sequence, queue, expected in [
        (1, None, 200),
        (1, QUEUE, 200),
        (2, QUEUE, 409),
        (3, QUEUE, 409),
        (99, None, 409),
    ]:
        assert inspect(sequence=sequence, **({"queue": queue} if queue else {}))[0] == expected
    assert len(opened) >= 5
    # Each estimate runs on a worker thread. Only a closed handle refuses this read from another thread.
    for conn in opened:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            _ = conn.total_changes


@pytest.mark.parametrize("n", [0, True, 17])
def test_unsafe_counts_rejected(n):
    with pytest.raises(ValueError):
        walk_queue(BOOK, side="buy", quantity=D(2), limit=None, fee_bps=10, ahead=D(0), repeats=n)
