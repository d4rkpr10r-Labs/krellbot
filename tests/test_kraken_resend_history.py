"""Kraken resend decisions across filtered open and closed books. Fake transport only."""

from decimal import Decimal

import pytest

from tests.test_live_snapshot_never_reads_a_partial_reply_as_empty import (
    K_PAIR,
    K_SENDS,
    H,
    _coid,
    _kraken_order,
    _KrakenAccount,
    coid_userref,
)

pytestmark = pytest.mark.usefixtures("live_capable_release")


class History(_KrakenAccount):
    def __init__(self, coid):
        super().__init__()
        self.ref = coid_userref(coid)
        self.match = _kraken_order("limit", "0", "10", cl_ord_id=coid, userref=self.ref)
        self.opened = {}
        self.pages = {}
        self.offsets = []
        self.replies["AddOrder"] = {"error": [], "result": {"txid": ["NEW"]}}

    def post(self, url, form, headers):
        if url.endswith("/OpenOrders"):
            self.replies["OpenOrders"] = {"error": [], "result": {"open": self.opened}}
        if url.endswith("/ClosedOrders"):
            assert form["userref"] == str(self.ref)
            offset = int(form.get("ofs", 0))
            self.offsets.append(offset)
            self.replies["ClosedOrders"] = {"error": [], "result": self.pages[offset]}
        return super().post(url, form, headers)

    def page(self, start):
        return {str(i): dict(self.match, cl_ord_id=f"other-{i}", status="closed") for i in range(start, start + 50)}


@pytest.fixture(params=["entry", "exit"])
def order(home, request):
    action = request.param
    coid = _coid("kraken", K_PAIR, action, 5 * H)
    book = History(coid)

    def send():
        return K_SENDS[action](book.adapter(home), coid)

    return book, send


@pytest.mark.parametrize("offset", [0, 50, 200])
def test_exact_closed_id_wins_over_open_and_earlier_closed_userrefs(order, offset):
    book, send = order
    book.opened = {"OTHER": dict(book.match, cl_ord_id="different")}
    for start in range(0, offset, 50):
        book.pages[start] = {"closed": book.page(start), "count": offset + 1}
    book.pages[offset] = {"closed": {"MATCH": dict(book.match, status="closed", vol_exec="1")}, "count": offset + 1}
    result = send()
    assert (result.id, result.filled_qty) == ("MATCH", 1)
    assert book.offsets == list(range(0, offset + 1, 50))
    assert "AddOrder" not in book.requests()


def test_unreadable_earlier_row_still_allows_later_exact_match(order):
    book, send = order
    first = book.page(0)
    first["0"] = None
    book.pages = {0: {"closed": first}, 50: {"closed": {"FOUND": dict(book.match, status="closed")}}}
    assert send().id == "FOUND"
    assert book.offsets == [0, 50]
    assert "AddOrder" not in book.requests()


@pytest.mark.parametrize("count", [True, "1", -1, 1, None])
def test_invalid_or_contradictory_count_never_proves_absence(order, count):
    book, send = order
    book.pages[0] = {"closed": {}, "count": count}
    with pytest.raises(RuntimeError, match="kraken listed an open order it cannot read"):
        send()
    assert book.requests() == ["OpenOrders", "ClosedOrders"]


@pytest.mark.parametrize("failure", ["missing", "overlap", "truncated", "limit"])
def test_incomplete_history_refuses_even_with_a_userref_candidate(order, failure):
    book, send = order
    book.pages = {i: {"closed": book.page(i), "count": 251} for i in range(0, 250, 50)}
    if failure == "missing":
        book.pages[50] = {}
    elif failure == "overlap":
        book.pages[0].pop("count")
        book.pages[50] = {"closed": {"1": book.page(0)["1"]}}
    elif failure == "truncated":
        book.pages[50] = {"closed": {}}
    with pytest.raises(RuntimeError, match="kraken listed an open order it cannot read"):
        send()
    assert book.offsets == ([0, 50, 100, 150, 200] if failure == "limit" else [0, 50])
    assert "AddOrder" not in book.requests()


def test_complete_empty_books_allow_one_send(order):
    book, send = order
    book.pages[0] = {"closed": {}, "count": 0}
    assert send().id == "NEW"
    assert book.requests() == ["OpenOrders", "ClosedOrders", "AddOrder"]


def test_complete_legacy_userref_still_suppresses_resend(order):
    book, send = order
    book.opened = {"LEGACY": dict(book.match, cl_ord_id="")}
    book.pages[0] = {"closed": {}}
    assert send().id == "LEGACY"
    assert book.requests() == ["OpenOrders", "ClosedOrders"]


@pytest.mark.parametrize("last", [0, 50])
def test_closed_exact_match_without_an_open_candidate(order, last):
    book, send = order
    if last:
        book.pages[0] = {"closed": book.page(0)}
    book.pages[last] = {"closed": {"EXACT": dict(book.match, status="closed", vol_exec="1")}}
    result = send()
    assert (result.id, result.filled_qty) == ("EXACT", 1)
    assert book.offsets == list(range(0, last + 1, 50))
    assert "AddOrder" not in book.requests()


