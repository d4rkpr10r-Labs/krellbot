"""Kraken resend decisions across bounded client-ID lookups. Fake transport only.

Exercise exact market identity, conditional closes, contradictory copies,
incomplete reads and restart. Numeric references never prove ownership.
"""

import copy
import sys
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
TORN = "kraken listed one order twice, and the two copies disagree"
UNREAD_COPY = "kraken listed one order twice, and cannot read one copy"


class History(_KrakenAccount):
    def __init__(self, coid):
        super().__init__()
        self.coid = coid
        self.ref = coid_userref(coid)
        self.match = _kraken_order("market", "0", "10", cl_ord_id=coid, userref=self.ref)
        self.opened = {}
        self.pages = {}
        self.offsets = []
        # "open" or "closed": that list's first reply (for closed, at offset damaged_offset) comes without its object
        self.damage = None
        self.damaged_offset = 0
        self.replies["AddOrder"] = {"error": [], "result": {"txid": ["NEW"]}}

    def post(self, url, form, headers):
        if url.endswith(("/OpenOrders", "/ClosedOrders", "/AddOrder")):
            assert form["cl_ord_id"] == self.coid and "userref" not in form
        if url.endswith("/OpenOrders"):
            self.replies["OpenOrders"] = {"error": [], "result": {"open": self.opened}}
            if self.damage == "open":
                self.damage, self.replies["OpenOrders"] = None, {"error": [], "result": {}}
        if url.endswith("/ClosedOrders"):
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
    book.match["descr"]["type"] = "buy" if action == "entry" else "sell"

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


def test_empty_client_id_refuses_even_with_matching_userref(order):
    book, send = order
    book.opened = {"LEGACY": dict(book.match, cl_ord_id="")}
    book.pages[0] = {"closed": {}}
    with pytest.raises(RuntimeError, match=UNREAD):
        send()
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
def test_malformed_client_id_never_supplies_a_fill_or_allows_resend(order, bucket, partial):
    book, send = order
    rows = {"OTHER": dict(book.match, cl_ord_id=["other-client"], status=bucket, vol_exec="1")}
    if partial:
        rows["UNREADABLE"] = None
    if bucket == "open":
        book.opened = rows
    closed = rows if bucket == "closed" else {}
    book.pages[0] = {"closed": closed, "count": len(closed)}
    with pytest.raises(RuntimeError, match="kraken listed an open order it cannot read"):
        send()
    assert book.requests() == ["OpenOrders", "ClosedOrders"]


def test_exact_closed_order_keeps_its_own_fill_without_userref(order):
    book, send = order
    legacy = dict(book.match, status="closed", vol_exec="1")
    del legacy["userref"]
    book.pages[0] = {"closed": {"LEGACY": legacy}, "count": 1}
    result = send()
    assert (result.id, result.filled_qty) == ("LEGACY", 1)
    assert book.requests() == ["OpenOrders", "ClosedOrders"]


@pytest.mark.parametrize("bucket", ["open", "closed"])
@pytest.mark.parametrize("executed", ["1", None])
def test_linked_child_never_supplies_the_parent_fill(order, bucket, executed):
    book, send = order
    child = dict(book.match, status=bucket, refid="PARENT", vol_exec=executed)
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
def test_zero_execution_child_does_not_mask_its_exact_parent(order, parent_book):
    book, send = order
    child = dict(book.match, status="open", refid="PARENT", vol_exec="0")
    parent = dict(book.match, status=parent_book, vol_exec="0.5")
    del child["cl_ord_id"]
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
    del other["cl_ord_id"]
    if exact:
        del child["cl_ord_id"]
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
EXECUTED = {
    "EXACT": "0.25",
    "PARENT": "0.5",
    "CHILD": "0",
    "UNRELATED": "1",
    "SECOND": "0.75",
    "LEGACY": "1",
    "SECOND_CHILD": "0",
}
REFID = {"CHILD": "PARENT", "SECOND_CHILD": "SECOND"}  # each conditional close, and the order that created it

# Listings in which one order is proven the coid's, and that order.
PROVEN = {
    "exact_id_beside_a_child_and_orders_without_a_client_id": (["CHILD", "UNRELATED"], [["SECOND", "EXACT"]], "EXACT"),
    "one_order_with_exact_client_id_closed": ([], [["LEGACY"]], "LEGACY"),
    "one_order_with_exact_client_id_open": (["LEGACY"], [[]], "LEGACY"),
    "parent_named_by_the_child_listed_before_an_unrelated_order": (["CHILD", "UNRELATED"], [["PARENT"]], "PARENT"),
    "parent_named_by_the_child_listed_after_an_unrelated_order": (["UNRELATED", "CHILD"], [["PARENT"]], "PARENT"),
    "parent_after_an_unrelated_order_on_its_closed_page": (["CHILD"], [["UNRELATED", "PARENT"]], "PARENT"),
    "parent_before_an_unrelated_order_on_its_closed_page": (["CHILD"], [["PARENT", "UNRELATED"]], "PARENT"),
    "parent_a_closed_page_after_an_unrelated_order": (["CHILD"], [["UNRELATED", FULL], ["PARENT"]], "PARENT"),
    "parent_a_closed_page_before_an_unrelated_order": (["CHILD"], [["PARENT", FULL], ["UNRELATED"]], "PARENT"),
    "parent_open_beside_an_unrelated_closed_order": (["CHILD", "PARENT"], [["UNRELATED"]], "PARENT"),
}
# Multiple rows claim the requested ID. A child cannot be its parent.
AMBIGUOUS = {
    "child_of_an_unlisted_parent_beside_an_unrelated_order": (["CHILD"], [["UNRELATED"]]),
    "unrelated_order_listed_before_a_child_of_an_unlisted_parent": (["UNRELATED", "CHILD"], [[]]),
    "two_orders_claiming_the_same_client_id_on_one_closed_page": ([], [["UNRELATED", "SECOND"]]),
    "two_orders_claiming_the_same_client_id_in_both_books": (["SECOND"], [["UNRELATED"]]),
    "two_orders_claiming_the_same_client_id_on_two_closed_pages": ([], [["UNRELATED", FULL], ["SECOND"]]),
    "parent_named_by_a_closed_child_beside_an_unrelated_order": ([], [["CHILD", "PARENT", "UNRELATED"]]),
}


def _row(book, name, status):
    """``name``'s order as Kraken lists it under the coid's userref in the ``status`` book.

    ``EXACT`` carries the coid as its client ID. The others carry none, as an earlier build sent
    them: ``CHILD`` is the conditional close ``PARENT`` created and ``SECOND_CHILD`` the one
    ``SECOND`` created, neither of which has executed anything, and ``UNRELATED``, ``SECOND``
    and ``LEGACY`` are orders of their own.
    """
    row = dict(book.match, status=status, vol_exec=EXECUTED[name])
    if name != "EXACT":
        del row["cl_ord_id"]
    if name in REFID:
        row["refid"] = REFID[name]
    return row


