"""Kraken resend decisions across filtered open and closed books. Fake transport only.

Before ``place_entry_with_stop`` or ``place_exit`` sends a coid, and when
``order_outcome`` settles one, the adapter reads Get Open Orders and then Get
Closed Orders, page by page, by the coid's ``userref``, and one selection
decides what those books prove. The order whose ``cl_ord_id`` is the coid
always wins. Otherwise the orders without a client ID decide: one such order
(with the conditional closes it created) is the coid's, and the order an open
conditional close that executed nothing names is the coid's beside any other.
Where two or more remain and none is proven the coid's, the send refuses and
the settlement is unknown, so the intent stays unresolved and holds entries.
A reply without its list proves nothing either: only the coid's own client ID
outweighs it. So a tick that reads such a reply and the next tick, which reads
the books in full, leave the arm owning what two ticks reading them in full do.
Nor is a fill proven beside a row the adapter cannot read, which may be the
coid's own order: the order selected still stops a resend, but credits nothing.
"""

import copy
from decimal import Decimal

import pytest
from fakes.fake_kraken import FakeKrakenTransport, order_info
from fakes.fake_kraken import RecordedCall as KrakenCall

from krellbot import run
from krellbot.execution.obligations import read_obligations
from tests.test_live_snapshot_never_reads_a_partial_reply_as_empty import (
    HOLD,
    K_BASE,
    K_ENTRY,
    K_PAIR,
    K_SENDS,
    NOW,
    H,
    _arm_live,
    _bars,
    _coid,
    _kraken_order,
    _KrakenAccount,
    _owned,
    coid_userref,
)

pytestmark = pytest.mark.usefixtures("live_capable_release")

UNREAD = "kraken listed an open order it cannot read"
UNTOLD = "kraken cannot tell which listed order is the coid's"


class History(_KrakenAccount):
    def __init__(self, coid):
        super().__init__()
        self.coid = coid
        self.ref = coid_userref(coid)
        self.match = _kraken_order("limit", "0", "10", cl_ord_id=coid, userref=self.ref)
        self.opened = {}
        self.pages = {}
        self.offsets = []
        # "open" or "closed": that list's first reply (for closed, at offset damaged_offset) comes without its object
        self.damage = None
        self.damaged_offset = 0
        self.replies["AddOrder"] = {"error": [], "result": {"txid": ["NEW"]}}

    def post(self, url, form, headers):
        if url.endswith("/OpenOrders"):
            self.replies["OpenOrders"] = {"error": [], "result": {"open": self.opened}}
            if self.damage == "open":
                self.damage, self.replies["OpenOrders"] = None, {"error": [], "result": {}}
        if url.endswith("/ClosedOrders"):
            assert form["userref"] == str(self.ref)
            offset = int(form.get("ofs", 0))
            self.offsets.append(offset)
            self.replies["ClosedOrders"] = {"error": [], "result": self.pages[offset]}
            if self.damage == "closed" and offset == self.damaged_offset:
                count = {"count": self.pages[offset]["count"]} if "count" in self.pages[offset] else {}
                self.damage, self.replies["ClosedOrders"] = None, {"error": [], "result": count}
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
    with pytest.raises(RuntimeError, match=UNTOLD):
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
    if exact:
        result = send()
        assert (result.id, result.filled_qty) == ("EXACT", Decimal("0.25"))
    else:
        # The child names a parent Kraken does not list, beside another order without a client ID.
        with pytest.raises(RuntimeError, match=UNTOLD):
            send()
    assert book.requests() == ["OpenOrders", "ClosedOrders"]


# ---- one selection for the send and its settlement ----------------------------------------

FULL = "FULL"  # fills a closed page to 50 rows with orders of other client IDs on the userref
EXECUTED = {"EXACT": "0.25", "PARENT": "0.5", "CHILD": "0", "UNRELATED": "1", "SECOND": "0.75", "LEGACY": "1"}

