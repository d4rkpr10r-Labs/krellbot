"""D25. A numeric reference or a conditional close never owns an entry or exit."""

from decimal import Decimal

import pytest
from fakes.fake_kraken import FakeKrakenTransport, order_info

from krellbot.venues.kraken import coid_userref
from tests.test_venue_kraken import _build_venue

pytestmark = pytest.mark.usefixtures("live_capable_release")
PAIR = "XBTUSD"
ID = "2d1ae019ac93de1234"


def _row(**changes):
    row = {"vol": "1", "vol_exec": "0.25", "status": "closed", "pair": PAIR, "cl_ord_id": ID}
    return order_info(**(row | changes))


def _send(venue, side):
    if side == "buy":
        return venue.place_entry_with_stop(ID, Decimal(1), Decimal(37500), pair=PAIR)
    return venue.place_exit(ID, Decimal(1), pair=PAIR)


def _adds(fake):
    return [c.form for c in fake.calls if c.url.endswith("/AddOrder")]


@pytest.mark.parametrize("side", ["buy", "sell"])
def test_empty_filtered_books_allow_exactly_one_send(home, side):
    fake = FakeKrakenTransport(responses=[{"result": {"txid": ["NEW"]}}])
    venue = _build_venue(fake, home)
    assert _send(venue, side).id == "NEW"
    assert [c.url.rsplit("/", 1)[1] for c in fake.calls] == ["OpenOrders", "ClosedOrders", "AddOrder"]
    assert all(c.form["cl_ord_id"] == ID and "userref" not in c.form for c in fake.calls)
    [form] = _adds(fake)
    assert form["type"] == side
    assert form["pair"] == PAIR
    assert ("close[ordertype]" in form) == (side == "buy")


@pytest.mark.parametrize("side", ["buy", "sell"])
@pytest.mark.parametrize("bucket", ["open", "closed"])
def test_matching_own_id_credits_only_executed_quantity(home, side, bucket):
    fake = FakeKrakenTransport()
    fake.set_order_books(**{bucket + "_rows": {"MINE": _row(side=side, status=bucket)}})
    venue = _build_venue(fake, home)
    existing = _send(venue, side)
    assert (existing.id, existing.filled_qty) == ("MINE", Decimal("0.25"))
    outcome = venue.order_outcome(ID, pair=PAIR)
    assert outcome.authoritative and outcome.filled_qty == Decimal("0.25")
    assert outcome.status == ("partial" if bucket == "open" else "filled")
    assert not _adds(fake)
    assert all(c.form["cl_ord_id"] == ID and "userref" not in c.form for c in fake.calls)


@pytest.mark.parametrize(
    "rows",
    [
        {"MANUAL": _row(cl_ord_id=None, userref=coid_userref(ID))},
        {"OTHER": _row(cl_ord_id="different", userref=coid_userref(ID))},
        {"UNSET": _row(cl_ord_id=None, userref=0)},
    ],
)
def test_numeric_references_are_neither_ownership_nor_a_resend_key(home, rows):
    fake = FakeKrakenTransport(responses=[{"result": {"txid": ["NEW"]}}])
    fake.set_order_books(closed_rows=rows)
    venue = _build_venue(fake, home)
    assert venue.order_outcome(ID, pair=PAIR).status == "unknown"
    assert _send(venue, "buy").id == "NEW"
    assert len(_adds(fake)) == 1


@pytest.mark.parametrize(
    "rows",
    [
        {"WRONG_STATUS": _row(status="open", vol_exec="0")},
        {"CHILD": _row(refid="PARENT")},
        {"STOP": _row(ordertype="stop-loss", side="sell")},
        {"OTHER_MARKET": _row(pair="ETHUSD")},
        {"MISSING_MARKET": _row(pair="")},
        {"NO_SIDE": _row(side="")},
        {"BAD": _row(cl_ord_id=123)},
        {"BAD": _row(vol="NaN")},
        {"A": _row(), "B": _row()},
    ],
)
def test_ambiguous_filtered_response_neither_settles_nor_resends(home, rows):
    fake = FakeKrakenTransport()
    fake.set_order_books(closed_rows=rows)
    venue = _build_venue(fake, home)
    outcome = venue.order_outcome(ID, pair=PAIR)
    assert not outcome.authoritative and outcome.status == "unknown" and outcome.filled_qty == 0
    for side in ("buy", "sell"):
        with pytest.raises(RuntimeError, match="kraken"):
            _send(venue, side)
    assert not _adds(fake)