def _list(book, opened, pages, *, claims=()):
    """Only explicitly claimed orders and EXACT carry the requested client ID."""
    book.opened = {name: _row(book, name, "open") for name in opened}
    listed = []
    for number, names in enumerate(pages):
        page = {name: _row(book, name, "closed") for name in names if name != FULL}
        if FULL in names:
            others = {f"OTHER-{number}-{i}": f"other-{number}-{i}" for i in range(50 - len(page))}
            page.update({txid: dict(book.match, cl_ord_id=client, status="closed") for txid, client in others.items()})
        listed.append(page)
    for rows in [book.opened, *listed]:
        for name in claims:
            if name in rows:
                rows[name]["cl_ord_id"] = book.coid
    count = sum(len(page) for page in listed)
    book.pages = {50 * number: {"closed": page, "count": count} for number, page in enumerate(listed)}


@pytest.mark.parametrize("listing", sorted(PROVEN))
def test_the_send_returns_the_order_proven_the_coids_and_credits_what_it_executed(order, listing):
    book, send = order
    opened, pages, proven = PROVEN[listing]
    _list(book, opened, pages, claims=[proven])

    result = send()

    assert (result.id, result.filled_qty) == (proven, Decimal(EXECUTED[proven]))
    assert "AddOrder" not in book.requests()


@pytest.mark.parametrize("listing", sorted(PROVEN))
def test_the_settlement_reads_the_order_the_send_returns(order, home, listing):
    book, _send = order
    opened, pages, proven = PROVEN[listing]
    _list(book, opened, pages, claims=[proven])

    outcome = book.adapter(home).order_outcome(book.coid, pair=K_PAIR)

    status = "partial" if proven in opened else "filled"
    assert (outcome.status, outcome.filled_qty, outcome.authoritative) == (status, Decimal(EXECUTED[proven]), True)
    assert set(book.requests()) <= {"OpenOrders", "ClosedOrders"}, "nothing is sent"


@pytest.mark.parametrize("listing", sorted(AMBIGUOUS))
def test_conflicting_claims_refuse_the_send_and_credit_nothing(order, listing):
    book, send = order
    _list(book, *AMBIGUOUS[listing], claims=EXECUTED)

    with pytest.raises(RuntimeError, match=UNTOLD):
        send()

    assert "AddOrder" not in book.requests()


@pytest.mark.parametrize("listing", sorted(AMBIGUOUS))
def test_the_settlement_of_orders_none_proven_the_coids_is_unknown_never_a_fill(order, home, listing):
    book, _send = order
    _list(book, *AMBIGUOUS[listing], claims=EXECUTED)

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
    _list(book, opened, pages, claims=proven)
    if not proven:
        # Neither surviving book can establish absence from malformed IDs.
        for rows in [book.opened, *(page["closed"] for page in book.pages.values())]:
            for name in rows.keys() & EXECUTED.keys():
                rows[name]["cl_ord_id"] = []
    book.damage = damage
    if damage == "open" and proven and proven[0] not in opened:
        assert (send().id, book.damage) == (proven[0], None)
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
    del other["cl_ord_id"]
    if exact:
        del child["cl_ord_id"]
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
    assert book.requests() == ["OpenOrders", "ClosedOrders"]
    outcome = book.adapter(home).order_outcome(book.coid, pair=K_PAIR)
    assert (outcome.status, outcome.filled_qty) == ("partial" if bucket == "open" else "filled", Decimal("0.25"))


def test_a_lone_open_close_that_executed_nothing_stops_a_resend_and_settles_as_unknown(order, home):
    """A child claiming the parent's ID cannot prove a market fill or authorize a resend."""
    book, send = order
    _list(book, ["CHILD"], [[]], claims=["CHILD"])
    with pytest.raises(RuntimeError, match=UNTOLD):
        send()
    outcome = book.adapter(home).order_outcome(book.coid, pair=K_PAIR)
    assert (outcome.status, outcome.filled_qty, outcome.authoritative) == ("unknown", Decimal(0), False)
    assert "AddOrder" not in book.requests()


@pytest.mark.parametrize("first", ["PARENT", "SECOND"], ids=lambda name: f"{name.lower()}_listed_first")
@pytest.mark.parametrize("read", ["send", "settlement"])
def test_two_orders_each_named_by_an_open_close_that_executed_nothing_refuse_the_send_and_settle_as_unknown(
    order, home, read, first
):
    """Each close shows its own order was sent, so neither is the one order so named: neither is proven the coid's.

    Whichever comes first, the send refuses and the settlement is unknown: nothing is sent or credited.
    """
    book, send = order
    second = "SECOND" if first == "PARENT" else "PARENT"
    closes = {"PARENT": "CHILD", "SECOND": "SECOND_CHILD"}
    _list(book, [closes[first], closes[second]], [[first, second]], claims=[first, second])

    if read == "send":
        with pytest.raises(RuntimeError, match=UNTOLD):
            send()
    else:
        outcome = book.adapter(home).order_outcome(book.coid, pair=K_PAIR)
        assert (outcome.status, outcome.filled_qty, outcome.authoritative) == ("unknown", Decimal(0), False)
    assert "AddOrder" not in book.requests()


@pytest.mark.parametrize(
    ("opened", "closed", "credited"),
    [
        (["NOT_FINITE", "EXACT"], [], True),
        (["EXACT", "NOT_FINITE"], [], True),
        ([], ["NOT_FINITE", "EXACT"], True),
        ([], ["EXACT", "NOT_FINITE"], True),
        (["NOT_FINITE"], ["EXACT"], True),
        (["NOT_FINITE"], ["LEGACY"], False),
        ([], ["NOT_FINITE"], False),
    ],
    ids=[
        "before_the_coids_own_id_on_the_book",
        "after_the_coids_own_id_on_the_book",
        "before_the_coids_own_id_on_its_closed_page",
        "after_the_coids_own_id_on_its_closed_page",
        "on_the_book_and_the_coids_own_id_closed",
        "beside_an_order_without_a_client_id",
        "alone",
    ],
)
def test_a_row_whose_trigger_price_is_not_a_finite_number_refuses_the_lookup_unless_the_coids_own_id_is_listed(
    order, home, opened, closed, credited
):
    """Passed over, the row could be the coid's own order: the send refuses and the settlement is unknown.

    The coid's own ID, listed readable, wins all the same, whether the row comes before it or after it.
    """
    book, send = order
    not_finite = {**_row(book, "UNRELATED", "open"), "stopprice": "NaN"}

    def listed(names, status):
        return {
            name: {**not_finite, "status": status} if name == "NOT_FINITE" else _row(book, name, status)
            for name in names
        }

    book.opened = listed(opened, "open")
    book.pages[0] = {"closed": listed(closed, "closed"), "count": len(closed)}

    outcome = book.adapter(home).order_outcome(book.coid, pair=K_PAIR)

    if credited:
        result = send()
        assert (result.id, result.filled_qty) == ("EXACT", Decimal("0.25"))
        status = "partial" if "EXACT" in opened else "filled"
        assert (outcome.status, outcome.filled_qty) == (status, Decimal("0.25"))
    else:
        with pytest.raises(RuntimeError, match=UNREAD):
            send()
        assert outcome.status == "unknown"
    assert "AddOrder" not in book.requests()