# Listings in which one order is proven the coid's, and that order.
PROVEN = {
    "exact_id_beside_a_child_and_orders_without_a_client_id": (["CHILD", "UNRELATED"], [["SECOND", "EXACT"]], "EXACT"),
    "one_order_without_a_client_id_closed": ([], [["LEGACY"]], "LEGACY"),
    "one_order_without_a_client_id_open": (["LEGACY"], [[]], "LEGACY"),
    "parent_named_by_the_child_listed_before_an_unrelated_order": (["CHILD", "UNRELATED"], [["PARENT"]], "PARENT"),
    "parent_named_by_the_child_listed_after_an_unrelated_order": (["UNRELATED", "CHILD"], [["PARENT"]], "PARENT"),
    "parent_after_an_unrelated_order_on_its_closed_page": (["CHILD"], [["UNRELATED", "PARENT"]], "PARENT"),
    "parent_before_an_unrelated_order_on_its_closed_page": (["CHILD"], [["PARENT", "UNRELATED"]], "PARENT"),
    "parent_a_closed_page_after_an_unrelated_order": (["CHILD"], [["UNRELATED", FULL], ["PARENT"]], "PARENT"),
    "parent_a_closed_page_before_an_unrelated_order": (["CHILD"], [["PARENT", FULL], ["UNRELATED"]], "PARENT"),
    "parent_open_beside_an_unrelated_closed_order": (["CHILD", "PARENT"], [["UNRELATED"]], "PARENT"),
}
# Listings of two or more orders without a client ID, none of them proven the coid's.
AMBIGUOUS = {
    "child_of_an_unlisted_parent_beside_an_unrelated_order": (["CHILD"], [["UNRELATED"]]),
    "unrelated_order_listed_before_a_child_of_an_unlisted_parent": (["UNRELATED", "CHILD"], [[]]),
    "two_orders_without_a_client_id_on_one_closed_page": ([], [["UNRELATED", "SECOND"]]),
    "two_orders_without_a_client_id_in_both_books": (["SECOND"], [["UNRELATED"]]),
    "two_orders_without_a_client_id_on_two_closed_pages": ([], [["UNRELATED", FULL], ["SECOND"]]),
    "parent_named_by_a_closed_child_beside_an_unrelated_order": ([], [["CHILD", "PARENT", "UNRELATED"]]),
}


def _row(book, name, status):
    """``name``'s order as Kraken lists it under the coid's userref in the ``status`` book.

    ``EXACT`` carries the coid as its client ID. The others carry none, as an earlier build sent
    them: ``CHILD`` is the conditional close ``PARENT`` created, and has executed nothing, and
    ``UNRELATED``, ``SECOND`` and ``LEGACY`` are orders of their own.
    """
    row = dict(book.match, status=status, vol_exec=EXECUTED[name])
    if name != "EXACT":
        del row["cl_ord_id"]
    if name == "CHILD":
        row["refid"] = "PARENT"
    return row


def _list(book, opened, pages):
    """List ``opened`` on the book and each of ``pages`` as a page of Get Closed Orders, all under the coid's userref."""
    book.opened = {name: _row(book, name, "open") for name in opened}
    listed = []
    for number, names in enumerate(pages):
        page = {name: _row(book, name, "closed") for name in names if name != FULL}
        if FULL in names:
            others = {f"OTHER-{number}-{i}": f"other-{number}-{i}" for i in range(50 - len(page))}
            page.update({txid: dict(book.match, cl_ord_id=client, status="closed") for txid, client in others.items()})
        listed.append(page)
    count = sum(len(page) for page in listed)
    book.pages = {50 * number: {"closed": page, "count": count} for number, page in enumerate(listed)}


@pytest.mark.parametrize("listing", sorted(PROVEN))
def test_the_send_returns_the_order_proven_the_coids_and_credits_what_it_executed(order, listing):
    book, send = order
    opened, pages, proven = PROVEN[listing]
    _list(book, opened, pages)

    result = send()

    assert (result.id, result.filled_qty) == (proven, Decimal(EXECUTED[proven]))
    assert "AddOrder" not in book.requests()


@pytest.mark.parametrize("listing", sorted(PROVEN))
def test_the_settlement_reads_the_order_the_send_returns(order, home, listing):
    book, _send = order
    opened, pages, proven = PROVEN[listing]
    _list(book, opened, pages)

    outcome = book.adapter(home).order_outcome(book.coid, pair=K_PAIR)

    status = "partial" if proven in opened else "filled"
    assert (outcome.status, outcome.filled_qty, outcome.authoritative) == (status, Decimal(EXECUTED[proven]), True)
    assert set(book.requests()) <= {"OpenOrders", "ClosedOrders"}, "nothing is sent"


