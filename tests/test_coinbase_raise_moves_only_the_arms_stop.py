"""A live Coinbase raise moves only the arm's own stop, and only ever up.

``CoinbaseVenue.raise_linked_stop`` takes the arm's orders (``order_coids``:
its entries and its repaired stops), as Kraken's does, and finds the arm's
stops on the pair as ``own_stops`` finds them for a cancel: by
``client_order_id``, an arm coid (a repaired stop) or one plus ``_stop`` (an
entry's protective stop), read in full from List Orders for the product and
every status that is not final. It sends one Edit Order (``orders/edit``, the
stop's ``order_id`` and the new ``stop_price``) for each stop of the arm's
that:

* is a sell whose status is ``OPEN``;
* has its own trigger below the new price, rounded down to as many decimal
  places as the product's ``quote_increment`` has.

Two such stops get two edits, as Kraken amends each linked stop, lowest
trigger first and then in order of order id, whatever order List Orders lists
them in. Nothing is sent for a stop of the arm's that is not ``OPEN``, a buy,
or one already at or above the new price, and no stop is placed. A stop the
person placed by hand, one another arm left on the pair, or one under the
arm's coid on another product, is never edited, whether it is listed before
the arm's or after it, lower or higher. A read that is not complete, or a row
it cannot read, raises before anything is sent. The first refused edit raises
at once, and no edit is sent for the stops after it. ``raise_stop``, which
names no order of the arm's, reads and sends nothing.

``run.tick`` asks for the raise whenever the lowest sell stop listed on the
pair is below the bar's stop, or none is listed, as it does for Kraken, since
the first stop listed may be the person's. So a lower stop listed first never
moves the arm's stop down, and a higher one never holds back its raise.

The orders ``run._raise_arm_stop`` names are those the arm's journal records
and those of the entry and stop intents the arm committed to the Outbox
(``<home>/ops.sqlite``), whose record names the arm's venue and mode and whose
body names its pack and pair. So a stop the tick repaired still trails when
the process stopped after the Outbox marked it sent and before the tick's
record named it. An exit, a hold, a paper intent, an intent of another pack,
venue or pair, and a row that cannot be read name nothing, and a ledger that
cannot be read leaves the raise to the orders the journal records. Any venue
that tells its stops apart, Kraken's too, is named the same orders.

The account answers as Coinbase documents List Orders, List Accounts, List
Fills and Create Order. Its Edit Order changes the named order's
``stop_price`` in place, keeping its ``order_id`` and ``client_order_id``, and
the adapter reads only ``success`` from the reply; nothing here checks Edit
Order against the live API. The release gate is patched in-process
(``live_capable_release``); ``PAPER_ONLY_RELEASE`` stays True.
"""

from __future__ import annotations

import json
import sqlite3
import urllib.parse
from decimal import Decimal
from pathlib import Path

import pytest
from fakes.fake_coinbase import FakeCoinbaseTransport, RecordedCall, order_record
from fakes.live_grant import write_grant

from krellbot import journal as kb_journal
from krellbot import run
from krellbot.config import ArmedPack, Config, save_config
from krellbot.pack.model import Candle
from krellbot.release_policy import PaperOnlyReleaseError
from krellbot.run.reconcile import OwnershipIdentity
from krellbot.storage.database import OperationalStore
from krellbot.storage.outbox import Outbox
from krellbot.venues.coinbase import CoinbaseVenue

PACK = "coinbase-raised-stop"
VERSION = "1.0.0"
H = 3_600_000
ENTRY_BAR = 2 * H
NOW = 1_700_000_000
PAIR, BASE, QUOTE = "BTC-USD", "BTC", "USD"
QTY = Decimal("0.5")  # what the arm bought, as its journal records it
STOP = "6"  # the arm's stop: half the entry bar's close of 12
THEIRS = Decimal(2)  # the size of each stop someone else rests on BTC

COINBASE_KEY = "organizations/fake-org/apiKeys/fake-coinbase-key-001"
COINBASE_SECRET = "AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQGKiOPddAnxlf1S2y08ul1yymcJvx2UEhvzdIgBtA9vXA=="
EDIT_PATH = "/api/v3/brokerage/orders/edit"
CREATE_PATH = "/api/v3/brokerage/orders"
FINAL = frozenset({"FILLED", "CANCELLED", "EXPIRED", "FAILED"})
NOT_OPEN = ("PENDING", "QUEUED", "CANCEL_QUEUED", "EDIT_QUEUED")
RESTING = ("OPEN", *NOT_OPEN)
LIST_ORDERS_FILTERS = (("product_ids", "product_id"), ("order_status", "status"), ("order_ids", "order_id"))
PRODUCT = {
    "product_id": PAIR,
    "base_increment": "0.00000001",
    "quote_increment": "0.01",
    "base_min_size": "0.00000001",
    "quote_min_size": "1",
    "price": "14",
}


def _coid(intent: str, bar_ts: int, *, pack: str = PACK) -> str:
    return run.coid_for(pack_id=pack, pack_version=VERSION, venue="coinbase", pair=PAIR, bar_ts=bar_ts, intent=intent)


ENTRY_COID = _coid("entry", ENTRY_BAR)
ENTRY_STOP = ENTRY_COID + "_stop"  # the entry's protective stop
REPAIRED = _coid("stop", ENTRY_BAR + H)  # a stop the tick repaired, under its own coid
ANOTHER_ARMS = _coid("entry", ENTRY_BAR, pack="another-pack") + "_stop"  # a stop another arm left on the pair


# ---- the account, as Coinbase documents it ----------------------------------------------------


def _entry_row() -> dict:
    """The arm's entry: a market buy of QTY that executed in full."""
    return order_record(
        client_order_id=ENTRY_COID,
        status="FILLED",
        filled_size=str(QTY),
        base_size=str(QTY),
        product_id=PAIR,
        side="BUY",
    )


def _stop_row(
    client_order_id: str,
    stop: str,
    *,
    size: Decimal = QTY,
    status: str = "OPEN",
    product_id: str = PAIR,
    order_id: str | None = None,
) -> dict:
    """A stop-limit GTC sell; ``order_id`` defaults to ``order-<client_order_id>``."""
    row = order_record(
        client_order_id=client_order_id,
        status=status,
        filled_size="0",
        base_size=str(size),
        product_id=product_id,
        side="SELL",
        stop_price=stop,
    )
    if order_id is not None:
        row["order_id"] = order_id
    return row