@pytest.mark.parametrize("legacy", [True, False])
def test_the_close_of_an_order_with_another_client_id_names_no_order_of_the_coids(order, home, legacy):
    """Another client’s order cannot establish ownership, even with a linked close."""
    book, send = order
    close = dict(book.match, status="open", refid="OTHER", vol_exec="0")
    del close["cl_ord_id"]
    book.opened = {"CLOSE": close}
    closed = {"OTHER": dict(book.match, cl_ord_id="other-client", status="closed", vol_exec="1")}
    if legacy:
        closed["LEGACY"] = dict(_row(book, "LEGACY", "closed"), cl_ord_id=book.coid)
    else:
        close["cl_ord_id"] = []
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
    """Refuse an unreadable volume. On recovery credit only the exact order."""
    book, send = order
    row = _row(book, read_later, unread_book)
    volume = row.pop("vol")
    legacy = {"LEGACY": _row(book, "LEGACY", "closed")}
    book.opened = {read_later: row} if unread_book == "open" else {}
    closed = legacy if unread_book == "open" else {read_later: row, **legacy}
    book.pages[0] = {"closed": closed, "count": len(closed)}

    with pytest.raises(RuntimeError, match=UNREAD):
        send()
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


def _after_the_parent(book, later):
    """Closed pages whose first lists the parent, filled 0.5, then 49 orders with other client IDs.

    ``later`` says what the history holds after that full page.
    """
    first = {"PARENT": _row(book, "PARENT", "closed"), **_others(book, 0, 49)}
    if not later.startswith("with_the_coids_own_id"):
        # Even a match on page one needs a complete history to exclude duplicates.
        first["PARENT"]["cl_ord_id"] = book.coid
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
def test_a_parent_on_a_full_first_page_counts_only_once_the_history_after_it_is_read_to_its_end(
    order, home, opened, read, later
):
    """A full page never ends the history: the send and the settlement both read on, within the page bound.

    The coid's own ID on a later page wins, with its 0.25. Otherwise the parent carries that ID
    on page one, with its 0.5. A later page that is missing its list, repeats an order, shrinks the
    count or stops short of it, or a history that runs past the bound, proves nothing: the send
    refuses and the settlement is unknown, and nothing is credited.
    """
    book, send = order
    book.opened = {"CHILD": _row(book, "CHILD", "open")} if opened != "empty" else {}
    pages = _after_the_parent(book, later)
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


# ---- one order listed twice: on the book, and again closed -------------------------------
#
# Get Open Orders is read before Get Closed Orders, so an order that closes between the two
# reads is listed in both, under one txid. Its closed copy counts, and only when it agrees with
# the copy on the book. Both identify the same market order, and execution cannot
# decrease. Numeric references neither prove ownership nor override the client ID.
# Incomplete or contradictory copies of an exact match never permit a resend or fill.

ANOTHER_USERREF = object()  # a userref other than the coid's

# PARENT, listed on the book and again closed, each copy with the changes given, and what the
# closed copy executed, credited, or the refusal.
TWICE = {
    "unexecuted_on_the_book_then_filled": ({"vol_exec": "0"}, {"vol_exec": "1"}, "1"),
    "partly_filled_on_the_book_then_filled": ({"vol_exec": "0.5"}, {"vol_exec": "1"}, "1"),
    "closed_with_what_it_had_executed": ({"vol_exec": "0.5"}, {"vol_exec": "0.5"}, "0.5"),
    "closed_with_less_executed": ({"vol_exec": "0.5"}, {"vol_exec": "0.25"}, TORN),
    "closed_with_another_client_id": ({"vol_exec": "0.5"}, {"vol_exec": "0.25", "cl_ord_id": "other-client"}, TORN),
    "closed_without_the_client_id_it_had": ({"vol_exec": "0.5"}, {"vol_exec": "1", "cl_ord_id": None}, TORN),
    "closed_after_another_client_id": ({"vol_exec": "0.5", "cl_ord_id": "other-client"}, {"vol_exec": "1"}, TORN),
    "closed_with_a_different_quantity": ({"vol_exec": "0.5"}, {"vol_exec": "0.5", "vol": "3"}, TORN),
    "closed_naming_an_order_that_created_it": ({"vol_exec": "0.5"}, {"vol_exec": "0.5", "refid": "OTHER"}, UNTOLD),
    "closed_under_another_userref": ({"vol_exec": "0.5"}, {"vol_exec": "0.5", "userref": ANOTHER_USERREF}, "0.5"),
    "closed_under_another_userref_and_client_id": (
        {"vol_exec": "0.5"},
        {"vol_exec": "0.5", "userref": ANOTHER_USERREF, "cl_ord_id": "another-order"},
        TORN,
    ),
    "closed_without_a_readable_executed_volume": ({"vol_exec": "0.5"}, {"vol_exec": None}, TORN),
    "closed_without_a_readable_volume": ({"vol_exec": "0.5"}, {"vol": None}, UNREAD),
    "on_the_book_without_a_readable_volume": ({"vol": None}, {"vol_exec": "1"}, UNREAD),
}

# CHILD, the open close of PARENT that executed nothing, listed again closed with the changes
# given, beside PARENT's 0.5 and an unrelated 1, both closed without a client ID; and the refusal.
CLOSE_TWICE = {
    "executed_once_closed": ({"vol_exec": "0.5"}, UNTOLD),
    "cancelled_once_closed": ({"status": "canceled"}, UNTOLD),
    "naming_another_order_once_closed": ({"refid": "UNRELATED"}, UNTOLD),
    "with_another_client_id_once_closed": ({"cl_ord_id": "other-client"}, UNTOLD),
}

CLOSED_PAGE = pytest.mark.parametrize("offset", [0, 200], ids=lambda offset: f"closed_at_{offset}")


def _copy(book, name, status, changes):
    """``name``'s row in the ``status`` book, with ``changes``: None drops a field."""
    row = _row(book, name, status)
    for key, value in changes.items():
        if value is None:
            row.pop(key, None)
        else:
            row[key] = book.ref + 1 if value is ANOTHER_USERREF else value
    return row


def _twice(book, offset, opened, closed):
    """List ``opened`` on the book and ``closed`` on the closed page at ``offset``.

    The pages before it are full of orders with other client IDs, so the lookup reads up to it.
    """
    count = offset + len(closed)
    book.opened = opened
    book.pages = {start: {"closed": _others(book, start, 50), "count": count} for start in range(0, offset, 50)}
    book.pages[offset] = {"closed": closed, "count": count}