@pytest.mark.parametrize("listing", sorted(AMBIGUOUS))
def test_orders_without_a_client_id_none_proven_the_coids_refuse_the_send_and_credit_nothing(order, listing):
    book, send = order
    _list(book, *AMBIGUOUS[listing])

    with pytest.raises(RuntimeError, match=UNTOLD):
        send()

    assert "AddOrder" not in book.requests()


@pytest.mark.parametrize("listing", sorted(AMBIGUOUS))
def test_the_settlement_of_orders_none_proven_the_coids_is_unknown_never_a_fill(order, home, listing):
    book, _send = order
    _list(book, *AMBIGUOUS[listing])

    outcome = book.adapter(home).order_outcome(book.coid, pair=K_PAIR)

    assert (outcome.status, outcome.filled_qty, outcome.authoritative) == ("unknown", Decimal(0), False)


@pytest.mark.parametrize("damage", ["open", "closed"])
@pytest.mark.parametrize("listing", sorted({**PROVEN, **AMBIGUOUS}))
def test_a_reply_without_its_list_refuses_the_send_unless_the_coids_own_id_is_listed(order, home, listing, damage):
    """A list Kraken did not show may hold the order that decides: only the coid's own client ID outweighs it.

    Its settlement, once both lists are read in full, reads what a send reading them in full returns.
    """
    book, send = order
    opened, pages, *proven = {**PROVEN, **AMBIGUOUS}[listing]
    _list(book, opened, pages)
    book.damage = damage
    exact_shown = proven == ["EXACT"] and damage == "open"  # the exact ID is on the closed page

    if exact_shown:
        assert (send().id, book.damage) == ("EXACT", None)
    else:
        with pytest.raises(RuntimeError, match=UNREAD):
            send()

    assert "AddOrder" not in book.requests()
    settled = book.adapter(home).order_outcome(book.coid, pair=K_PAIR)
    expected = Decimal(EXECUTED[proven[0]]) if proven else Decimal(0)
    assert (settled.filled_qty, settled.status == "unknown") == (expected, not proven)


@pytest.mark.parametrize("exact", [True, False])
@pytest.mark.parametrize("child_book", ["open", "closed"])
def test_an_unrelated_fill_listed_before_the_child_is_not_credited_and_nothing_is_resent(
    order, home, child_book, exact
):
    """The unrelated-legacy control above with its rows reversed: the unrelated order, which executed, comes first."""
    book, send = order
    child = dict(book.match, status=child_book, refid="PARENT", vol_exec="0")
    other = dict(book.match, status="open", vol_exec="1")
    del child["cl_ord_id"], other["cl_ord_id"]
    book.opened = {"UNRELATED": other}
    closed = {}
    if child_book == "open":
        book.opened["CHILD"] = child
    else:
        closed["CHILD"] = child
    if exact:
        closed["EXACT"] = dict(book.match, status="closed", vol_exec="0.25")
    book.pages[0] = {"closed": closed}

    if exact:
        result = send()
        assert (result.id, result.filled_qty) == ("EXACT", Decimal("0.25"))
    else:
        with pytest.raises(RuntimeError, match=UNTOLD):
            send()
        assert book.adapter(home).order_outcome(book.coid, pair=K_PAIR).status == "unknown"
    assert "AddOrder" not in book.requests()


@pytest.mark.parametrize("bucket", ["open", "closed"])
def test_the_coids_own_id_later_in_a_reply_wins_over_an_order_without_one_listed_before_it(order, home, bucket):
    book, send = order
    rows = {
        "LEGACY": _row(book, "LEGACY", bucket),
        "OTHER": dict(book.match, cl_ord_id="other-client", status=bucket, vol_exec="1"),
        "EXACT": _row(book, "EXACT", bucket),
    }
    if bucket == "open":
        book.opened = rows
    closed = rows if bucket == "closed" else {}
    book.pages[0] = {"closed": closed, "count": len(closed)}

    result = send()

    assert (result.id, result.filled_qty) == ("EXACT", Decimal("0.25"))
    assert book.requests() == ["OpenOrders"] + ["ClosedOrders"] * (bucket == "closed")
    outcome = book.adapter(home).order_outcome(book.coid, pair=K_PAIR)
    assert (outcome.status, outcome.filled_qty) == ("partial" if bucket == "open" else "filled", Decimal("0.25"))