def _arms_stop(arm_stop: str, stop: str = STOP, **fields) -> dict:
    """The arm's stop: the entry's protective stop, or one the tick repaired."""
    return _stop_row(ENTRY_STOP if arm_stop == "entry" else REPAIRED, stop, **fields)


def _their_stops() -> list[dict]:
    """Stops on the pair that are not the arm's, and the arm's entry coid on another product."""
    return [
        _stop_row("my-own-stop", "5", size=THEIRS),
        _stop_row("", "5.5", size=THEIRS, order_id="order-hand-untagged"),
        _stop_row("someone_stop", "4", size=THEIRS),
        _stop_row(ANOTHER_ARMS, "4.5", size=THEIRS),
        _stop_row(ENTRY_STOP, "3", size=Decimal(1), product_id="ETH-USD", order_id="order-eth-stop"),
    ]


class _Account(FakeCoinbaseTransport):
    """A Coinbase account whose orders and balances answer as documented.

    List Orders applies the ``product_ids``, ``order_status`` and ``order_ids``
    filters and answers one page; with ``product_filter`` False it answers
    every product's rows, and with ``stop_list`` set, a read filtered by
    product and status answers that instead. List Accounts answers each
    currency's ``available_balance`` and ``hold``: a working sell holds the
    base it has left to sell, and the account holds nothing else. List Fills
    lists none. Create Order of a stop-limit GTC sell rests it as an OPEN row
    whose ``order_id`` is ``order-<client_order_id>`` and answers that id in
    ``success_response``. Edit Order moves the named order's ``stop_price``
    in place, keeping its ``order_id`` and ``client_order_id``, and answers
    ``success`` true; it answers ``success`` false for an order it does not
    list, one that is final, one whose order id is in ``refused_ids``, or any
    order while ``refuse_edits`` is set. Every other POST is recorded and
    answered as the shared fake answers it; the tests here expect none.
    """

    def __init__(self, rows: list[dict]) -> None:
        super().__init__(product=dict(PRODUCT))
        self.rows = [json.loads(json.dumps(row)) for row in rows]
        self.totals = {QUOTE: Decimal(1000), BASE: self.held(BASE)}
        self.refuse_edits = False
        self.refused_ids: set[str] = set()
        self.product_filter = True
        self.stop_list: dict | None = None

    def cancel_rows(self) -> list[dict]:
        return self.rows

    def held(self, currency: str) -> Decimal:
        """What working sells of ``currency`` have left to sell."""
        held = Decimal(0)
        for row in self.rows:
            if row["side"] != "SELL" or row["status"] in FINAL or row["product_id"].partition("-")[0] != currency:
                continue
            for box in row.get("order_configuration", {}).values():
                try:
                    held += Decimal(box["base_size"]) - Decimal(row.get("filled_size") or "0")
                except ArithmeticError:
                    continue  # a size this fake cannot read: it holds nothing for that row
        return held

    def get(self, url: str, headers: dict[str, str]) -> dict:
        if "/brokerage/accounts" in url:
            self.calls.append(RecordedCall(method="GET", url=url, headers=dict(headers)))
            return {
                "accounts": [
                    {
                        "currency": currency,
                        "available_balance": {"value": str(total - self.held(currency)), "currency": currency},
                        "hold": {"value": str(self.held(currency)), "currency": currency},
                    }
                    for currency, total in sorted(self.totals.items())
                ],
                "has_next": False,
                "cursor": "",
            }
        if "orders/historical/batch" in url:
            self.calls.append(RecordedCall(method="GET", url=url, headers=dict(headers)))
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
            if self.stop_list is not None and "product_ids" in query and "order_status" in query:
                return json.loads(json.dumps(self.stop_list))
            filters = [
                (n, f) for n, f in LIST_ORDERS_FILTERS if n in query and (self.product_filter or n != "product_ids")
            ]
            rows = [json.loads(json.dumps(row)) for row in self.rows if all(row.get(f) in query[n] for n, f in filters)]
            return {"orders": rows, "has_next": False, "cursor": ""}
        if "orders/historical/fills" in url:
            self.calls.append(RecordedCall(method="GET", url=url, headers=dict(headers)))
            return {"fills": [], "cursor": ""}
        return super().get(url, headers)

    def post(self, url: str, body: dict, headers: dict[str, str]) -> dict:
        stop = body.get("order_configuration", {}).get("stop_limit_stop_limit_gtc")
        if urllib.parse.urlsplit(url).path == CREATE_PATH and stop is not None:
            self.calls.append(
                RecordedCall(method="POST", url=url, headers=dict(headers), body=json.loads(json.dumps(body)))
            )
            row = _stop_row(
                body["client_order_id"],
                stop["stop_price"],
                size=Decimal(stop["base_size"]),
                product_id=body["product_id"],
            )
            row["order_configuration"]["stop_limit_stop_limit_gtc"]["limit_price"] = stop["limit_price"]
            self.rows.append(row)
            return {"success": True, "success_response": {"order_id": row["order_id"], "product_id": row["product_id"]}}
        if not url.endswith(EDIT_PATH):
            return super().post(url, body, headers)
        self.calls.append(
            RecordedCall(method="POST", url=url, headers=dict(headers), body=json.loads(json.dumps(body)))
        )
        row = next((r for r in self.rows if r["order_id"] == body.get("order_id")), None)
        box = (row or {}).get("order_configuration", {}).get("stop_limit_stop_limit_gtc")
        refused = self.refuse_edits or body.get("order_id") in self.refused_ids
        if refused or row is None or row["status"] in FINAL or box is None:
            return {"success": False}
        box["stop_price"] = body["stop_price"]
        return {"success": True}

    def posts(self) -> list[str]:
        """The path of every POST, in order."""
        return [urllib.parse.urlsplit(c.url).path for c in self.calls if c.method == "POST"]

    def edits(self) -> list[dict]:
        """The body of every Edit Order, in order."""
        return [c.body for c in self.calls if c.method == "POST" and c.url.endswith(EDIT_PATH)]

    def stops(self) -> dict[str, str]:
        """Each stop row's trigger, by order id."""
        return {
            row["order_id"]: row["order_configuration"]["stop_limit_stop_limit_gtc"]["stop_price"]
            for row in self.rows
            if "stop_limit_stop_limit_gtc" in row.get("order_configuration", {})
        }