def _read(book, send, home, read):
    """What ``read``, the send or the settlement, proves: ``(id, credited)`` or ``(status, filled, authoritative)``."""
    if read == "send":
        result = send()
        return result.id, result.filled_qty
    outcome = book.adapter(home).order_outcome(book.coid, pair=K_PAIR)
    return outcome.status, outcome.filled_qty, outcome.authoritative


def _refused(book, send, home, read, refusal):
    """True once ``read`` refuses: the send with ``refusal``, the settlement as unknown, never a fill."""
    if read == "send":
        with pytest.raises(RuntimeError, match=refusal):
            send()
        return True
    return _read(book, send, home, read) == ("unknown", Decimal(0), False)


@CLOSED_PAGE
@pytest.mark.parametrize("read", ["send", "settlement"])
@pytest.mark.parametrize("listing", sorted(TWICE))
def test_an_order_listed_on_the_book_and_again_closed_counts_once_and_only_when_its_copies_agree(
    order, home, listing, read, offset
):
    """Agreeing, the closed copy counts: the send credits, and the settlement reads, what it executed.

    Copies that disagree, or a copy the lookup cannot read, refuse the send and leave the settlement
    unknown. Nothing is sent.
    """
    book, send = order
    on_the_book, closed, proven = TWICE[listing]
    _twice(
        book,
        offset,
        {"PARENT": _copy(book, "PARENT", "open", {"cl_ord_id": book.coid, **on_the_book})},
        {"PARENT": _copy(book, "PARENT", "closed", {"cl_ord_id": book.coid, **closed})},
    )

    if proven in (TORN, UNREAD, UNTOLD):
        assert _refused(book, send, home, read, proven)
    elif read == "send":
        assert _read(book, send, home, read) == ("PARENT", Decimal(proven))
    else:
        assert _read(book, send, home, read) == ("filled", Decimal(proven), True)
    assert book.offsets == list(range(0, offset + 1, 50)), "read up to the closed copy"
    assert "AddOrder" not in book.requests()


@CLOSED_PAGE
@pytest.mark.parametrize("read", ["send", "settlement"])
def test_the_coids_own_id_listed_after_an_order_whose_copies_disagree_wins(order, home, read, offset):
    """An unrelated torn order cannot supply a fill or hide a separate, unambiguous exact ID."""
    book, send = order
    on_the_book, closed, _refusal = TWICE["closed_with_another_client_id"]
    _twice(
        book,
        offset,
        {"PARENT": _copy(book, "PARENT", "open", on_the_book)},
        {"PARENT": _copy(book, "PARENT", "closed", closed), "EXACT": _row(book, "EXACT", "closed")},
    )

    proven = ("EXACT", Decimal("0.25")) if read == "send" else ("filled", Decimal("0.25"), True)
    assert _read(book, send, home, read) == proven
    assert "AddOrder" not in book.requests()


@CLOSED_PAGE
@pytest.mark.parametrize("read", ["send", "settlement"])
@pytest.mark.parametrize("listing", [*sorted(CLOSE_TWICE), "only_closed_and_executed"])
def test_a_close_listed_on_the_book_and_again_closed_no_longer_proves_its_parent_the_coids(
    order, home, listing, read, offset
):
    """Its copy on the book rests no more, or disagrees with its closed copy: neither proves PARENT the coid's.

    So PARENT's 0.5 and the unrelated 1 remain, neither proven the coid's: the send refuses and the
    settlement is unknown, as when the close is listed only closed, and executed. Nothing is sent.
    """
    book, send = order
    closed = {"PARENT": _row(book, "PARENT", "closed"), "UNRELATED": _row(book, "UNRELATED", "closed")}
    if listing == "only_closed_and_executed":
        opened, refusal = {}, UNTOLD
        closed["CHILD"] = _copy(book, "CHILD", "closed", {"vol_exec": "0.5"})
    else:
        changes, refusal = CLOSE_TWICE[listing]
        opened = {"CHILD": _row(book, "CHILD", "open")}
        closed["CHILD"] = _copy(book, "CHILD", "closed", changes)
    # A conditional close is never a market order, even if Kraken associates it
    # with the requested client ID. Neither it nor the other fills can settle.
    if opened:
        opened["CHILD"]["cl_ord_id"] = book.coid
    closed["CHILD"].setdefault("cl_ord_id", book.coid)
    _twice(book, offset, opened, closed)

    assert _refused(book, send, home, read, refusal)
    assert book.offsets == list(range(0, offset + 1, 50)), "read up to the close's closed copy"
    assert "AddOrder" not in book.requests()


@CLOSED_PAGE
@pytest.mark.parametrize("read", ["send", "settlement"])
def test_same_client_id_on_two_transactions_cannot_supply_a_fill(order, home, read, offset):
    book, send = order
    _twice(
        book,
        offset,
        {"FIRST": _row(book, "EXACT", "open")},
        {"SECOND": _row(book, "EXACT", "closed")},
    )
    assert _refused(book, send, home, read, UNTOLD)
    assert book.offsets == list(range(0, offset + 1, 50))
    assert "AddOrder" not in book.requests()


# ---- Numeric metadata is never evidence of order identity -------------------------------
# Keep the full set of former userref parsing edge cases. All are irrelevant to
# the decision, including a numeric collision and a malformed reference on an exact match.

MISSING = object()
NOT_WHOLE = {
    "not_a_number": lambda ref: "not-a-number",
    "an_object": lambda ref: {"ref": ref},
    "a_list": lambda ref: [ref],
    "true": lambda ref: True,
    "empty_text": lambda ref: "",
    "the_coids_and_a_half": lambda ref: ref + 0.5,
    "the_coids_as_a_float": lambda ref: float(ref),
    "infinite": lambda ref: float("inf"),
    "the_coids_as_text_with_a_fraction": lambda ref: f"{ref}.0",
    "the_coids_as_text_after_a_space": lambda ref: f" {ref}",
}
WHOLE = {
    "the_coids_as_decimal_digits": lambda ref: str(ref),
    "another": lambda ref: ref + 1,
    "another_as_decimal_digits": lambda ref: str(ref + 1),
    "a_negative_one_as_decimal_digits": lambda ref: str(-ref),
    "zero": lambda ref: 0,
    "null": lambda ref: None,
    "missing": lambda ref: MISSING,
}
THIRTY_TWO_BITS = {
    "the_largest": lambda ref: 2**31 - 1,
    "the_smallest": lambda ref: -(2**31),
    "the_largest_as_decimal_digits": lambda ref: str(2**31 - 1),
    "the_smallest_as_decimal_digits": lambda ref: str(-(2**31)),
    "one_above_the_largest": lambda ref: 2**31,
    "one_below_the_smallest": lambda ref: -(2**31) - 1,
    "one_above_the_largest_as_decimal_digits": lambda ref: str(2**31),
    "one_below_the_smallest_as_decimal_digits": lambda ref: str(-(2**31) - 1),
    "the_largest_as_eleven_digits": lambda ref: "0" + str(2**31 - 1),
    "the_coids_plus_2_to_the_31": lambda ref: 2**31 + ref,
    "the_coids_plus_2_to_the_32": lambda ref: 2**32 + ref,
    "ten_to_the_20": lambda ref: 10**20,
    "twenty_nines_as_text": lambda ref: "9" * 20,
}