def test_a_lone_open_close_that_executed_nothing_stops_a_resend_and_settles_as_unknown(order, home):
    """It shows its parent, the coid's order, was sent, but not what that order executed."""
    book, send = order
    _list(book, ["CHILD"], [[]])

    result = send()

    assert (result.id, result.filled_qty) == ("CHILD", Decimal(0))
    outcome = book.adapter(home).order_outcome(book.coid, pair=K_PAIR)
    assert (outcome.status, outcome.filled_qty, outcome.authoritative) == ("unknown", Decimal(0), False)
    assert "AddOrder" not in book.requests()


@pytest.mark.parametrize(
    ("opened", "closed", "credited"),
    [
        (["NOT_FINITE", "EXACT"], [], False),
        (["EXACT", "NOT_FINITE"], [], True),
        (["NOT_FINITE"], ["LEGACY"], False),
    ],
    ids=["before_the_coids_own_id", "after_the_coids_own_id", "beside_an_order_without_a_client_id"],
)
def test_a_row_whose_trigger_price_is_not_a_finite_number_refuses_the_lookup_unless_the_coids_own_id_comes_first(
    order, home, opened, closed, credited
):
    """Passed over, the row could be the coid's own order: the send refuses and the settlement is unknown.

    The reads stop at the coid's own ID, so a row listed after it is never read.
    """
    book, send = order
    not_finite = {**_row(book, "UNRELATED", "open"), "stopprice": "NaN"}
    book.opened = {name: not_finite if name == "NOT_FINITE" else _row(book, name, "open") for name in opened}
    book.pages[0] = {"closed": {name: _row(book, name, "closed") for name in closed}, "count": len(closed)}

    outcome = book.adapter(home).order_outcome(book.coid, pair=K_PAIR)

    if credited:
        result = send()
        assert (result.id, result.filled_qty) == ("EXACT", Decimal("0.25"))
        assert (outcome.status, outcome.filled_qty) == ("partial", Decimal("0.25"))
    else:
        with pytest.raises(RuntimeError, match=UNREAD):
            send()
        assert outcome.status == "unknown"
    assert "AddOrder" not in book.requests()


@pytest.mark.parametrize("legacy", [True, False])
def test_the_close_of_an_order_with_another_client_id_names_no_order_of_the_coids(order, home, legacy):
    """An open conditional close names the order that created it; one with another client ID makes it that client's.

    So it neither stands in for the coid's order nor makes a second family beside the one order without a
    client ID. Without that order, only the other client's orders are listed, and the send refuses as for them.
    """
    book, send = order
    close = dict(book.match, status="open", refid="OTHER", vol_exec="0")
    del close["cl_ord_id"]
    book.opened = {"CLOSE": close}
    closed = {"OTHER": dict(book.match, cl_ord_id="other-client", status="closed", vol_exec="1")}
    if legacy:
        closed["LEGACY"] = _row(book, "LEGACY", "closed")
    book.pages[0] = {"closed": closed, "count": len(closed)}

    outcome = book.adapter(home).order_outcome(book.coid, pair=K_PAIR)

    if legacy:
        result = send()
        assert (result.id, result.filled_qty) == ("LEGACY", Decimal(1))
        assert (outcome.status, outcome.filled_qty) == ("filled", Decimal(1))
    else:
        with pytest.raises(RuntimeError, match=UNREAD):
            send()
        assert outcome.status == "unknown"
    assert "AddOrder" not in book.requests()