@pytest.mark.parametrize(("requested", "listed"), [("buy", "sell"), ("sell", "buy")])
def test_conflicting_direction_refuses_send(home, requested, listed):
    fake = FakeKrakenTransport()
    fake.set_order_books(closed_rows={"OTHER": _row(side=listed)})
    with pytest.raises(RuntimeError, match="cannot tell"):
        _send(_build_venue(fake, home), requested)
    assert not _adds(fake)


def test_later_exact_match_survives_an_unreadable_row_and_a_reference_collision(home):
    fake = FakeKrakenTransport()
    fake.set_order_books(
        open_rows={"UNREADABLE": {}, "COLLISION": _row(cl_ord_id=None, userref=coid_userref(ID))},
        closed_rows={"MINE": _row()},
    )
    venue = _build_venue(fake, home)
    assert _send(venue, "buy").id == "MINE"
    assert venue.order_outcome(ID, pair=PAIR).filled_qty == Decimal("0.25")
    assert not _adds(fake)


def test_incomplete_closed_history_never_proves_absence(home):
    fake = FakeKrakenTransport(closed_orders={"result": {"closed": {}, "count": 1}})
    venue = _build_venue(fake, home)
    with pytest.raises(RuntimeError, match="cannot read"):
        _send(venue, "buy")
    assert venue.order_outcome(ID, pair=PAIR).status == "unknown"
    assert not _adds(fake)


@pytest.mark.parametrize(
    "closed",
    [
        {"OTHER": _row()},
        {"OTHER": _row(vol="bad")},
        {"SAME": _row(cl_ord_id=None)},
        {"SAME": _row(side="sell")},
        {"SAME": _row(vol_exec="0.1")},
        {"SAME": _row(vol_exec="2")},
    ],
)
def test_conflicting_copies_across_books_remain_unresolved(home, closed):
    fake = FakeKrakenTransport()
    fake.set_order_books(open_rows={"SAME": _row(status="open")}, closed_rows=closed)
    venue = _build_venue(fake, home)
    assert venue.order_outcome(ID, pair=PAIR).status == "unknown"
    with pytest.raises(RuntimeError, match="kraken"):
        _send(venue, "buy")
    assert not _adds(fake)


def test_an_order_closed_during_lookup_is_credited_once(home):
    fake = FakeKrakenTransport()
    fake.set_order_books(open_rows={"SAME": _row(status="open")}, closed_rows={"SAME": _row(vol_exec="0.5")})
    venue = _build_venue(fake, home)
    assert venue.order_outcome(ID, pair=PAIR).filled_qty == Decimal("0.5")
    assert _send(venue, "buy").filled_qty == Decimal("0.5")
    assert not _adds(fake)


@pytest.mark.parametrize("second", [None, "MINE", "DUPLICATE"])
def test_do_not_credit_an_early_id_before_checking_the_next_page(home, second):
    class Paged(FakeKrakenTransport):
        def post(self, url, form, headers):
            if url.endswith("/ClosedOrders"):
                assert form["cl_ord_id"] == ID and "userref" not in form
                rows = {"MINE": _row(), **{str(i): _row(cl_ord_id=str(i)) for i in range(49)}}
                if "ofs" in form:
                    assert form["ofs"] == "50"
                    rows = {} if second is None else {second: _row()}
                self._closed_orders = {"result": {"closed": rows, "count": 51}}
            return super().post(url, form, headers)

    fake = Paged()
    venue = _build_venue(fake, home)
    assert venue.order_outcome(ID, pair=PAIR).status == "unknown"
    with pytest.raises(RuntimeError, match="kraken"):
        _send(venue, "buy")
    assert not _adds(fake)


def test_an_incomplete_exact_open_row_cannot_hide_a_second_closed_id(home):
    fake = FakeKrakenTransport()
    fake.set_order_books(
        open_rows={"BROKEN": _row(status="open", vol="")},
        closed_rows={"OTHER": _row()},
    )
    venue = _build_venue(fake, home)
    with pytest.raises(RuntimeError, match="cannot read"):
        _send(venue, "buy")
    assert [c.url.rsplit("/", 1)[1] for c in fake.calls] == ["OpenOrders", "ClosedOrders"]
    assert venue.order_outcome(ID, pair=PAIR).status == "unknown"
    assert not _adds(fake)