AFTER_THE_ROW = {
    "both_on_the_book": (["ROW", "EXACT"], []),
    "both_on_the_closed_page": ([], ["ROW", "EXACT"]),
    "the_row_on_the_book_and_the_coids_own_id_closed": (["ROW"], ["EXACT"]),
}
USERREF_BOOK = pytest.mark.parametrize("bucket", ["open", "closed"])


def _shown(book, name, status, userref):
    """``name``'s row in the ``status`` book (``_row``) with the userref ``userref`` gives for the coid's."""
    row = _row(book, name, status)
    value = userref(book.ref)
    if value is MISSING:
        row.pop("userref", None)
    else:
        row["userref"] = value
    return row


def _alone(book, bucket, txid, row):
    """List ``row`` alone, as ``txid``, in the ``bucket`` book; the other book lists nothing."""
    _twice(book, 0, {txid: row} if bucket == "open" else {}, {txid: row} if bucket == "closed" else {})


METADATA = {**NOT_WHOLE, **WHOLE, **THIRTY_TWO_BITS, "collision": lambda ref: ref}


def _ignored_reference(order, home, userref, read, bucket, client):
    book, send = order
    row = _shown(book, "PARENT", bucket, userref)
    if client == "exact":
        row["cl_ord_id"] = book.coid
    elif client == "other":
        row["cl_ord_id"] = "another"
    else:
        row.pop("cl_ord_id", None)
    _alone(book, bucket, "PARENT", row)
    if client != "exact":
        if read == "send":
            assert send().id == "NEW"
            assert book.requests() == ["OpenOrders", "ClosedOrders", "AddOrder"]
            return
        proven = ("unknown", Decimal(0), False)
    elif read == "send":
        proven = ("PARENT", Decimal("0.5"))
    else:
        proven = ("partial" if bucket == "open" else "filled", Decimal("0.5"), True)
    assert _read(book, send, home, read) == proven
    assert book.requests() == ["OpenOrders", "ClosedOrders"]


@USERREF_BOOK
@pytest.mark.parametrize("read", ["send", "settlement"])
@pytest.mark.parametrize("client", ["exact", "other", "absent"])
@pytest.mark.parametrize("shown", sorted(METADATA))
def test_numeric_reference_neither_confers_nor_invalidates_ownership(order, home, shown, read, bucket, client):
    _ignored_reference(order, home, METADATA[shown], read, bucket, client)


@pytest.mark.parametrize("listing", sorted(AFTER_THE_ROW))
@pytest.mark.parametrize("read", ["send", "settlement"])
@pytest.mark.parametrize("shown", ["not_a_number", "an_object", "the_coids_and_a_half"])
def test_the_coids_own_id_listed_after_a_row_whose_userref_is_not_a_whole_number_wins(
    order, home, shown, read, listing
):
    """The lookup reads on past such a row for the coid's own ID, which wins wherever it is listed."""
    book, send = order
    opened, closed = AFTER_THE_ROW[listing]

    def listed(names, status):
        return {
            name: _shown(book, "PARENT", status, NOT_WHOLE[shown]) if name == "ROW" else _row(book, name, status)
            for name in names
        }

    _twice(book, 0, listed(opened, "open"), listed(closed, "closed"))

    if read == "send":
        proven = ("EXACT", Decimal("0.25"))
    else:
        proven = ("partial" if "EXACT" in opened else "filled", Decimal("0.25"), True)
    assert _read(book, send, home, read) == proven
    assert "AddOrder" not in book.requests()


@pytest.fixture(params=["as_set", "unlimited"])
def int_digits(request):
    """How many digits ``int`` reads from text: as this interpreter sets it, or without limit.

    ``PYTHONINTMAXSTRDIGITS`` sets the same limit; an interpreter without one reads any number of digits.
    """
    get, put = getattr(sys, "get_int_max_str_digits", None), getattr(sys, "set_int_max_str_digits", None)
    limit = get() if get else None
    if put and request.param == "unlimited":
        put(0)
    try:
        yield request.param
    finally:
        if put:
            put(limit)


@USERREF_BOOK
@pytest.mark.parametrize("read", ["send", "settlement"])
@pytest.mark.parametrize("client", ["exact", "other", "absent"])
def test_five_thousand_digits_of_metadata_are_ignored_regardless_of_int_limit(
    order, home, int_digits, read, bucket, client
):
    _ignored_reference(order, home, lambda ref: "1" + "0" * 4999, read, bucket, client)


# ---- Only readable client and parent IDs can establish absence ---------------------------

NOT_TEXT = {
    "false": False,
    "zero": 0,
    "zero_as_a_float": 0.0,
    "an_empty_list": [],
    "an_empty_object": {},
    "true": True,
    "five": 5,
    "a_fraction": 1.5,
    "infinite": float("inf"),
    "a_nonempty_list": [1],
    "above_signed_int": 2**31,
    "below_signed_int": -(2**31) - 1,
    "a_nested_value": {"txid": ["PARENT"]},
}
NO_ID = {"missing": MISSING, "null": None, "empty_text": ""}
ID_FIELD = pytest.mark.parametrize("field", ["cl_ord_id", "refid"])


def _with_id(book, name, status, field, value):
    """``name``'s row in the ``status`` book (``_row``) with ``field`` shown as ``value`` (``MISSING`` drops it)."""
    row = _row(book, name, status)
    if value is MISSING:
        row.pop(field, None)
    else:
        row[field] = copy.deepcopy(value)
    return row


def _close_that_executed(book, status, refid):
    """A conditional close on the coid's userref: a stop-loss sell without a client ID that executed 0.5."""
    row = _kraken_order("stop-loss", "6.0000", "6.0000", userref=book.ref, refid=copy.deepcopy(refid))
    return {**row, "status": status, "vol_exec": "0.5"}


@USERREF_BOOK
@pytest.mark.parametrize("read", ["send", "settlement"])
@pytest.mark.parametrize("shown", sorted(NOT_TEXT))
@ID_FIELD
def test_an_order_whose_client_id_or_refid_is_not_text_refuses_the_send_and_settles_as_unknown(
    order, home, field, shown, read, bucket
):
    """Alone in either book, an order on the coid's userref that executed 0.5: the field proves nothing.

    Coercion to text would invent an ID, while discarding the value could allow a duplicate send. So the send refuses after reading both lists, and nothing is sent.
    """
    book, send = order
    _alone(book, bucket, "PARENT", _with_id(book, "PARENT", bucket, field, NOT_TEXT[shown]))

    assert _refused(book, send, home, read, UNREAD)
    assert book.requests() == ["OpenOrders", "ClosedOrders"]