@pytest.mark.parametrize("read_later", ["EXACT", "SECOND"])
@pytest.mark.parametrize("unread_book", ["open", "closed"])
def test_beside_a_row_it_cannot_read_the_order_selected_stops_a_resend_but_credits_no_fill(
    order, home, unread_book, read_later
):
    """Kraken lists a row without its volume beside the one order without a client ID, a legacy fill of 1.

    The row may be the coid's own order, or a second order without a client ID, so the legacy fill is not
    proven the coid's: the send returns that order, so nothing is sent, and credits nothing, and the
    settlement is unknown. Read in full, the row is the coid's own order, credited, or a second order
    without a client ID, so nothing is.
    """
    book, send = order
    row = _row(book, read_later, unread_book)
    volume = row.pop("vol")
    legacy = {"LEGACY": _row(book, "LEGACY", "closed")}
    book.opened = {read_later: row} if unread_book == "open" else {}
    closed = legacy if unread_book == "open" else {read_later: row, **legacy}
    book.pages[0] = {"closed": closed, "count": len(closed)}

    result = send()

    assert (result.id, result.filled_qty) == ("LEGACY", Decimal(0))
    assert "AddOrder" not in book.requests()
    assert book.adapter(home).order_outcome(book.coid, pair=K_PAIR).status == "unknown"

    row["vol"] = volume
    outcome = book.adapter(home).order_outcome(book.coid, pair=K_PAIR)
    if read_later == "EXACT":
        status = "partial" if unread_book == "open" else "filled"
        assert (outcome.status, outcome.filled_qty) == (status, Decimal("0.25"))
    else:
        assert (outcome.status, outcome.filled_qty) == ("unknown", Decimal(0))


# The lookup reads Get Closed Orders 50 orders a page, five pages at most: offsets 0 to 200.
# Ahead of the coid's own ID, on the last of them, come an unrelated fill and the parent the
# open child names, both without a client ID.
BOUNDED_PAGES = {
    "unrelated_first": [["UNRELATED", "PARENT", FULL], [FULL], [FULL], [FULL], ["EXACT"]],
    "parent_first": [["PARENT", "UNRELATED", FULL], [FULL], [FULL], [FULL], ["EXACT"]],
}


@pytest.mark.parametrize("damaged", [None, 0, 50, 100, 150, 200], ids=lambda offset: f"without_list_at_{offset}")
@pytest.mark.parametrize("read", ["send", "settlement"])
@pytest.mark.parametrize("first", sorted(BOUNDED_PAGES))
def test_the_coids_own_id_on_the_last_page_the_lookup_reads_is_the_only_fill_credited(
    order, home, first, read, damaged
):
    """The send and the settlement read every page up to the coid's own ID and credit only its 0.25.

    Never the unrelated order's 1 or the named parent's 0.5. A page without its list stops the read
    there: the send refuses and the settlement is unknown, and the next read, in full, credits 0.25.
    """
    book, send = order
    _list(book, ["CHILD"], BOUNDED_PAGES[first])
    if damaged is not None:
        book.damage, book.damaged_offset = "closed", damaged

    def look():
        if read == "send":
            ref = send()
            return ref.id, ref.filled_qty
        outcome = book.adapter(home).order_outcome(book.coid, pair=K_PAIR)
        return outcome.status, outcome.filled_qty

    exact = ("EXACT" if read == "send" else "filled", Decimal("0.25"))
    if damaged is None:
        assert look() == exact
    elif read == "send":
        with pytest.raises(RuntimeError, match=UNREAD):
            look()
    else:
        assert look() == ("unknown", Decimal(0))
    assert book.offsets == list(range(0, (200 if damaged is None else damaged) + 1, 50)), "read up to that page"

    book.offsets.clear()
    assert look() == exact
    assert book.offsets == [0, 50, 100, 150, 200]
    assert "AddOrder" not in book.requests()


def _others(book, offset, count):
    """``count`` orders with other client IDs on the coid's userref, for the closed page at ``offset``."""
    return {
        f"OTHER-{offset}-{i}": dict(book.match, cl_ord_id=f"other-{offset}-{i}", status="closed") for i in range(count)
    }