def _venue(account: _Account) -> CoinbaseVenue:
    return CoinbaseVenue(
        COINBASE_KEY, COINBASE_SECRET, account, product_id=PAIR, now_fn=lambda: NOW, nonce_fn=lambda: "aa" * 16
    )


def _raise(account: _Account, new_stop: str, *, own: frozenset[str] = frozenset({ENTRY_COID, REPAIRED})) -> None:
    _venue(account).raise_linked_stop(PAIR, Decimal(new_stop), order_coids=own)


ARM_STOPS = pytest.mark.parametrize("arm_stop", ["entry", "repaired"])
LISTED = pytest.mark.parametrize("listed", ["before", "after"])


def _rows(arms: list[dict], listed: str = "after") -> list[dict]:
    """The arm's entry and ``arms``, with the other stops listed before or after them."""
    return [_entry_row(), *_their_stops(), *arms] if listed == "before" else [_entry_row(), *arms, *_their_stops()]


# ---- the adapter --------------------------------------------------------------------------------


@ARM_STOPS
@LISTED
@pytest.mark.usefixtures("live_capable_release")
def test_a_raise_edits_only_the_arms_stop_by_its_order_id(arm_stop, listed):
    account = _Account(_rows([_arms_stop(arm_stop)], listed))
    before = account.stops()
    arms_id = _arms_stop(arm_stop)["order_id"]  # the BTC-USD row; the ETH-USD row has its own order id

    _raise(account, "7.009")

    assert account.edits() == [{"order_id": arms_id, "stop_price": "7.00"}], "quantized down, no other field"
    assert account.posts() == [EDIT_PATH], "nothing is placed or cancelled"
    assert account.stops() == {**before, arms_id: "7.00"}, "every other stop stays where it was"


@pytest.mark.usefixtures("live_capable_release")
def test_the_raise_finds_the_arms_stop_only_through_the_coids_it_is_given():
    account = _Account(_rows([_arms_stop("entry")]))
    before = account.stops()

    _raise(account, "7", own=frozenset({REPAIRED, _coid("entry", ENTRY_BAR + H)}))

    assert account.posts() == [], "no stop rests under these coids"
    assert account.stops() == before


@pytest.mark.usefixtures("live_capable_release")
def test_another_arms_raise_moves_only_that_arms_stop():
    account = _Account(_rows([_arms_stop("entry")]))
    before = account.stops()

    _raise(account, "7", own=frozenset({_coid("entry", ENTRY_BAR, pack="another-pack")}))

    assert account.edits() == [{"order_id": f"order-{ANOTHER_ARMS}", "stop_price": "7.00"}]
    assert account.stops() == {**before, f"order-{ANOTHER_ARMS}": "7.00"}, "this arm's stop stays at 6"


@pytest.mark.parametrize("new_stop", ["5.6", "6", "6.009"])
@LISTED
@pytest.mark.usefixtures("live_capable_release")
def test_the_arms_stop_is_never_lowered_or_edited_to_its_own_price(new_stop, listed):
    account = _Account(_rows([_arms_stop("entry")], listed))
    before = account.stops()

    _raise(account, new_stop)

    assert account.posts() == []
    assert account.stops() == before


@pytest.mark.parametrize("new_stop", ["5.6", "6"])
@pytest.mark.usefixtures("live_capable_release")
def test_a_raise_that_is_not_due_reads_only_the_order_list(new_stop):
    account = _Account(_rows([_arms_stop("entry")], "before"))

    _raise(account, new_stop)

    assert [urllib.parse.urlsplit(c.url).path for c in account.calls] == [
        "/api/v3/brokerage/orders/historical/batch"
    ], "no account, fill or product read, and nothing sent"


@pytest.mark.parametrize(
    "arms",
    [
        pytest.param([], id="none"),
        pytest.param([_arms_stop("entry", status="FILLED")], id="filled"),
        pytest.param([_arms_stop("entry", status="CANCELLED")], id="cancelled"),
        pytest.param([_arms_stop("entry", status="EXPIRED")], id="expired"),
    ],
)
@pytest.mark.usefixtures("live_capable_release")
def test_nothing_is_sent_while_no_stop_of_the_arms_rests_on_the_pair(arms):
    account = _Account(_rows(arms))
    before = account.stops()

    _raise(account, "7")

    assert account.posts() == [], "no stop is edited, and none is placed"
    assert account.stops() == before


TWO_OF_THE_ARMS = pytest.mark.parametrize("listed", ["entry-first", "repaired-first"])


def _two_of_the_arms(entry: str, repaired: str, listed: str, **repaired_fields) -> list[dict]:
    """The entry's stop and a repaired stop, listed in either order, among the stops that are not the arm's."""
    arms = [_arms_stop("entry", entry), _arms_stop("repaired", repaired, **repaired_fields)]
    return _rows(arms if listed == "entry-first" else arms[::-1])


@TWO_OF_THE_ARMS
@pytest.mark.usefixtures("live_capable_release")
def test_each_of_the_arms_stops_below_the_price_is_raised_lowest_first(listed):
    account = _Account(_two_of_the_arms("6", "5", listed))
    before = account.stops()

    _raise(account, "7")

    assert account.edits() == [
        {"order_id": f"order-{REPAIRED}", "stop_price": "7.00"},
        {"order_id": f"order-{ENTRY_STOP}", "stop_price": "7.00"},
    ], "lowest trigger first, whatever order List Orders lists them in"
    assert account.stops() == {**before, f"order-{REPAIRED}": "7.00", f"order-{ENTRY_STOP}": "7.00"}, (
        "the person's stops and the other arm's, all below 7 too, stay where they were"
    )