@USERREF_BOOK
@pytest.mark.parametrize("read", ["send", "settlement"])
@pytest.mark.parametrize("shown", sorted(NOT_TEXT))
def test_a_close_that_executed_whose_refid_is_not_text_is_never_credited_as_the_coids_order(
    order, home, shown, read, bucket
):
    """A malformed link cannot authorize a resend or credit a conditional close as the parent."""
    book, send = order
    _alone(book, bucket, "CHILD", _close_that_executed(book, bucket, NOT_TEXT[shown]))

    assert _refused(book, send, home, read, UNREAD)
    assert book.requests() == ["OpenOrders", "ClosedOrders"]


@USERREF_BOOK
@pytest.mark.parametrize("read", ["send", "settlement"])
@pytest.mark.parametrize("shown", sorted(NO_ID))
@ID_FIELD
def test_missing_null_or_empty_identity_fields_never_establish_ownership(order, home, field, shown, read, bucket):
    """Absent refid permits an exact match. Absent client ID cannot prove a fill."""
    book, send = order
    row = _with_id(book, "PARENT", bucket, field, NO_ID[shown])
    if field == "refid":
        row["cl_ord_id"] = book.coid
    _alone(book, bucket, "PARENT", row)
    if field == "cl_ord_id":
        if shown == "empty_text":
            assert _refused(book, send, home, read, UNREAD)
            assert book.requests() == ["OpenOrders", "ClosedOrders"]
        elif read == "send":
            assert send().id == "NEW"
            assert book.requests() == ["OpenOrders", "ClosedOrders", "AddOrder"]
        else:
            assert _read(book, send, home, read) == ("unknown", Decimal(0), False)
            assert book.requests() == ["OpenOrders", "ClosedOrders"]
        return

    if read == "send":
        proven = ("PARENT", Decimal("0.5"))
    else:
        proven = ("partial" if bucket == "open" else "filled", Decimal("0.5"), True)
    assert _read(book, send, home, read) == proven
    assert "AddOrder" not in book.requests()


@pytest.mark.parametrize("listing", sorted(AFTER_THE_ROW))
@pytest.mark.parametrize("read", ["send", "settlement"])
@pytest.mark.parametrize("shown", ["false", "an_empty_object", "five"])
@ID_FIELD
def test_the_coids_own_id_listed_after_an_order_whose_client_id_or_refid_is_not_text_wins(
    order, home, field, shown, read, listing
):
    """The lookup reads on past such a row, under another txid, for the coid's own ID, which wins."""
    book, send = order
    opened, closed = AFTER_THE_ROW[listing]

    def listed(names, status):
        return {
            name: _with_id(book, "PARENT", status, field, NOT_TEXT[shown])
            if name == "ROW"
            else _row(book, name, status)
            for name in names
        }

    _twice(book, 0, listed(opened, "open"), listed(closed, "closed"))

    if read == "send":
        proven = ("EXACT", Decimal("0.25"))
    else:
        proven = ("partial" if "EXACT" in opened else "filled", Decimal("0.25"), True)
    assert _read(book, send, home, read) == proven
    assert "AddOrder" not in book.requests()


@USERREF_BOOK
@pytest.mark.parametrize("read", ["send", "settlement"])
@pytest.mark.parametrize("shown", ["false", "zero", "five"])
def test_the_coids_own_id_on_a_row_whose_refid_is_not_text_is_a_row_the_lookup_cannot_read(
    order, home, shown, read, bucket
):
    """As the coid's own order listed without its volume: the send refuses and the settlement is unknown."""
    book, send = order
    _alone(book, bucket, "EXACT", _with_id(book, "EXACT", bucket, "refid", NOT_TEXT[shown]))

    assert _refused(book, send, home, read, UNREAD)
    assert "AddOrder" not in book.requests()


# ---- Both books must agree when a transaction reappears under the exact ID ---------------

BEFORE_THE_COIDS_OWN_ID = {
    "the_same_order_under_another_client_id": ("EXACT", {"cl_ord_id": "other-client", "vol_exec": "0.5"}, TORN),
    "the_same_order_without_a_client_id": ("EXACT", {"cl_ord_id": None, "vol_exec": "0.5"}, TORN),
    "the_same_order_without_a_readable_volume": ("EXACT", {"vol": None}, UNREAD),
    "the_same_order_with_a_trigger_price_that_is_not_a_finite_number": ("EXACT", {"stopprice": "NaN"}, UNREAD),
    "the_same_order_under_the_coids_id": ("EXACT", {"vol_exec": "0.5"}, "closed"),
    "a_legacy_order": ("LEGACY", {}, "closed"),
    "another_clients_order": ("UNRELATED", {"cl_ord_id": "other-client"}, "closed"),
}


@CLOSED_PAGE
@pytest.mark.parametrize("read", ["send", "settlement"])
@pytest.mark.parametrize("before", sorted(BEFORE_THE_COIDS_OWN_ID))
def test_the_coids_own_id_closed_wins_unless_the_same_orders_copy_on_the_book_disagrees_with_it(
    order, home, before, read, offset
):
    """Another order listed on the book first, a legacy order or another client's, never stands in its way.

    The same order on the book under another client ID, or none, or without a volume or trigger price the
    lookup can read, refuses the send and leaves the settlement unknown. For compatible copies the closed
    execution supersedes the open one. Nothing is sent.
    """
    book, send = order
    txid, changes, proven = BEFORE_THE_COIDS_OWN_ID[before]
    _twice(
        book,
        offset,
        {txid: _copy(book, txid, "open", changes)},
        {"EXACT": _copy(book, "EXACT", "closed", {"vol_exec": "1"})},
    )

    if proven in (TORN, UNREAD):
        assert _refused(book, send, home, read, proven)
    else:
        assert _read(book, send, home, read) == (
            ("EXACT", Decimal(1)) if read == "send" else ("filled", Decimal(1), True)
        )
    assert book.offsets == list(range(0, offset + 1, 50))
    assert "AddOrder" not in book.requests()


@CLOSED_PAGE
@pytest.mark.parametrize("read", ["send", "settlement"])
def test_an_order_on_another_userref_whose_copies_disagree_refuses_all_the_same(order, home, read, offset):
    """It reads two ways, so it is not passed over as another userref's order: the send refuses, nothing is sent."""
    book, send = order
    _twice(
        book,
        offset,
        {"PARENT": _copy(book, "PARENT", "open", {"userref": ANOTHER_USERREF, "vol_exec": "0.5"})},
        {"PARENT": _copy(book, "PARENT", "closed", {"userref": ANOTHER_USERREF, "vol_exec": "0.25"})},
    )

    assert _refused(book, send, home, read, TORN)
    assert "AddOrder" not in book.requests()