def _after_the_legacy_parent(book, later):
    """Closed pages whose first lists the legacy parent, filled 0.5, then 49 orders with other client IDs.

    ``later`` says what the history holds after that full page.
    """
    first = {"PARENT": _row(book, "PARENT", "closed"), **_others(book, 0, 49)}
    full = {offset: _others(book, offset, 50) for offset in (50, 100, 150)}
    exact = {"EXACT": _row(book, "EXACT", "closed")}
    return {
        "read_to_its_end_on_the_next_page": {0: (first, 51), 50: (_others(book, 50, 1), 51)},
        "read_to_its_end_on_the_last_page_read": {
            0: (first, 201),
            **{o: (full[o], 201) for o in full},
            200: (_others(book, 200, 1), 201),
        },
        "with_the_coids_own_id_on_the_next_page": {0: (first, 51), 50: (exact, 51)},
        "with_the_coids_own_id_on_the_last_page_read": {
            0: (first, 201),
            **{o: (full[o], 201) for o in full},
            200: (exact, 201),
        },
        "with_the_next_page_missing_its_list": {0: (first, 51), 50: (None, 51)},
        "with_the_next_page_repeating_an_order": {0: (first, 51), 50: ({"OTHER-0-0": first["OTHER-0-0"]}, 51)},
        "with_the_count_shrinking": {0: (first, 60), 50: (_others(book, 50, 1), 50)},
        "with_the_next_page_short_of_the_count": {0: (first, 60), 50: ({}, 60)},
        "past_the_page_bound": {
            0: (first, 251),
            **{o: (full[o], 251) for o in full},
            200: (_others(book, 200, 50), 251),
        },
    }[later]


LATER_HISTORY = {
    "read_to_its_end_on_the_next_page": ("PARENT", [0, 50]),
    "read_to_its_end_on_the_last_page_read": ("PARENT", [0, 50, 100, 150, 200]),
    "with_the_coids_own_id_on_the_next_page": ("EXACT", [0, 50]),
    "with_the_coids_own_id_on_the_last_page_read": ("EXACT", [0, 50, 100, 150, 200]),
    "with_the_next_page_missing_its_list": (None, [0, 50]),
    "with_the_next_page_repeating_an_order": (None, [0, 50]),
    "with_the_count_shrinking": (None, [0, 50]),
    "with_the_next_page_short_of_the_count": (None, [0, 50]),
    "past_the_page_bound": (None, [0, 50, 100, 150, 200]),
}


@pytest.mark.parametrize("later", sorted(LATER_HISTORY))
@pytest.mark.parametrize("read", ["send", "settlement"])
@pytest.mark.parametrize("opened", ["empty", "the_parents_close_that_executed_nothing"])
def test_a_legacy_parent_on_a_full_first_page_counts_only_once_the_history_after_it_is_read_to_its_end(
    order, home, opened, read, later
):
    """A full page never ends the history: the send and the settlement both read on, within the page bound.

    The coid's own ID on a later page wins, with its 0.25. A history read to its end proves the parent
    the coid's, with its 0.5. A later page that is missing its list, repeats an order, shrinks the
    count or stops short of it, or a history that runs past the bound, proves nothing: the send
    refuses and the settlement is unknown, and nothing is credited.
    """
    book, send = order
    book.opened = {"CHILD": _row(book, "CHILD", "open")} if opened != "empty" else {}
    pages = _after_the_legacy_parent(book, later)
    book.pages = {
        o: {"count": count} if rows is None else {"closed": rows, "count": count} for o, (rows, count) in pages.items()
    }
    proven, offsets = LATER_HISTORY[later]

    if read == "send":
        if proven is None:
            with pytest.raises(RuntimeError, match=UNREAD):
                send()
        else:
            result = send()
            assert (result.id, result.filled_qty) == (proven, Decimal(EXECUTED[proven]))
    else:
        outcome = book.adapter(home).order_outcome(book.coid, pair=K_PAIR)
        credited = ("filled", Decimal(EXECUTED[proven]), True) if proven else ("unknown", Decimal(0), False)
        assert (outcome.status, outcome.filled_qty, outcome.authoritative) == credited
    assert book.offsets == offsets, "read to the end the bound allows, or to the page that proves nothing"
    assert "AddOrder" not in book.requests()


# ---- two live ticks: a reply without its list changes nothing the arm owns ---------------

ENTRY_REF = coid_userref(K_ENTRY)  # the pack enters on bar 2 of HOLD, under K_ENTRY
DAMAGE = (None, "open", "closed")  # every reply read in full, or the first of that list without its object
UNPROVEN = {**AMBIGUOUS, "only_a_child_that_executed_nothing": (["CHILD"], [[]])}