@TWO_OF_THE_ARMS
@pytest.mark.usefixtures("live_capable_release")
def test_the_arms_stops_at_one_trigger_are_raised_in_order_of_order_id(listed):
    assert f"order-{ENTRY_STOP}" < f"order-{REPAIRED}", "the order ids these coids give"
    account = _Account(_two_of_the_arms("6", "6", listed))

    _raise(account, "7")

    assert [edit["order_id"] for edit in account.edits()] == [f"order-{ENTRY_STOP}", f"order-{REPAIRED}"]


@pytest.mark.parametrize("other", ["7", "7.004", "8"], ids=["at-the-price", "at-it-once-quantized", "above-it"])
@pytest.mark.usefixtures("live_capable_release")
def test_a_stop_of_the_arms_already_at_or_above_the_price_stays_where_it_is(other):
    account = _Account(_two_of_the_arms("6", other, "repaired-first"))
    before = account.stops()

    _raise(account, "7.009")  # 7.00 once quantized

    assert account.edits() == [{"order_id": f"order-{ENTRY_STOP}", "stop_price": "7.00"}]
    assert account.stops() == {**before, f"order-{ENTRY_STOP}": "7.00"}, f"the repaired stop stays at {other}"


@pytest.mark.parametrize("status", NOT_OPEN)
@pytest.mark.usefixtures("live_capable_release")
def test_only_the_arms_open_stops_are_raised(status):
    account = _Account(_two_of_the_arms("6", "5", "repaired-first", status=status))
    before = account.stops()

    _raise(account, "7")

    assert account.edits() == [{"order_id": f"order-{ENTRY_STOP}", "stop_price": "7.00"}]
    assert account.stops() == {**before, f"order-{ENTRY_STOP}": "7.00"}


@TWO_OF_THE_ARMS
@pytest.mark.usefixtures("live_capable_release")
def test_a_refused_edit_raises_at_once_and_nothing_is_sent_for_the_stops_after_it(listed):
    account = _Account(_two_of_the_arms("6", "5", listed))
    account.refused_ids = {f"order-{REPAIRED}"}  # the lowest stop's edit, which goes first
    before = account.stops()

    with pytest.raises(RuntimeError):
        _raise(account, "7")

    assert account.edits() == [{"order_id": f"order-{REPAIRED}", "stop_price": "7.00"}], "one request, then none"
    assert account.stops() == before


@pytest.mark.usefixtures("live_capable_release")
def test_a_refused_edit_after_one_that_went_through_raises_and_the_first_stays_raised():
    account = _Account(_two_of_the_arms("6", "5", "entry-first"))
    account.refused_ids = {f"order-{ENTRY_STOP}"}
    before = account.stops()

    with pytest.raises(RuntimeError):
        _raise(account, "7")

    assert [edit["order_id"] for edit in account.edits()] == [f"order-{REPAIRED}", f"order-{ENTRY_STOP}"]
    assert account.stops() == {**before, f"order-{REPAIRED}": "7.00"}


@pytest.mark.usefixtures("live_capable_release")
def test_a_stop_under_the_arms_coid_on_another_product_is_never_edited():
    account = _Account(_rows([_arms_stop("entry")]))
    account.product_filter = False  # List Orders also answers the ETH-USD stop under the arm's coid, at 3
    before = account.stops()

    _raise(account, "7")

    assert account.edits() == [{"order_id": f"order-{ENTRY_STOP}", "stop_price": "7.00"}]
    assert account.stops() == {**before, f"order-{ENTRY_STOP}": "7.00"}, "the ETH-USD stop stays at 3"


@pytest.mark.usefixtures("live_capable_release")
def test_a_status_listed_in_lower_case_reads_as_the_documented_one():
    row = _arms_stop("entry") | {"status": "open"}
    account = _Account([_entry_row(), row])
    account.stop_list = {"orders": [row], "has_next": False, "cursor": ""}  # past the fake's own status filter

    _raise(account, "7")

    assert account.edits() == [{"order_id": f"order-{ENTRY_STOP}", "stop_price": "7.00"}]


@pytest.mark.parametrize("status", NOT_OPEN)
@pytest.mark.usefixtures("live_capable_release")
def test_nothing_is_sent_while_the_arms_stop_is_not_open(status):
    account = _Account(_rows([_arms_stop("entry", status=status)]))

    _raise(account, "7")

    assert account.posts() == []
    assert account.stops()[f"order-{ENTRY_STOP}"] == STOP


@pytest.mark.usefixtures("live_capable_release")
def test_an_arms_buy_stop_is_never_raised():
    account = _Account(_rows([_arms_stop("entry") | {"side": "BUY"}]))

    _raise(account, "7")

    assert account.posts() == []


def _arms_without_order_id(row: dict) -> dict:
    return {**row, "order_id": ""}


def _arms_trigger(text: str):
    def shape(row: dict) -> dict:
        row = json.loads(json.dumps(row))
        row["order_configuration"]["stop_limit_stop_limit_gtc"]["stop_price"] = text
        return row

    return shape


def _arms_without_configuration(row: dict) -> dict:
    return {key: value for key, value in row.items() if key != "order_configuration"}


UNREADABLE_ARMS_ROWS = {
    "no_order_id": _arms_without_order_id,
    "blank_trigger": _arms_trigger(""),
    "trigger_not_a_number": _arms_trigger("six"),
    "trigger_nan": _arms_trigger("NaN"),
    "trigger_infinite": _arms_trigger("Infinity"),
    "no_configuration": _arms_without_configuration,
}


@pytest.mark.parametrize("shape", sorted(UNREADABLE_ARMS_ROWS))
@pytest.mark.usefixtures("live_capable_release")
def test_a_stop_of_the_arms_that_cannot_be_read_raises_and_sends_nothing(shape):
    account = _Account(_rows([UNREADABLE_ARMS_ROWS[shape](_arms_stop("entry"))]))

    with pytest.raises(RuntimeError):
        _raise(account, "7")

    assert account.posts() == []


@pytest.mark.usefixtures("live_capable_release")
def test_a_resting_row_of_someone_elses_that_cannot_be_read_raises_and_sends_nothing():
    unreadable = _stop_row("my-own-stop", "5", size=THEIRS)
    unreadable["order_configuration"]["stop_limit_stop_limit_gtc"]["base_size"] = "two"
    del unreadable["filled_size"]
    account = _Account([_entry_row(), _arms_stop("entry"), unreadable])

    with pytest.raises(RuntimeError):
        _raise(account, "7")

    assert account.posts() == []