# ---- two live ticks: a reply without its list changes nothing the arm owns ---------------

ENTRY_REF = coid_userref(K_ENTRY)  # the pack enters on bar 2 of HOLD, under K_ENTRY
DAMAGE = (None, "open", "closed")  # every reply read in full, or the first of that list without its object
UNPROVEN = {**AMBIGUOUS, "only_a_child_that_executed_nothing": (["CHILD"], [[]])}


def _sent_before(name: str, status: str, proven: str | None) -> dict:
    """``name``'s order in the response to the entry client ID query.

    ``CHILD`` is a stop-loss sell, the conditional close of ``PARENT``; the others are buys.
    Only the proven buy carries the exact ID. In ambiguous replies a blank
    ID is malformed, so the reply cannot rule out the entry.
    """
    client = K_ENTRY if name == proven else (None if proven else "")
    if name == "CHILD":
        return order_info(
            vol="0.50000000",
            vol_exec="0.00000000",
            status=status,
            pair=K_PAIR,
            side="sell",
            ordertype="stop-loss",
            userref=ENTRY_REF,
            cl_ord_id=client,
            refid="PARENT",
            stopprice="6.0000",
        )
    return order_info(
        vol="2.00000000",
        vol_exec=EXECUTED[name],
        status=status,
        pair=K_PAIR,
        side="buy",
        ordertype="market",
        cl_ord_id=client,
        userref=ENTRY_REF,
    )


def _listed(entry: str | tuple[str, dict], status: str, proven: str | None) -> tuple[str, dict]:
    """``entry``, a name or a ``(name, changes)`` pair, as its txid and its row in the ``status`` book.

    The txid is the name, so a name listed on the book and among the closed orders is one order.
    """
    name, changes = (entry, {}) if isinstance(entry, str) else entry
    return name, {**_sent_before(name, status, proven), **changes}