def _sent_before(name: str, status: str) -> dict:
    """``name``'s order as Kraken lists it under the entry coid's userref; see ``_row``.

    ``CHILD`` is a stop-loss sell, the conditional close of ``PARENT``; the others are buys.
    """
    if name == "CHILD":
        return order_info(
            vol="0.50000000",
            vol_exec="0.00000000",
            status=status,
            pair=K_PAIR,
            side="sell",
            ordertype="stop-loss",
            userref=ENTRY_REF,
            refid="PARENT",
            stopprice="6.0000",
        )
    return order_info(
        vol="2.00000000",
        vol_exec=EXECUTED[name],
        status=status,
        pair=K_PAIR,
        side="buy",
        ordertype="limit" if status == "open" else "market",
        cl_ord_id=K_ENTRY if name == "EXACT" else None,
        userref=ENTRY_REF,
    )


class _SentBefore(FakeKrakenTransport):
    """A Kraken account on which an earlier build sent the entry's coid; its orders are ``_sent_before``'s.

    ``opened`` rest on the book. ``pages`` are what Get Closed Orders lists under the entry coid's
    ``userref``, 50 orders a page by ``ofs``, each page with the history's ``count``. A ``userref``
    or ``cl_ord_id`` filter is answered as Kraken documents it, and Get Open Orders without one (the
    snapshot's) lists the whole book. ``damage`` names the list, ``open`` or ``closed``, whose first
    reply to a ``userref`` filter comes without its object (a closed reply keeps its ``count``).
    Query Orders Info shows any order by txid; Add Order rests a stop and executes any other order.
    The account holds 1000 USD and 100 of the base, none of it the arm's, and lists no trade.
    """

    venue, pair, entry = "kraken", K_PAIR, K_ENTRY

    def __init__(self, opened: list[str], pages: list[list[str]], damage: str | None) -> None:
        super().__init__(
            asset_pairs={K_PAIR: {"ordermin": "0.01", "costmin": "0.5", "lot_decimals": 5, "pair_decimals": 4}},
            ticker_last="13",
            balances={"ZUSD": "1000.0000", K_BASE: "100.00000000"},
        )
        self.opened = {name: _sent_before(name, "open") for name in opened}
        self.pages: list[dict] = []
        for number, names in enumerate(pages):
            page = {name: _sent_before(name, "closed") for name in names if name != FULL}
            others = range(50 - len(page)) if FULL in names else ()
            page.update({f"OTHER-{number}-{i}": self._others(f"other-{number}-{i}") for i in others})
            self.pages.append(page)
        self.executed: dict[str, dict] = {}  # what Add Order executed
        self.damage = damage

    @staticmethod
    def _others(client: str) -> dict:
        """A buy of another client ID on the entry coid's userref: it is never the entry's."""
        return order_info(
            vol="1.00000000", vol_exec="1.00000000", status="closed", pair=K_PAIR, cl_ord_id=client, userref=ENTRY_REF
        )

    def post(self, url: str, form: dict[str, str], headers: dict[str, str]) -> object:
        endpoint = url.rsplit("/", 1)[-1]
        if endpoint not in {"OpenOrders", "ClosedOrders", "QueryOrders", "AddOrder"}:
            return super().post(url, form, headers)
        self.calls.append(KrakenCall(url=url, form=dict(form), headers=dict(headers)))
        closed = {**{txid: row for page in self.pages for txid, row in page.items()}, **self.executed}
        if endpoint == "QueryOrders":
            known = {**closed, **self.opened}
            asked = [txid for txid in str(form.get("txid", "")).split(",") if txid]
            return {"error": [], "result": {txid: copy.deepcopy(known[txid]) for txid in asked if txid in known}}
        if endpoint == "AddOrder":
            return self._add(form)
        bucket = "open" if endpoint == "OpenOrders" else "closed"
        if bucket == "open":
            reply = {"error": [], "result": {"open": self._filtered(self.opened, form)}}
        else:
            rows = list(self._filtered(closed, form).items())
            start = int(form.get("ofs", 0)) if "userref" in form else 0
            listed = rows[start : start + 50] if "userref" in form else rows
            reply = {"error": [], "result": {"closed": dict(listed), "count": len(rows)}}
        if "userref" in form and self.damage == bucket:
            self.damage = None
            del reply["result"][bucket]
        return reply

    @staticmethod
    def _filtered(rows: dict[str, dict], form: dict[str, str]) -> dict[str, dict]:
        if "cl_ord_id" in form:
            rows = {txid: row for txid, row in rows.items() if row.get("cl_ord_id") == form["cl_ord_id"]}
        elif "userref" in form:
            rows = {txid: row for txid, row in rows.items() if int(row.get("userref") or 0) == int(form["userref"])}
        return copy.deepcopy(rows)

    def _add(self, form: dict[str, str]) -> dict:
        txid = f"OADD{len(self.sent()):02d}-AAAAA-BBBBBB"
        stop = form.get("ordertype") == "stop-loss"
        row = order_info(
            vol=form["volume"],
            vol_exec="0.00000000" if stop else form["volume"],
            status="open" if stop else "closed",
            pair=form["pair"],
            side=form["type"],
            ordertype=form.get("ordertype", ""),
            cl_ord_id=form.get("cl_ord_id"),
            userref=int(form.get("userref") or 0),
            stopprice=form.get("price", "0.00000000") if stop else "0.00000000",
        )
        (self.opened if stop else self.executed)[txid] = row
        return {"error": [], "result": {"descr": {"order": f"{form['type']} {form['volume']}"}, "txid": [txid]}}

    def adapter(self, home):
        return _KrakenAccount.adapter(self, home)

    def sent(self, coid: str | None = None) -> list[dict]:
        """Each Add Order sent, or those sent under ``coid``."""
        forms = [call.form for call in self.calls if call.url.endswith("/AddOrder")]
        return [form for form in forms if coid is None or form.get("cl_ord_id") == coid]