@pytest.mark.parametrize(
    "reply",
    [
        pytest.param({"orders": [], "has_next": True, "cursor": "next-page"}, id="more_pages"),
        pytest.param({"orders": [], "has_next": True}, id="no_cursor"),
        pytest.param({"orders": {"rows": []}, "has_next": False}, id="malformed"),
        pytest.param({"orders": []}, id="has_next_missing"),
    ],
)
@pytest.mark.usefixtures("live_capable_release")
def test_an_incomplete_order_list_raises_and_sends_nothing(reply):
    account = _Account(_rows([_arms_stop("entry")]))
    account.stop_list = reply

    with pytest.raises(RuntimeError):
        _raise(account, "7")

    assert account.posts() == []


@pytest.mark.usefixtures("live_capable_release")
def test_the_raise_reads_the_pairs_orders_in_every_resting_status():
    account = _Account(_rows([_arms_stop("entry")]))

    _raise(account, "7")

    [read] = [c for c in account.calls if c.method == "GET" and "orders/historical/batch" in c.url]
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(read.url).query)
    assert query["product_ids"] == [PAIR]
    assert sorted(query["order_status"]) == sorted(RESTING)


@pytest.mark.usefixtures("live_capable_release")
def test_a_refused_edit_raises_after_its_one_request():
    account = _Account(_rows([_arms_stop("entry")]))
    account.refuse_edits = True

    with pytest.raises(RuntimeError):
        _raise(account, "7")

    assert account.posts() == [EDIT_PATH]
    assert account.stops()[f"order-{ENTRY_STOP}"] == STOP


@pytest.mark.parametrize("new_stop", ["NaN", "Infinity", "-Infinity"])
@pytest.mark.usefixtures("live_capable_release")
def test_a_raise_to_a_price_that_is_not_finite_reads_and_sends_nothing(new_stop):
    account = _Account(_rows([_arms_stop("entry")]))

    with pytest.raises(ValueError):
        _raise(account, new_stop)

    assert account.calls == []


@pytest.mark.parametrize("own", [frozenset(), frozenset({""})])
@pytest.mark.usefixtures("live_capable_release")
def test_a_raise_that_names_no_order_of_the_arms_reads_and_sends_nothing(own):
    account = _Account(_rows([_arms_stop("entry")]))

    _venue(account).raise_stop(PAIR, Decimal(7))
    _raise(account, "7", own=own)

    assert account.calls == []
    assert account.stops()[f"order-{ENTRY_STOP}"] == STOP


@pytest.mark.parametrize("method", ["raise_stop", "raise_linked_stop"])
def test_the_paper_only_release_refuses_a_raise_before_any_call(method):
    account = _Account(_rows([_arms_stop("entry")]))
    venue = _venue(account)

    with pytest.raises(PaperOnlyReleaseError):
        if method == "raise_stop":
            venue.raise_stop(PAIR, Decimal(7))
        else:
            venue.raise_linked_stop(PAIR, Decimal(7), order_coids={ENTRY_COID})

    assert account.calls == []


# ---- a live arm through the tick ------------------------------------------------------------

# The entry is true on every bar after the first, so each bar asks for a stop at half its close.
FOLLOWS_THE_CLOSE = {
    "indicators": {"anchor": {"fn": "sma", "src": "close", "len": 2}},
    "entry": {"all": [["close", ">", 0], ["anchor", ">", 0]]},
    "exit": ["close", "<=", 0],
    "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 50}},
}


def _candle(i: int, close: str) -> Candle:
    c = Decimal(close)
    return Candle(ts_ms=i * H, open=c, high=c + 1, low=c - 1, close=c, volume=Decimal(100))


@pytest.fixture
def arm(home, monkeypatch, live_capable_release) -> Path:
    """A live BTC-USD arm whose journal records the entry of QTY on ENTRY_BAR (close 12, stop 6)."""
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    body = {
        "schema_version": 1,
        "id": PACK,
        "version": VERSION,
        "label": "Coinbase raised stop",
        "author": "krellbot tests",
        "timeframe": "1h",
        **FOLLOWS_THE_CLOSE,
        "markets": [{"venue": "coinbase", "pair": PAIR}],
    }
    path = home / "packs" / f"{PACK}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body), encoding="utf-8")
    armed = ArmedPack(
        pack_path=str(path),
        pack_sha256="0" * 64,
        pack_id=PACK,
        pack_version=VERSION,
        venue="coinbase",
        pair=PAIR,
        cap=Decimal(100),
        stop=Decimal(5),
        mode="live",
        starting_cash=Decimal(1000),
        requires_license=False,
        armed_at_ts=1,
    )
    save_config(home, Config(armed=[armed]))
    write_grant(home, venue="coinbase", pair=PAIR)
    kb_journal.append(
        {
            "ts": 2,
            "kind": "tick",
            "venue": "coinbase",
            "pack": PACK,
            "bar_ts": ENTRY_BAR,
            "detail": {
                "pair": PAIR,
                "mode": "live",
                "reason": "entry",
                "entry_qty": str(QTY),
                "exit_qty": "0",
                "stop_qty": "0",
                "entry_coid": ENTRY_COID,
            },
        }
    )
    return home


def _tick(home: Path, account: _Account, close: str, *, bar: int = 3) -> None:
    """Tick on bar ``bar`` (the one after the entry's by default), whose close is ``close``.

    The pack's stop for that bar is half of ``close``; every bar before it closes at 12.
    """
    bars = [_candle(i, c) for i, c in enumerate(("12",) * bar + (close,))]
    rc = run.tick(
        venue="coinbase",
        venue_obj=_venue(account),
        reader=lambda _venue, _pair: bars,
        home=home,
        clock=lambda: NOW + 60,
    )
    assert rc == 0


def _owned_after(home: Path) -> Decimal:
    [record] = [
        r
        for r in kb_journal.read_records_lenient(home)
        if r.get("kind") == "tick"
        and r.get("pack") == PACK
        and r.get("bar_ts") == 3 * H
        and "resolved_coid" not in r["detail"]
    ]
    return Decimal(record["detail"]["owned_qty_after"])