@pytest.mark.parametrize("damage", ["missing", "wrong_total", "unreadable", "overlap"])
def test_partial_pages_without_any_candidate_do_not_authorize_a_new_order(order, damage):
    book, send = order
    first = book.page(0)
    for row in first.values():
        del row["userref"]
    book.pages[0] = {"closed": first}
    book.pages[50] = {
        "missing": {},
        "wrong_total": {"closed": {}, "count": 52},
        "unreadable": {"closed": {"OTHER": None}},
        "overlap": {"closed": {"0": first["0"]}},
    }[damage]
    with pytest.raises(RuntimeError, match="kraken listed an open order it cannot read"):
        send()
    assert book.requests() == ["OpenOrders", "ClosedOrders", "ClosedOrders"]


def test_fake_cancel_updates_a_complete_closed_book():
    from fakes.fake_kraken import FakeKrakenTransport

    account = FakeKrakenTransport()
    account.set_order_books(open_rows={"STOP": {"status": "open"}}, closed_rows={"ENTRY": {"status": "closed"}})
    account.post("/CancelOrder", {"txid": "STOP"}, {})
    result = account.post("/ClosedOrders", {}, {})["result"]
    assert result["count"] == len(result["closed"]) == 2
    assert result["closed"]["STOP"]["status"] == "canceled"


@pytest.mark.parametrize("bucket", ["open", "closed"])
@pytest.mark.parametrize("partial", [False, True])
def test_conflicting_client_id_never_supplies_a_fill_or_allows_resend(order, bucket, partial):
    book, send = order
    rows = {"OTHER": dict(book.match, cl_ord_id="other-client", status=bucket, vol_exec="1")}
    if partial:
        rows["UNREADABLE"] = None
    if bucket == "open":
        book.opened = rows
    closed = rows if bucket == "closed" else {}
    book.pages[0] = {"closed": closed, "count": len(closed)}
    with pytest.raises(RuntimeError, match="kraken listed an open order it cannot read"):
        send()
    assert book.requests() == ["OpenOrders", "ClosedOrders"]


def test_identifierless_legacy_closed_order_keeps_its_own_fill(order):
    book, send = order
    legacy = dict(book.match, status="closed", vol_exec="1")
    del legacy["cl_ord_id"]
    book.pages[0] = {"closed": {"LEGACY": legacy}, "count": 1}
    result = send()
    assert (result.id, result.filled_qty) == ("LEGACY", 1)
    assert book.requests() == ["OpenOrders", "ClosedOrders"]


@pytest.mark.parametrize("bucket", ["open", "closed"])
@pytest.mark.parametrize("executed", ["1", None])
def test_linked_child_never_supplies_the_parent_fill(order, bucket, executed):
    book, send = order
    child = dict(book.match, status=bucket, refid="PARENT", vol_exec=executed)
    del child["cl_ord_id"]
    rows = {"CHILD": child}
    if bucket == "open":
        book.opened = rows
    book.pages[0] = {"closed": rows if bucket == "closed" else {}}
    with pytest.raises(RuntimeError, match="kraken listed an open order it cannot read"):
        send()
    assert book.requests() == ["OpenOrders", "ClosedOrders"]


def test_exact_parent_after_linked_child_supplies_only_parent_execution(order):
    book, send = order
    child = dict(book.match, status="open", refid="PARENT", vol_exec="0.5")
    del child["cl_ord_id"]
    book.opened = {"CHILD": child}
    book.pages[0] = {"closed": {"PARENT": dict(book.match, status="closed", vol_exec="1")}}
    result = send()
    assert (result.id, result.filled_qty) == ("PARENT", 1)
    assert book.requests() == ["OpenOrders", "ClosedOrders"]


@pytest.mark.parametrize("parent_book", ["open", "closed"])
def test_zero_execution_child_does_not_mask_its_legacy_parent(order, parent_book):
    book, send = order
    child = dict(book.match, status="open", refid="PARENT", vol_exec="0")
    parent = dict(book.match, status=parent_book, vol_exec="0.5")
    del child["cl_ord_id"], parent["cl_ord_id"]
    book.opened = {"CHILD": child}
    if parent_book == "open":
        book.opened["PARENT"] = parent
    book.pages[0] = {"closed": {"PARENT": parent} if parent_book == "closed" else {}}
    result = send()
    assert (result.id, result.filled_qty) == ("PARENT", Decimal("0.5"))
    assert book.requests() == ["OpenOrders", "ClosedOrders"]


@pytest.mark.parametrize("exact", [True, False])
def test_child_reference_does_not_select_an_unrelated_legacy_fill_or_hide_an_exact_id(order, exact):
    book, send = order
    child = dict(book.match, status="open", refid="PARENT", vol_exec="0")
    other = dict(book.match, status="closed", vol_exec="1")
    del child["cl_ord_id"], other["cl_ord_id"]
    book.opened = {"CHILD": child}
    closed = {"UNRELATED": other}
    if exact:
        closed["EXACT"] = dict(book.match, status="closed", vol_exec="0.25")
    book.pages[0] = {"closed": closed}
    result = send()
    expected = ("EXACT", Decimal("0.25")) if exact else ("CHILD", Decimal(0))
    assert (result.id, result.filled_qty) == expected
    assert book.requests() == ["OpenOrders", "ClosedOrders"]