@pytest.fixture
def live(home, monkeypatch, fresh_keyring):
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    return home


def _two_ticks(root, monkeypatch, listing: tuple, damage: str | None) -> tuple:
    """Arm the pack flat in a home of its own, then tick the entry bar and the bar after it.

    Each tick reads through an adapter of its own, as each run does. Returns the home and the account.
    """
    home = root / f"read-{damage or 'in-full'}"
    home.mkdir()
    monkeypatch.setenv("KRELLBOT_HOME", str(home))
    opened, pages, *_proven = listing
    account = _SentBefore(opened, pages, damage)
    _arm_live(home, account, bought=False)
    for closes in (HOLD[:3], HOLD):
        run.tick(
            venue="kraken",
            venue_obj=account.adapter(home),
            reader=lambda _venue, _pair, closes=closes: _bars(closes),
            home=home,
            clock=lambda: NOW + 60,
        )
    return home, account


@pytest.mark.parametrize("listing", sorted(PROVEN))
def test_two_ticks_own_what_the_proven_order_executed_whether_or_not_the_first_userref_reply_lists_its_orders(
    live, monkeypatch, listing
):
    """Whichever list's first reply lacks its object, the arm owns what the order proven the coid's executed.

    Read in full, the send returns that order and the entry is credited at once. Otherwise the send
    refuses, and the next tick's settlement, reading the lists in full, credits the same.
    """
    owned = {}
    for damage in DAMAGE:
        home, account = _two_ticks(live, monkeypatch, PROVEN[listing], damage)
        owned[damage] = _owned(home, account)
        assert account.damage is None, "the reply without its list was read"
        assert account.sent(K_ENTRY) == [], "the entry's coid is never sent again"

    assert owned == dict.fromkeys(DAMAGE, Decimal(EXECUTED[PROVEN[listing][2]]))


@pytest.mark.parametrize("listing", sorted(UNPROVEN))
def test_two_ticks_on_orders_none_proven_the_coids_own_nothing_and_hold_entries_however_the_first_reply_reads(
    live, monkeypatch, listing
):
    """No fill is credited, read in full or not, and the entry stays an obligation that holds entries."""
    owned = {}
    for damage in DAMAGE:
        home, account = _two_ticks(live, monkeypatch, UNPROVEN[listing], damage)
        owned[damage] = _owned(home, account)
        assert account.damage is None, "the reply without its list was read"
        assert account.sent(K_ENTRY) == [], "the entry's coid is never sent again"
        obligations = read_obligations(home)
        assert [o.coid for o in obligations.unresolved] == [K_ENTRY]
        assert obligations.blocks_entries(venue="kraken", mode="live")

    assert owned == dict.fromkeys(DAMAGE, Decimal(0))