@LISTED
def test_the_tick_raises_only_the_arms_stop(arm, listed):
    account = _Account(_rows([_arms_stop("entry")], listed))
    before = account.stops()

    _tick(arm, account, "14")  # the pack's stop for this bar is 7

    assert account.edits() == [{"order_id": f"order-{ENTRY_STOP}", "stop_price": "7.00"}]
    assert account.posts() == [EDIT_PATH]
    assert account.stops() == {**before, f"order-{ENTRY_STOP}": "7.00"}
    assert _owned_after(arm) == QTY


@pytest.mark.parametrize("lower", ["my-own-stop", ANOTHER_ARMS], ids=["the-persons", "another-arms"])
def test_a_lower_stop_listed_first_never_moves_the_arms_stop_down(arm, lower):
    account = _Account([_entry_row(), _stop_row(lower, "5", size=THEIRS), _arms_stop("entry")])

    _tick(arm, account, "11.2")  # the pack's stop for this bar is 5.6: above theirs, below the arm's

    assert account.posts() == []
    assert account.stops() == {f"order-{lower}": "5", f"order-{ENTRY_STOP}": STOP}


def test_a_higher_stop_listed_first_does_not_hold_back_the_arms_raise(arm):
    account = _Account([_entry_row(), _stop_row("my-own-stop", "9", size=THEIRS), _arms_stop("entry")])

    _tick(arm, account, "14")  # the pack's stop for this bar is 7: below theirs, above the arm's

    assert account.edits() == [{"order_id": f"order-{ENTRY_STOP}", "stop_price": "7.00"}]
    assert account.stops() == {"order-my-own-stop": "9", f"order-{ENTRY_STOP}": "7.00"}


def _journal_repair(home: Path) -> None:
    """The record the tick writes on bar 3H once it has put the arm's missing stop back, as REPAIRED."""
    kb_journal.append(
        {
            "ts": 3,
            "kind": "tick",
            "venue": "coinbase",
            "pack": PACK,
            "bar_ts": ENTRY_BAR + H,
            "detail": {
                "pair": PAIR,
                "mode": "live",
                "reason": "entry",
                "entry_qty": "0",
                "exit_qty": "0",
                "stop_qty": "0",
                "owned_qty_after": str(QTY),
                "entry_coid": REPAIRED,
                "no_double_order": True,
            },
        }
    )


def test_the_tick_raises_each_stop_of_the_arms_its_journal_names(arm):
    _journal_repair(arm)
    account = _Account(
        [_entry_row(), _arms_stop("entry"), _arms_stop("repaired"), _stop_row("my-own-stop", "5", size=THEIRS)]
    )
    before = account.stops()

    _tick(arm, account, "14", bar=4)  # bar 4H: the pack's stop for it is 7

    assert account.edits() == [
        {"order_id": f"order-{ENTRY_STOP}", "stop_price": "7.00"},
        {"order_id": f"order-{REPAIRED}", "stop_price": "7.00"},
    ], "both at 6, so in order of order id"
    assert account.stops() == {**before, f"order-{ENTRY_STOP}": "7.00", f"order-{REPAIRED}": "7.00"}


def test_the_tick_sends_nothing_while_the_arms_stop_already_rests_at_the_bars_stop(arm):
    account = _Account([_entry_row(), _stop_row("my-own-stop", "5", size=THEIRS), _arms_stop("entry")])

    _tick(arm, account, "12")  # the pack's stop for this bar is 6, where the arm's already rests

    assert account.posts() == []


def test_a_refused_edit_leaves_the_arms_stop_where_it_was_and_the_tick_carries_on(arm):
    account = _Account(_rows([_arms_stop("entry")]))
    account.refuse_edits = True

    _tick(arm, account, "14")

    assert account.posts() == [EDIT_PATH], "one edit, and nothing placed or cancelled after it"
    assert account.stops()[f"order-{ENTRY_STOP}"] == STOP
    assert _owned_after(arm) == QTY


# ---- the orders the arm committed ------------------------------------------------------------

IDENTITY = OwnershipIdentity(pack_id=PACK, venue="coinbase", pair=PAIR, mode="live")
LATER_ENTRY = _coid("entry", ENTRY_BAR + 2 * H)  # an entry of a later bar whose record the journal does not have
DROP = object()  # a field left out


def _without_dropped(fields: dict) -> dict:
    return {key: value for key, value in fields.items() if value is not DROP}


def _intent(kind: str = "stop", **fields) -> str:
    """An intent's body as ``run._dispatch_place`` commits it: the order, then the arm's pack, version and bar."""
    body = {
        "kind": kind,
        "qty": str(QTY),
        "stop": STOP,
        "pair": PAIR,
        "pack_id": PACK,
        "pack_version": VERSION,
        "bar_ts": ENTRY_BAR + H,
        **fields,
    }
    return json.dumps(_without_dropped(body), separators=(",", ":"), sort_keys=True)


def _commit(
    home: Path,
    coid: str,
    body: str,
    *,
    mode: str | None = "live",
    venue: str | None = "coinbase",
    reply: bool = True,
) -> None:
    """Commit ``body`` under ``coid`` through the Outbox, as ``run._dispatch_place`` does.

    The send reaches no venue. With ``reply`` False its reply is lost: the intent stays
    committed and is never marked sent.
    """

    def send(_coid: str, _body: str) -> None:
        if not reply:
            raise OSError("the reply was lost")

    outbox = Outbox(OperationalStore(home / "ops.sqlite"))
    if reply:
        assert outbox.dispatch(coid, body, send, mode=mode, venue=venue) == "sent"
    else:
        with pytest.raises(OSError):
            outbox.dispatch(coid, body, send, mode=mode, venue=venue)


def _write_row(home: Path, payload: str, *, kind: str = "outbox") -> None:
    """A ledger row as it stands, whether anything can read it or not."""
    with OperationalStore(home / "ops.sqlite").transaction() as conn:
        conn.execute("INSERT INTO ledger (kind, payload) VALUES (?, ?)", (kind, payload))


def _record(**fields) -> str:
    """REPAIRED's record as the Outbox writes it once sent, with ``fields`` in place of its own."""
    record = {"coid": REPAIRED, "body": _intent(), "sent": True, "mode": "live", "venue": "coinbase", **fields}
    return json.dumps(_without_dropped(record))