class _SentBefore(FakeKrakenTransport):
    """A Kraken account on which an earlier build sent the entry's coid; its orders are ``_sent_before``'s.

    Each order is a name, or a ``(name, changes)`` pair (``_listed``).
    Return the scripted rows even if Kraken ignored the client ID filter. Other
    client queries see their own rows. Damage removes the first requested entry
    list but leaves its count intact. Snapshot queries lag the entry lookup
    for the previously submitted entry only. This exercises the resend path
    even when the filtered lookup finds a previously submitted open buy.
    """

    venue, pair, entry = "kraken", K_PAIR, K_ENTRY

    def __init__(self, opened: list, pages: list[list], damage: str | None, proven: str | None) -> None:
        super().__init__(
            asset_pairs={K_PAIR: {"ordermin": "0.01", "costmin": "0.5", "lot_decimals": 5, "pair_decimals": 4}},
            ticker_last="13",
            balances={"ZUSD": "1000.0000", K_BASE: "100.00000000"},
        )
        self.opened = dict(_listed(entry, "open", proven) for entry in opened)
        self.pages: list[dict] = []
        for number, names in enumerate(pages):
            page = dict(_listed(entry, "closed", proven) for entry in names if entry != FULL)
            others = range(50 - len(page)) if FULL in names else ()
            page.update({f"OTHER-{number}-{i}": self._others(f"other-{number}-{i}") for i in others})
            self.pages.append(page)
        self.prior = {txid for txid, row in self.opened.items() if row.get("cl_ord_id") == K_ENTRY}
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
        assert "userref" not in form
        bucket = "open" if endpoint == "OpenOrders" else "closed"
        if bucket == "open":
            reply = {"error": [], "result": {"open": self._filtered(self.opened, form)}}
        else:
            rows = list(self._filtered(closed, form).items())
            start = int(form.get("ofs", 0))
            listed = rows[start : start + 50]
            reply = {"error": [], "result": {"closed": dict(listed), "count": len(rows)}}
        if form.get("cl_ord_id") == K_ENTRY and self.damage == bucket:
            self.damage = None
            del reply["result"][bucket]
        return reply

    def _filtered(self, rows: dict[str, dict], form: dict[str, str]) -> dict[str, dict]:
        if "cl_ord_id" not in form:
            rows = {txid: row for txid, row in rows.items() if txid not in self.prior}
        elif form["cl_ord_id"] != K_ENTRY:
            rows = {txid: row for txid, row in rows.items() if row.get("cl_ord_id") == form["cl_ord_id"]}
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
    opened, pages, *proven = listing
    account = _SentBefore(opened, pages, damage, proven[0] if proven else None)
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
def test_two_ticks_own_what_the_proven_order_executed_whether_or_not_the_first_client_id_reply_lists_its_orders(
    live, monkeypatch, listing
):
    """Whichever list's first reply lacks its object, the arm owns what the order proven the coid's executed.

    A complete read credits the entry at once. If the first lookup cannot
    prove the entry, the next tick settles it from a complete read.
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


# Orders listed on the book and again closed, as ``_listed`` names them: what the arm owns
# after two ticks, or None where the two copies prove no order the coid's.
TICKED_TWICE = {
    "partly_filled_on_the_book_then_filled": (
        [("PARENT", {"vol_exec": "0.5", "cl_ord_id": K_ENTRY})],
        [[("PARENT", {"vol_exec": "1", "cl_ord_id": K_ENTRY})]],
        Decimal(1),
    ),
    "closed_with_another_client_id": (
        [("PARENT", {"vol_exec": "0.5", "cl_ord_id": K_ENTRY})],
        [[("PARENT", {"vol_exec": "0.25", "cl_ord_id": "other-client"})]],
        None,
    ),
    "closed_without_the_client_id_it_had": (
        [("PARENT", {"vol_exec": "0.5", "cl_ord_id": K_ENTRY})],
        [[("PARENT", {"vol_exec": "1"})]],
        None,
    ),
    "two_closed_orders_with_the_same_client_id": (
        [],
        [[("PARENT", {"cl_ord_id": K_ENTRY}), ("SECOND", {"cl_ord_id": K_ENTRY})]],
        None,
    ),
    "a_close_that_executed_once_closed": (
        ["CHILD"],
        [["PARENT", "UNRELATED", ("CHILD", {"vol_exec": "0.5"})]],
        None,
    ),
}


@pytest.mark.parametrize("listing", sorted(TICKED_TWICE))
def test_two_ticks_on_an_order_listed_on_the_book_and_again_closed_own_the_same_however_the_first_reply_reads(
    live, monkeypatch, listing
):
    """Copies that agree: the arm owns what the closed copy executed, whichever reply lacks its list.

    Copies that disagree, or a close that rests no more: nothing is owned, and the entry stays an
    obligation that holds entries. The entry's coid is never sent again.
    """
    opened, pages, owns = TICKED_TWICE[listing]
    owned = {}
    for damage in DAMAGE:
        home, account = _two_ticks(live, monkeypatch, (opened, pages), damage)
        owned[damage] = _owned(home, account)
        assert account.damage is None, "the reply without its list was read"
        assert account.sent(K_ENTRY) == [], "the entry's coid is never sent again"
        if owns is None:
            obligations = read_obligations(home)
            assert [o.coid for o in obligations.unresolved] == [K_ENTRY]
            assert obligations.blocks_entries(venue="kraken", mode="live")

    assert owned == dict.fromkeys(DAMAGE, owns or Decimal(0))


# A buy with a malformed blank client ID, PARENT, whose userref its row shows as something other
# than a whole number, as ``_listed`` names it: alone on the book, or alone closed.
TICKED_NOT_WHOLE = {
    f"{shown}_{where}": ([entry], [[]]) if where == "on_the_book" else ([], [[entry]])
    for shown, userref in [("not_a_number", "not-a-number"), ("an_object", {"ref": ENTRY_REF})]
    for where in ("on_the_book", "closed")
    for entry in [("PARENT", {"userref": userref})]
}


@pytest.mark.parametrize("listing", sorted(TICKED_NOT_WHOLE))
def test_two_ticks_on_a_row_whose_userref_is_not_a_whole_number_never_send_the_coid_again(live, monkeypatch, listing):
    """Passed over, the row would let the entry's coid be sent a second time: it never is.

    Whichever reply lacks its list, nothing is credited, and the entry stays an obligation that holds
    entries until it is reconciled.
    """
    owned = {}
    for damage in DAMAGE:
        home, account = _two_ticks(live, monkeypatch, TICKED_NOT_WHOLE[listing], damage)
        owned[damage] = _owned(home, account)
        assert account.damage is None, "the reply without its list was read"
        assert account.sent(K_ENTRY) == [], "the entry's coid is never sent again"
        obligations = read_obligations(home)
        assert [o.coid for o in obligations.unresolved] == [K_ENTRY]
        assert obligations.blocks_entries(venue="kraken", mode="live")

    assert owned == dict.fromkeys(DAMAGE, Decimal(0))


# Orders returned for the entry's client ID, as ``_listed`` names them, whose rows
# show a client ID or refid that is not text: alone on the book, or alone closed. The last is
# the entry's conditional close, a sell, which executed in full.
TICKED_NOT_TEXT = {
    "a_false_client_id_closed": ([], [[("PARENT", {"cl_ord_id": False})]]),
    "an_empty_object_as_client_id_on_the_book": ([("PARENT", {"cl_ord_id": {}})], [[]]),
    "a_close_that_executed_whose_refid_is_zero": (
        [],
        [[("CHILD", {"cl_ord_id": K_ENTRY, "refid": 0, "vol_exec": "0.50000000"})]],
    ),
}


@pytest.mark.parametrize("listing", sorted(TICKED_NOT_TEXT))
def test_two_ticks_on_an_order_whose_client_id_or_refid_is_not_text_own_nothing_and_hold_entries(
    live, monkeypatch, listing
):
    """Read as missing, the field would make the order the entry's, and its fill the arm's: it never is.

    Whichever reply lacks its list, nothing is credited or sent again, and the entry stays an obligation
    that holds entries until it is reconciled.
    """
    owned = {}
    for damage in DAMAGE:
        home, account = _two_ticks(live, monkeypatch, TICKED_NOT_TEXT[listing], damage)
        owned[damage] = _owned(home, account)
        assert account.damage is None, "the reply without its list was read"
        assert account.sent(K_ENTRY) == [], "the entry's coid is never sent again"
        obligations = read_obligations(home)
        assert [o.coid for o in obligations.unresolved] == [K_ENTRY]
        assert obligations.blocks_entries(venue="kraken", mode="live")

    assert owned == dict.fromkeys(DAMAGE, Decimal(0))


# A buy with a malformed blank client ID, PARENT, whose row shows a userref outside 32 bits, as
# ``_listed`` names it: alone closed, or alone on the book.
TICKED_OUTSIDE_32_BITS = {
    "the_entrys_plus_2_to_the_31_closed": ([], [[("PARENT", {"userref": 2**31 + ENTRY_REF})]]),
    "twenty_nines_as_text_on_the_book": ([("PARENT", {"userref": "9" * 20})], [[]]),
}


@pytest.mark.parametrize("listing", sorted(TICKED_OUTSIDE_32_BITS))
def test_two_ticks_on_a_row_whose_userref_is_outside_32_bits_never_send_the_coid_again(live, monkeypatch, listing):
    """Passed over as another order's, the row would let the entry's coid be sent a second time: it never is.

    Whichever reply lacks its list, nothing is credited, and the entry stays an obligation that holds
    entries until it is reconciled.
    """
    owned = {}
    for damage in DAMAGE:
        home, account = _two_ticks(live, monkeypatch, TICKED_OUTSIDE_32_BITS[listing], damage)
        owned[damage] = _owned(home, account)
        assert account.damage is None, "the reply without its list was read"
        assert account.sent(K_ENTRY) == [], "the entry's coid is never sent again"
        obligations = read_obligations(home)
        assert [o.coid for o in obligations.unresolved] == [K_ENTRY]
        assert obligations.blocks_entries(venue="kraken", mode="live")

    assert owned == dict.fromkeys(DAMAGE, Decimal(0))


@pytest.mark.parametrize("field", ["before_qty", "after_qty", "pair", "type", "ordertype", "oversized"])
def test_contradictory_other_order_cannot_prove_absence(order, home, field):
    book, send = order
    before = dict(book.match, cl_ord_id="other")
    after = copy.deepcopy(before)
    after.update(status="closed", vol_exec="1")
    if field == "before_qty":
        before["vol"] = "sNaN"
    elif field == "after_qty":
        after["vol"] = "sNaN"
    elif field == "oversized":
        after["vol_exec"] = "3"
    else:
        reverse = "sell" if before["descr"]["type"] == "buy" else "buy"
        after["descr"][field] = {"pair": "ETHUSD", "type": reverse, "ordertype": "limit"}[field]
    _twice(book, 0, {"OTHER": before}, {"OTHER": after})
    assert _refused(book, send, home, "send", TORN)
    assert _refused(book, send, home, "settlement", TORN)
    assert "AddOrder" not in book.requests()


def test_consistent_unrelated_order_closing_between_reads_allows_one_send(order):
    book, send = order
    before = dict(book.match, cl_ord_id="other")
    after = dict(before, status="closed", vol_exec="1")
    _twice(book, 0, {"OTHER": before}, {"OTHER": after})
    assert send().id == "NEW"
    assert book.requests() == ["OpenOrders", "ClosedOrders", "AddOrder"]