def _outbox_records(home: Path) -> list[dict]:
    return [
        json.loads(payload)
        for _id, kind, payload in OperationalStore(home / "ops.sqlite").read_ledger()
        if kind == "outbox"
    ]


def _raise_arm(home: Path, venue, new_stop: str = "7") -> None:
    """The raise ``run.tick`` asks for, for the arm, on its own."""
    run._raise_arm_stop(venue, home, IDENTITY, PAIR, Decimal(new_stop))


def _the_arms_two_stops() -> _Account:
    """The entry's stop, which the arm's journal names, and REPAIRED, which it does not: both at 6."""
    return _Account([_entry_row(), _arms_stop("entry"), _arms_stop("repaired")])


class _LinkedVenue:
    """A venue that tells the arm's stops apart, as Kraken's and Coinbase's do: it keeps the orders each raise names."""

    def __init__(self) -> None:
        self.named: list[frozenset[str]] = []

    def raise_linked_stop(self, pair: str, new_stop: Decimal, *, order_coids) -> None:
        assert (pair, new_stop) == (PAIR, Decimal(7))
        self.named.append(frozenset(order_coids))


class _UnlinkedVenue:
    """A venue that cannot tell the arm's stops apart, as the paper venue cannot: it only has ``raise_stop``."""

    def __init__(self) -> None:
        self.raised: list[tuple[str, Decimal]] = []

    def raise_stop(self, pair: str, new_stop: Decimal) -> None:
        self.raised.append((pair, new_stop))


class _ProcessStopped(BaseException):
    """The process stops here: nothing after this point of the tick runs."""


@pytest.mark.parametrize(
    ("bar", "close", "raised"),
    [(3, "14", "7.00"), (4, "16", "8.00")],
    ids=["its-bar-again", "the-next-bar"],
)
def test_a_repaired_stop_whose_record_was_lost_still_trails(arm, monkeypatch, bar, close, raised):
    account = _Account([_entry_row(), _arms_stop("entry", status="CANCELLED")])
    account.totals[BASE] = QTY  # with the arm's stop gone, its base is free

    def stopped(*_args, **_kwargs) -> None:
        raise _ProcessStopped

    with monkeypatch.context() as crash:
        crash.setattr(run, "_record_tick", stopped)
        with pytest.raises(_ProcessStopped):
            _tick(arm, account, "12")  # bar 3H: no stop rests, so the tick rests REPAIRED at 6, then stops

    [repaired] = [record for record in _outbox_records(arm) if record["coid"] == REPAIRED]
    assert repaired["sent"] is True, "the Outbox committed the stop, sent it and marked it sent"
    journaled = {r["detail"].get("entry_coid") for r in kb_journal.read_records_lenient(arm) if r.get("kind") == "tick"}
    assert journaled == {ENTRY_COID}, "no record names the stop"
    assert account.stops()[f"order-{REPAIRED}"] == "6.00"

    # Bar 3H runs again, as no record of it was written, or bar 4H runs; the pack's stop is half of ``close``.
    _tick(arm, account, close, bar=bar)

    assert account.edits() == [{"order_id": f"order-{REPAIRED}", "stop_price": raised}]
    assert account.posts() == [CREATE_PATH, EDIT_PATH]
    assert account.stops()[f"order-{REPAIRED}"] == raised


@pytest.mark.parametrize("reply", [True, False], ids=["sent", "reply-lost"])
def test_a_stop_only_its_committed_intent_names_is_raised(arm, reply):
    _commit(arm, REPAIRED, _intent(), reply=reply)
    account = _the_arms_two_stops()

    _raise_arm(arm, _venue(account))

    assert account.stops() == {f"order-{ENTRY_STOP}": "7.00", f"order-{REPAIRED}": "7.00"}


def test_the_stop_of_an_entry_only_its_committed_intent_names_is_raised(arm):
    _commit(arm, LATER_ENTRY, _intent("entry", bar_ts=ENTRY_BAR + 2 * H))
    account = _Account(
        [_entry_row(), _stop_row(LATER_ENTRY + "_stop", STOP), _stop_row("my-own-stop", "5", size=THEIRS)]
    )

    _raise_arm(arm, _venue(account))

    assert account.edits() == [{"order_id": f"order-{LATER_ENTRY}_stop", "stop_price": "7.00"}]


def test_a_committed_intent_no_order_carries_moves_nothing_else(arm):
    _commit(arm, REPAIRED, _intent(), reply=False)  # its send never reached the venue
    account = _Account([_entry_row(), _arms_stop("entry"), _stop_row("my-own-stop", "5", size=THEIRS)])

    _raise_arm(arm, _venue(account))

    assert account.edits() == [{"order_id": f"order-{ENTRY_STOP}", "stop_price": "7.00"}]
    assert account.stops()["order-my-own-stop"] == "5"


# Each is committed under REPAIRED's coid, so only what the row says decides whether REPAIRED moves.
NOT_THE_ARMS = {
    "another-pack": {"body": _intent(pack_id="another-pack")},
    "another-pair": {"body": _intent(pair="ETH-USD")},
    "another-venue": {"venue": "kraken"},
    "a-paper-arm": {"mode": "paper"},
    "a-paper-send": {"mode": "paper", "venue": None},
    "no-mode-or-venue": {"mode": None, "venue": None},
    "no-pack": {"body": _intent(pack_id=DROP, pack_version=DROP, bar_ts=DROP)},
    "an-exit": {"body": _intent("exit", stop=DROP)},
    "an-exit-hold": {"body": _intent(run.UNLINKED_SELL_KIND, stop=DROP)},
    "a-stop-hold": {"body": _intent(run.UNLISTED_STOP_KIND, stop=DROP, order_coid=ENTRY_STOP)},
}


@pytest.mark.parametrize("row", sorted(NOT_THE_ARMS))
def test_a_committed_intent_that_is_not_the_arms_entry_or_stop_moves_nothing(arm, row):
    _commit(arm, REPAIRED, **{"body": _intent(), **NOT_THE_ARMS[row]})
    account = _the_arms_two_stops()

    _raise_arm(arm, _venue(account))

    assert account.stops() == {f"order-{ENTRY_STOP}": "7.00", f"order-{REPAIRED}": STOP}


def test_any_linked_venue_is_named_the_journals_orders_and_the_arms_committed_entries_and_stops(arm):
    _commit(arm, REPAIRED, _intent())
    _commit(arm, LATER_ENTRY, _intent("entry", bar_ts=ENTRY_BAR + 2 * H), reply=False)
    for name, fields in sorted(NOT_THE_ARMS.items()):
        _commit(arm, f"not-the-arms-{name}", **{"body": _intent(), **fields})
    venue = _LinkedVenue()

    _raise_arm(arm, venue)

    assert venue.named == [frozenset({ENTRY_COID, REPAIRED, LATER_ENTRY})]


TOO_DEEP = "[" * 100_000 + "]" * 100_000
UNREADABLE_ROWS = {
    "not-json": "{not json",
    "a-list": json.dumps([REPAIRED, _intent()]),
    "a-string": json.dumps(REPAIRED),
    "a-number": "7",
    "null": "null",
    "too-deep": TOO_DEEP,
    "no-body": _record(body=DROP),
    "body-an-object": _record(body=json.loads(_intent())),
    "body-not-json": _record(body="stop"),
    "body-a-list": _record(body=json.dumps([json.loads(_intent())])),
    "body-too-deep": _record(body=TOO_DEEP),
    "no-coid": _record(coid=DROP),
    "empty-coid": _record(coid=""),
    "blank-coid": _record(coid="   "),
    "coid-a-number": _record(coid=7),
}


@pytest.mark.parametrize("row", sorted(UNREADABLE_ROWS))
def test_a_ledger_row_that_cannot_be_read_names_nothing_and_the_rest_still_count(arm, row):
    _commit(arm, LATER_ENTRY, _intent("entry", bar_ts=ENTRY_BAR + 2 * H))
    _write_row(arm, UNREADABLE_ROWS[row])  # after: the Outbox itself cannot read past such a row
    venue = _LinkedVenue()

    _raise_arm(arm, venue)

    assert venue.named == [frozenset({ENTRY_COID, LATER_ENTRY})]


def test_a_record_of_another_kind_than_an_intent_names_nothing(arm):
    _write_row(arm, _record(), kind="needs_reconcile")
    venue = _LinkedVenue()

    _raise_arm(arm, venue)

    assert venue.named == [frozenset({ENTRY_COID})]


def _corrupt_ledger_page(path: Path) -> None:
    """REPAIRED's sent intent, then the ledger table's first page overwritten."""
    _commit(path.parent, REPAIRED, _intent())
    conn = sqlite3.connect(path)
    try:
        [(root,)] = conn.execute("SELECT rootpage FROM sqlite_master WHERE name = 'ledger'").fetchall()
        [(size,)] = conn.execute("PRAGMA page_size").fetchall()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    data = bytearray(path.read_bytes())
    data[(root - 1) * size : root * size] = b"\xff" * size
    path.write_bytes(bytes(data))


def _no_ledger_table(path: Path) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO schema_migrations (version) VALUES (1)")
        conn.commit()
    finally:
        conn.close()


UNREADABLE_LEDGERS = {
    "not-sqlite": lambda path: path.write_bytes(b"this is not a database"),
    "a-directory": lambda path: path.mkdir(),
    "no-ledger-table": _no_ledger_table,
    "a-corrupt-page": _corrupt_ledger_page,
}


@pytest.mark.parametrize("ledger", sorted(UNREADABLE_LEDGERS))
def test_a_ledger_that_cannot_be_read_leaves_the_raise_to_the_journals_orders(arm, ledger):
    UNREADABLE_LEDGERS[ledger](arm / "ops.sqlite")
    account = _the_arms_two_stops()

    _raise_arm(arm, _venue(account))

    assert account.stops() == {f"order-{ENTRY_STOP}": "7.00", f"order-{REPAIRED}": STOP}


def test_a_ledger_another_writer_holds_locked_leaves_the_raise_to_the_journals_orders(arm):
    conn = sqlite3.connect(arm / "ops.sqlite", isolation_level=None)
    try:
        conn.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO schema_migrations (version) VALUES (1)")
        conn.execute("CREATE TABLE ledger (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL)")
        conn.execute("INSERT INTO ledger (kind, payload) VALUES ('outbox', ?)", (_record(),))
        conn.execute("BEGIN EXCLUSIVE")
        account = _the_arms_two_stops()

        _raise_arm(arm, _venue(account))

        assert account.stops() == {f"order-{ENTRY_STOP}": "7.00", f"order-{REPAIRED}": STOP}
    finally:
        conn.close()


@pytest.mark.parametrize("error", [sqlite3.OperationalError("database is locked"), PermissionError(13, "denied")])
def test_a_ledger_read_that_fails_leaves_the_raise_to_the_journals_orders(arm, monkeypatch, error):
    _commit(arm, REPAIRED, _intent())

    def fails(_store) -> list:
        raise error

    monkeypatch.setattr(OperationalStore, "read_ledger", fails)
    account = _the_arms_two_stops()

    _raise_arm(arm, _venue(account))

    assert account.stops() == {f"order-{ENTRY_STOP}": "7.00", f"order-{REPAIRED}": STOP}


def test_without_a_ledger_the_raise_names_the_journals_orders_and_makes_none(arm):
    venue = _LinkedVenue()

    _raise_arm(arm, venue)

    assert venue.named == [frozenset({ENTRY_COID})]
    assert not (arm / "ops.sqlite").exists()


def test_a_raise_reads_the_ledger_once_and_only_for_a_venue_that_tells_its_stops_apart(arm, monkeypatch):
    _commit(arm, REPAIRED, _intent())
    reads: list[Path] = []
    read = OperationalStore.read_ledger

    def counted(store) -> list:
        reads.append(store.path)
        return read(store)

    monkeypatch.setattr(OperationalStore, "read_ledger", counted)

    _raise_arm(arm, _LinkedVenue())
    assert reads == [arm / "ops.sqlite"]

    reads.clear()
    unlinked = _UnlinkedVenue()
    _raise_arm(arm, unlinked)
    assert reads == []
    assert unlinked.raised == [(PAIR, Decimal(7))]
