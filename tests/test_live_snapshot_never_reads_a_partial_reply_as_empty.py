"""A live snapshot never reads a partial reply as empty.

``snapshot()`` is the account read every live tick and close starts from:
balances, open orders and recent fills, three lists each venue answers
separately. A reply that does not carry its list, carries it as another type,
lists a row the adapter cannot read, or gives an amount, or a trade's or a
fill's time, that is not a finite number, is a snapshot krellbot cannot read.
``snapshot()`` raises, and nothing is decided from it: no such reply reads as
an empty list, or as the list without that row, so a resting stop never reads
as missing, nor base the account holds as none.

* Kraken: Get Account Balance's ``result``, Get Open Orders' ``open`` and Get
  Trades History's ``trades``, each an object. A trade needs a ``time``.
* Coinbase: List Accounts' ``accounts``, List Orders' ``orders`` and List
  Fills' ``fills``, each a list. The snapshot reads List Orders for every
  status of an order that is not final (PENDING, OPEN, QUEUED, CANCEL_QUEUED
  and EDIT_QUEUED) page by page while ``has_next`` is true, and refuses a
  page that does not say whether the list goes on, one that goes on without
  a ``cursor`` or with a ``cursor`` an earlier page gave, and a list that
  still goes on after five pages. Every List Orders read that pages sends
  the ``cursor`` back percent-encoded, as one query value. Each row of those
  statuses is an open order, and a row of a final status is left out before
  it is read. A row the snapshot cannot read is no open order either: a row
  whose ``status`` is missing, null, empty, not a string,
  ``UNKNOWN_ORDER_STATUS`` or no status Coinbase documents; a row of a status
  that is not final without a positive finite ``base_size`` in its one
  ``order_configuration``, whatever its side or type and whatever base the
  account holds (a buy sized in the quote currency and a sell without a
  configuration alike, never sized by what it executed); and a queued row
  (of one of those statuses but OPEN) without an ``order_id``, a
  ``client_order_id``, a ``BASE-QUOTE`` ``product_id``, a buy or sell side
  or a readable ``filled_size`` no larger than its size, or that names a
  stop without a positive finite ``stop_price`` the adapter reads. The
  snapshot lists each such row as unread (``Truth.unread``), as who it may
  be: its ``client_order_id`` and ``BASE-QUOTE`` ``product_id``, each left
  out where the row gives none it can read. It leaves the row out of its
  open orders. A fill whose ``trade_time`` is in RFC 3339 is still read.

A tick whose first read is refused stops before anything is sent, journaled
or saved, and releases its lock; a close answers ``venue_unavailable`` before
it reads, cancels or sells anything else. An empty list still reads as empty,
and a healthy reply reads exactly as before, with one request per list (per
page, for List Orders). The read of the arm's own stops refuses a repeated
``cursor`` at the page that repeats it, as the snapshot does.

While a Coinbase snapshot counts a row it cannot read, a live tick holds the
arm's entries, stop repair and stop raise, and journals why
(``open_orders_unread``) only on a bar it would have sent one, and adopts no
pending pack version; the base such a row may hold counts as an order the
snapshot does not list does (``held_by_own_stops``), and all of what is left
of the hold counts for the arm's stops while the row may be one of them.
That goes by the rows the snapshot the tick read could not read, never by a
later snapshot's, such as the one another arm's exit reads after its cancel.
An exit and a close still sell exactly what the arm owns. The read of the
arm's own stops that their cancel starts with refuses a row that may be the
arm's (its ``client_order_id`` is the arm's, or it gives none the adapter
can read, on the arm's product or one it cannot read), whether that read
lists the row or only the snapshot did, and a row of the arm's whose
status, size or configuration it cannot read; it reads past someone else's
row whatever else that row shows. The raise's read of the arm's stops
refuses any resting row on the product it cannot read.

A stop of the arm's that Coinbase lists queued counts as one listed OPEN:
what Coinbase holds for it is the arm's (``held_by_own_stops``), so an entry
that is true on every bar buys nothing more and no second stop is rested,
and an exit or a close cancels it, confirms it is gone and then sells once.
While it still rests after the cancel, nothing is sold.

On Kraken, the read of the arm's own stops that an exit's or a close's cancel
starts with refuses a partial Get Open Orders reply on its own. It does so
even when the snapshot did not show the arm's stop, where nothing else would
hold the exit or the close: the exit holds and the close answers
``stop_cancel_failed``, with nothing cancelled or sold and the stop still
resting.

The adapters run over fake transports that answer as the venues document:
nothing reaches the network, the keys are fakes, the keyring is the fake one
and ``KRELLBOT_HOME`` is a temporary directory. The release gate is patched
in-process (``live_capable_release``); ``PAPER_ONLY_RELEASE`` stays True.
"""

from __future__ import annotations

import copy
import hashlib
import http.client
import json
import re
import urllib.parse
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
from fakes.fake_coinbase import FakeCoinbaseTransport, order_record
from fakes.fake_coinbase import RecordedCall as CoinbaseCall
from fakes.fake_kraken import FakeKrakenTransport, order_info
from fakes.fake_kraken import RecordedCall as KrakenCall
from fakes.live_grant import DEFAULT_EXPIRES_AT, write_grant

from krellbot import journal as kb_journal
from krellbot import run
from krellbot.application import live_gate
from krellbot.config import ArmedPack, Config, load_config, save_config
from krellbot.execution.obligations import read_obligations
from krellbot.pack.model import Candle
from krellbot.run.lock import TickLock
from krellbot.run.reconcile import OwnershipIdentity, project_ownership
from krellbot.storage.database import OperationalStore
from krellbot.venues.base import Balance, Fill, OpenOrder, Truth, UnreadOrder
from krellbot.venues.coinbase import BASE_URL as COINBASE_URL
from krellbot.venues.coinbase import CoinbaseVenue
from krellbot.venues.kraken import KrakenVenue, coid_userref

PACK = "partial-snapshot"
VERSION = "1.0.0"
H = 3_600_000
ENTRY_BAR = 2 * H
NOW = 1_700_000_000
QTY = Decimal(5)  # what the arm bought at ENTRY_BAR; its stop rests for all of it
HOLD = ("10", "10", "12", "13")  # the pack enters on bar 2; bar 3 neither enters nor exits

FIXTURES = Path(__file__).parent / "fixtures" / "venues"

KRAKEN_KEY = "FAKE_KEY_FOR_KRAKEN_TESTS"
KRAKEN_SECRET = "kQH5HW/8p1uGOVjbgWA7FunAmGO8lsSUXNsu3eow76sz84Q18fWxnyRzBHCd3pd5nE9qa99HAZtuZuj6F1huXg=="
COINBASE_KEY = "organizations/fake-org/apiKeys/fake-coinbase-key-001"
COINBASE_SECRET = "AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQGKiOPddAnxlf1S2y08ul1yymcJvx2UEhvzdIgBtA9vXA=="


def _documented(venue: str, name: str) -> object:
    """A documented response body from the venue fixtures; the first line is its provenance."""
    lines = (FIXTURES / venue / f"{name}.json").read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("#")
    return json.loads("\n".join(lines[1:]))


def _coid(venue: str, pair: str, intent: str, bar_ts: int) -> str:
    return run.coid_for(pack_id=PACK, pack_version=VERSION, venue=venue, pair=pair, bar_ts=bar_ts, intent=intent)


def _bars(closes: tuple[str, ...]) -> list[Candle]:
    return [
        Candle(
            ts_ms=i * H, open=Decimal(c), high=Decimal(c) + 1, low=Decimal(c) - 1, close=Decimal(c), volume=Decimal(100)
        )
        for i, c in enumerate(closes)
    ]


# ---- Kraken, as documented ---------------------------------------------------------------

K_PAIR, K_BASE = "SUIUSD", "SUI"
K_ENTRY = _coid("kraken", K_PAIR, "entry", ENTRY_BAR)
K_ENTRY_TXID = "OENTRY-AAAAA-BBBBBB"  # the arm's entry
K_ARM_STOP = "OSTOPA-AAAAA-BBBBBB"  # the entry's conditional close: the arm's stop
K_HAND = "OHAND1-AAAAA-BBBBBB"  # a stop the person placed by hand
K_TRADE = "TENTRY-AAAAA-BBBBBB"  # the entry's trade
K_ENDPOINTS = {"balances": "Balance", "open_orders": "OpenOrders", "recent_fills": "TradesHistory"}
K_READS = ["Balance", "OpenOrders", "TradesHistory"]  # what the snapshot posts first, in this order


def _kraken_stop(vol: str, stopprice: str, *, refid: str | None) -> dict:
    """One resting stop-loss sell as Get Open Orders documents it, nothing executed yet."""
    return order_info(
        vol=vol,
        vol_exec="0.00000000",
        status="open",
        pair=K_PAIR,
        side="sell",
        ordertype="stop-loss",
        stopprice=stopprice,
        refid=refid,
    )


def _kraken_trade(**fields: object) -> dict:
    """The entry's Get Trades History row, with ``fields`` changed."""
    return {
        "ordertxid": K_ENTRY_TXID,
        "postxid": "TKH2SE-M7IF5-CFI7LT",
        "pair": K_PAIR,
        "time": 1_699_999_000.25,
        "type": "buy",
        "ordertype": "market",
        "price": "12.0000",
        "cost": "60.00000",
        "fee": "0.12000",
        "vol": "5.00000000",
        "margin": "0.00000",
        "misc": "",
        **fields,
    }


def _kraken_open(arm_stop: object) -> dict:
    """Get Open Orders listing ``arm_stop`` for the arm's stop, beside the person's stop."""
    hand = _kraken_stop("40.00000000", "5.0000", refid=None)
    return {"error": [], "result": {"open": {K_ARM_STOP: arm_stop, K_HAND: hand}}}


def _kraken_trades(row: object | None = None) -> dict:
    """Get Trades History listing ``row`` for the entry's trade, or no trade without one."""
    trades = {} if row is None else {K_TRADE: row}
    return {"error": [], "result": {"trades": trades, "count": len(trades)}}


def _kraken_replies(*, trades: bool) -> dict[str, object]:
    """The healthy account, by endpoint: the arm owns QTY of the base beside 100 that are the person's."""
    return {
        "Balance": {"error": [], "result": {"ZUSD": "1000.0000", K_BASE: "105.00000000"}},
        "OpenOrders": _kraken_open(_kraken_stop("5.00000000", "6.0000", refid=K_ENTRY_TXID)),
        "TradesHistory": _kraken_trades(_kraken_trade()) if trades else _kraken_trades(),
    }


class _KrakenClock:
    """Epoch-microsecond clock that only moves on ``sleep``: Kraken's call spacing never waits."""

    def __init__(self) -> None:
        self.us = 1_700_000_000_000_000

    def now(self) -> int:
        return self.us

    def sleep(self, seconds: float) -> None:
        self.us += round(seconds * 1_000_000)


class _KrakenAccount(FakeKrakenTransport):
    """A Kraken account as documented: the arm's entry and its stop, beside a stop the person placed.

    Get Account Balance, Get Open Orders and Get Trades History answer
    ``replies``: the healthy account, unless a test swaps one for the shape
    under test. Query Orders Info shows the entry by the txid its trade
    names. Every other call answers as ``FakeKrakenTransport`` does. All are
    recorded.
    """

    venue, pair, entry = "kraken", K_PAIR, K_ENTRY

    def __init__(self, *, trades: bool = True) -> None:
        super().__init__(
            asset_pairs={K_PAIR: {"ordermin": "0.01", "costmin": "0.5", "lot_decimals": 5, "pair_decimals": 4}},
            ticker_last="13",
        )
        self.replies = _kraken_replies(trades=trades)
        self.orders = {
            K_ENTRY_TXID: order_info(
                vol="5.00000000", vol_exec="5.00000000", status="closed", pair=K_PAIR, side="buy", cl_ord_id=K_ENTRY
            )
        }

    def post(self, url: str, form: dict[str, str], headers: dict[str, str]) -> object:
        endpoint = url.rsplit("/", 1)[-1]
        if endpoint not in {*self.replies, "QueryOrders"}:
            return super().post(url, form, headers)
        self.calls.append(KrakenCall(url=url, form=dict(form), headers=dict(headers)))
        if endpoint == "QueryOrders":
            asked = str(form.get("txid", "")).split(",")
            return {
                "error": [],
                "result": {txid: copy.deepcopy(self.orders[txid]) for txid in asked if txid in self.orders},
            }
        return copy.deepcopy(self.replies[endpoint])

    def adapter(self, home: Path) -> KrakenVenue:
        clock = _KrakenClock()
        return KrakenVenue(KRAKEN_KEY, KRAKEN_SECRET, self, now_ms=clock.now, home=home, sleep=clock.sleep)

    def swap(self, listed: str, reply: object) -> None:
        self.replies[K_ENDPOINTS[listed]] = reply

    def requests(self) -> list[str]:
        """Each private call made, by endpoint."""
        return [call.url.rsplit("/", 1)[-1] for call in self.calls]

    def snapshot_reads(self, reads: int) -> list[str]:
        return K_READS[:reads]


# ---- Coinbase, as documented -------------------------------------------------------------

C_PAIR, C_BASE = "BTC-USD", "BTC"
C_ENTRY = _coid("coinbase", C_PAIR, "entry", ENTRY_BAR)
C_ACCOUNTS = "/api/v3/brokerage/accounts"
C_LIST_ORDERS = "/api/v3/brokerage/orders/historical/batch"
# Every status of an order that is not final, as List Orders documents them, in the order the
# snapshot and ``own_stops`` ask for them: besides OPEN, PENDING and QUEUED before the order
# opens on the book, and CANCEL_QUEUED and EDIT_QUEUED while a cancel or an edit of it waits to
# be applied. An order in any of them can still execute.
C_RESTING_STATUSES = ("PENDING", "OPEN", "QUEUED", "CANCEL_QUEUED", "EDIT_QUEUED")
C_QUEUED_STATUSES = tuple(status for status in C_RESTING_STATUSES if status != "OPEN")
C_RESTING = f"{C_LIST_ORDERS}?" + "&".join(f"order_status={status}" for status in C_RESTING_STATUSES)
C_FILLS_PATH = "/api/v3/brokerage/orders/historical/fills"
C_FILLS = f"{C_FILLS_PATH}?limit=50"
C_REPLIES = {"balances": "accounts", "open_orders": "orders", "recent_fills": "fills"}
C_READS = [f"GET {C_ACCOUNTS}", f"GET {C_RESTING}", f"GET {C_FILLS}"]  # the snapshot's reads, in this order
C_LOOKUP = f"GET {C_LIST_ORDERS}?order_ids={urllib.parse.quote(f'order-{C_ENTRY}', safe='')}"


def _coinbase_account(currency: str, available: str, hold: str) -> dict:
    """One List Accounts ``accounts[]`` row as documented."""
    return {
        "uuid": f"account-{currency.lower()}",
        "name": f"{currency} Wallet",
        "currency": currency,
        "available_balance": {"value": available, "currency": currency},
        "hold": {"value": hold, "currency": currency},
        "active": True,
        "ready": True,
    }


def _accounts(*rows: object) -> dict:
    return {"accounts": list(rows), "has_next": False, "cursor": "", "size": len(rows)}


def _coinbase_stop(client_order_id: str, base_size: str, stop_price: str) -> dict:
    """One resting stop as List Orders documents it: OPEN, nothing executed yet."""
    return order_record(
        client_order_id=client_order_id,
        status="OPEN",
        filled_size="0",
        base_size=base_size,
        product_id=C_PAIR,
        side="SELL",
        stop_price=stop_price,
    )


def _arm_stop(base_size: str = "5") -> dict:
    """The entry's protective stop: ``<entry coid>_stop``."""
    return _coinbase_stop(f"{C_ENTRY}_stop", base_size, "6.00")


def _hand_stop() -> dict:
    return _coinbase_stop("my-own-stop", "40", "5.00")


def _person_stops(count: int) -> list[dict]:
    return [_coinbase_stop(f"person-stop-{n}", "1", "5.00") for n in range(count)]


def _orders_page(rows: list, *, cursor: str = "") -> dict:
    """One List Orders page: ``has_next`` is true exactly when it gives a ``cursor``."""
    return {"orders": rows, "sequence": "0", "has_next": bool(cursor), "cursor": cursor}


def _without(row: dict, *keys: str) -> dict:
    """``row`` without ``keys``, as a reply that does not carry them."""
    return {key: value for key, value in row.items() if key not in keys}


SIZED_BY_QUOTE_TYPES = {
    "limit_limit_gtc": "LIMIT",
    "market_market_ioc": "MARKET",
    "stop_limit_stop_limit_gtc": "STOP_LIMIT",
    "trigger_bracket_gtc": "BRACKET",
}


def _without_base(row: dict) -> dict:
    box = next(iter(row["order_configuration"].values()))
    del box["base_size"]
    row["filled_size"] = "0.1"
    return row


def _with_trigger(row: dict, stop_price: object) -> dict:
    """``row``, a stop-limit GTC, giving ``stop_price`` as its trigger price, or none for None."""
    box = row["order_configuration"]["stop_limit_stop_limit_gtc"]
    if stop_price is None:
        del box["stop_price"]
    else:
        box["stop_price"] = stop_price
    return row


def _queued_rows_it_cannot_read(status: str) -> list[tuple[str, dict]]:
    """Rows listed ``status`` that the snapshot cannot read in full: by name, each beside the healthy rows.

    The arm's stop without a size, an ``order_id``, a product or a trigger
    price, and the person's stop-limit GTD, whose ``stop_price`` the adapter
    does not read: it reads a trigger only from a ``stop_limit_stop_limit_gtc``
    box.
    """
    gtd = _hand_stop()
    box = gtd["order_configuration"].pop("stop_limit_stop_limit_gtc")
    gtd["order_configuration"]["stop_limit_stop_limit_gtd"] = {**box, "end_time": "2027-01-01T00:00:00Z"}
    rows = {
        "without_a_size": _without_base(_arm_stop()),
        "without_an_order_id": _without(_arm_stop(), "order_id"),
        "of_an_empty_order_id": {**_arm_stop(), "order_id": ""},
        "without_a_product": _without(_arm_stop(), "product_id"),
        "of_a_null_product": {**_arm_stop(), "product_id": None},
        "stop_without_a_trigger": _with_trigger(_arm_stop(), None),
        "stop_of_no_finite_trigger": _with_trigger(_arm_stop(), "Infinity"),
        "stop_of_a_zero_trigger": _with_trigger(_arm_stop(), "0"),
        "stop_limit_gtd": gtd,
    }
    return [(f"{status.lower()}_{name}", {**row, "status": status}) for name, row in rows.items()]


def _sized_by_quote(
    *, product_id: str = "ETH-USD", side: object = "BUY", box: str = "limit_limit_gtc", base_size: object = ""
) -> dict:
    """An OPEN order the person sized in the quote currency: ``quote_size`` set, ``base_size`` empty or null.

    ``box`` is the ``order_configuration`` key, the order's type. Whether List
    Orders writes such an order's ``base_size`` as an empty string, as null or
    not at all is not checked
    against Coinbase's API.
    """
    config: dict[str, object] = {"quote_size": "100.00", "base_size": base_size}
    if box != "market_market_ioc":
        config["limit_price"] = "2000.00"
    if box == "stop_limit_stop_limit_gtc":
        config.update(stop_price="1900.00", stop_direction="STOP_DIRECTION_STOP_DOWN")
    if box == "trigger_bracket_gtc":
        config["stop_trigger_price"] = "1900.00"
    return {
        "order_id": f"order-person-{product_id}",
        "client_order_id": "person-sized-by-quote",
        "product_id": product_id,
        "side": side,
        "status": "OPEN",
        "order_type": SIZED_BY_QUOTE_TYPES[box],
        "filled_size": "0",
        "order_configuration": {box: config},
    }


def _on_products(page: object, products: list[str]) -> object:
    """``page`` as List Orders answers it when asked for ``product_ids``: only the rows on those products."""
    rows = page.get("orders") if isinstance(page, dict) else None
    if not isinstance(rows, list):
        return page
    return {**page, "orders": [row for row in rows if not isinstance(row, dict) or row.get("product_id") in products]}


class _FilteredPage(dict):
    """A List Orders page that ``_CoinbaseAccount`` answers as Coinbase applies ``order_status``.

    List Orders takes ``order_status`` once per status and lists only the
    orders in one of the statuses asked for, so a read for OPEN alone lists no
    order PENDING, QUEUED, CANCEL_QUEUED or EDIT_QUEUED. That is how this file
    reads the List Orders documentation; nothing here checks it against the
    live API. Every other reply is answered whatever status its rows give, as
    the replies the snapshot must refuse need.
    """


def _as_requested(page: object, query: dict[str, list[str]]) -> object:
    """``page`` as List Orders answers ``query``: a ``_FilteredPage`` keeps only the rows of a status asked for."""
    if not isinstance(page, _FilteredPage):
        return page
    asked = query.get("order_status", [])
    return {**page, "orders": [row for row in page["orders"] if row.get("status") in asked]}


def _sendable(url: str) -> None:
    """Raise what ``http.client`` raises before sending a request line it cannot send.

    ``putrequest`` refuses a space or a control character with ``InvalidURL``
    and encodes the line as ASCII, so a character outside it raises
    ``UnicodeEncodeError``. Nothing is sent either way.
    """
    if re.search(r"[\x00-\x20\x7f]", url):
        raise http.client.InvalidURL(f"URL can't contain control characters. {url!r}")
    url.encode("ascii")


def _coinbase_fill(**fields: object) -> dict:
    """The entry's List Fills row, which names its order by ``order_id`` only, with ``fields`` changed."""
    return {
        "entry_id": "fill-entry",
        "trade_id": "trade-entry",
        "order_id": f"order-{C_ENTRY}",
        "trade_time": "2026-11-26T10:00:00Z",
        "trade_type": "FILL",
        "price": "12.00",
        "size": "5",
        "commission": "0.06",
        "product_id": C_PAIR,
        "sequence_timestamp": "2026-11-26T10:00:00.000001Z",
        "liquidity_indicator": "TAKER",
        "size_in_quote": False,
        "user_id": "docs-user",
        "side": "BUY",
        **fields,
    }


def _coinbase_replies(*, fills: bool) -> dict[str, object]:
    """The healthy account, by list: the arm's QTY is held for its stop beside 100 that are the person's."""
    return {
        "accounts": _accounts(_coinbase_account("USD", "1000.00", "0"), _coinbase_account(C_BASE, "100", "5")),
        "orders": _orders_page([_arm_stop(), _hand_stop()]),
        "fills": {"fills": [_coinbase_fill()] if fills else [], "cursor": ""},
    }


class _CoinbaseAccount(FakeCoinbaseTransport):
    """A Coinbase account as documented: the arm's entry and its stop, beside a stop the person placed.

    List Accounts, List Fills and the snapshot's List Orders read (every
    status that is not final, ``C_RESTING``) answer ``replies``, whatever
    status a row gives, but a ``_FilteredPage``, which lists only the rows of
    a status the request asks for: the healthy account, unless a test swaps
    one for the shape under test. With ``open_pages`` that List
    Orders read answers those pages in turn, one per request; an exception
    among them is raised as a failed request raises. The read of the
    product's resting orders (``own_stops``) lists the rows of the snapshot's
    read on that product, or, with ``stop_pages``, answers those pages the
    same way. Reading past the last page served fails the test. List Orders
    through ``order_ids`` shows the entry's record. Every other call answers
    as ``FakeCoinbaseTransport`` does. All are recorded. A URL that
    ``http.client`` could not send raises as it would (``_sendable``), and
    is not recorded.
    """

    venue, pair, entry = "coinbase", C_PAIR, C_ENTRY

    def __init__(self, *, fills: bool = True) -> None:
        super().__init__()
        self.replies = _coinbase_replies(fills=fills)
        self.open_pages: list[object] | None = None
        self.stop_pages: list[object] | None = None
        self.records = {
            f"order-{C_ENTRY}": order_record(
                client_order_id=C_ENTRY, status="FILLED", filled_size="5", base_size="5", product_id=C_PAIR
            )
        }
        self._served = {"open": 0, "stops": 0}

    def get(self, url: str, headers: dict[str, str]) -> object:
        _sendable(url)
        split = urllib.parse.urlsplit(url)
        query = urllib.parse.parse_qs(split.query)
        if split.path == C_ACCOUNTS:
            kind = "accounts"
        elif split.path == C_FILLS_PATH:
            kind = "fills"
        elif split.path == C_LIST_ORDERS:
            kind = "records" if "order_ids" in query else "stops" if "product_ids" in query else "orders"
        else:
            return super().get(url, headers)
        self.calls.append(CoinbaseCall(method="GET", url=url, headers=dict(headers)))
        reply = self._reply(kind, query)
        if isinstance(reply, BaseException):
            raise reply
        return copy.deepcopy(reply)

    def _reply(self, kind: str, query: dict[str, list[str]]) -> object:
        if kind == "records":
            return _orders_page([self.records[oid] for oid in query["order_ids"] if oid in self.records])
        if kind == "stops":
            if self.stop_pages is not None:
                return _as_requested(self._page("stops", self.stop_pages), query)
            return _on_products(_as_requested(self.replies["orders"], query), query["product_ids"])
        if kind == "orders" and self.open_pages is not None:
            return _as_requested(self._page("open", self.open_pages), query)
        return _as_requested(self.replies[kind], query)

    def _page(self, kind: str, pages: list[object]) -> object:
        served = self._served[kind]
        self._served[kind] = served + 1
        if served >= len(pages):
            raise AssertionError(f"List Orders was read past the {len(pages)} pages this account lists")
        return pages[served]

    def adapter(self, home: Path | None = None) -> CoinbaseVenue:
        del home  # Coinbase keeps nothing under the home
        return CoinbaseVenue(
            COINBASE_KEY, COINBASE_SECRET, self, product_id=C_PAIR, now_fn=lambda: NOW, nonce_fn=lambda: "aa" * 16
        )

    def swap(self, listed: str, reply: object) -> None:
        self.replies[C_REPLIES[listed]] = reply

    def requests(self) -> list[str]:
        """Each call made, as ``<method> <path and query>``."""
        return [f"{call.method} {call.url.removeprefix(COINBASE_URL)}" for call in self.calls]

    def open_reads(self) -> list[str]:
        return [request for request in self.requests() if request.startswith(f"GET {C_RESTING}")]

    def snapshot_reads(self, reads: int) -> list[str]:
        return C_READS[:reads]


ACCOUNTS = {"kraken": _KrakenAccount, "coinbase": _CoinbaseAccount}


# ---- what a healthy account reads as -----------------------------------------------------


def _healthy(venue: str) -> Truth:
    """The healthy account as the snapshot has always read it."""
    if venue == "kraken":
        return Truth(
            balances=[
                Balance(asset="ZUSD", free=Decimal("1000.0000")),
                Balance(asset=K_BASE, free=Decimal("105.00000000")),
            ],
            open_orders=[
                OpenOrder(
                    id=K_ARM_STOP,
                    coid="",
                    pair=K_PAIR,
                    side="sell",
                    qty=Decimal("5.00000000"),
                    stop_price=Decimal("6.0000"),
                    filled_qty=Decimal("0.00000000"),
                ),
                OpenOrder(
                    id=K_HAND,
                    coid="",
                    pair=K_PAIR,
                    side="sell",
                    qty=Decimal("40.00000000"),
                    stop_price=Decimal("5.0000"),
                    filled_qty=Decimal("0.00000000"),
                ),
            ],
            recent_fills=[
                Fill(
                    id=K_TRADE,
                    coid=K_ENTRY_TXID,
                    pair=K_PAIR,
                    side="buy",
                    qty=Decimal("5.00000000"),
                    price=Decimal("12.0000"),
                    ts_ms=1_699_999_000_250,
                    order_coid=K_ENTRY,
                )
            ],
        )
    return Truth(
        balances=[
            Balance(asset="USD", free=Decimal("1000.00"), locked=Decimal(0)),
            Balance(asset=C_BASE, free=Decimal(100), locked=Decimal(5)),
        ],
        open_orders=[
            OpenOrder(
                id=f"order-{C_ENTRY}_stop",
                coid=f"{C_ENTRY}_stop",
                pair=C_PAIR,
                side="sell",
                qty=Decimal(5),
                stop_price=Decimal("6.00"),
                filled_qty=Decimal(0),
            ),
            OpenOrder(
                id="order-my-own-stop",
                coid="my-own-stop",
                pair=C_PAIR,
                side="sell",
                qty=Decimal(40),
                stop_price=Decimal("5.00"),
                filled_qty=Decimal(0),
            ),
        ],
        recent_fills=[
            Fill(
                id="fill-entry",
                coid="",
                pair=C_PAIR,
                side="buy",
                qty=Decimal(5),
                price=Decimal("12.00"),
                ts_ms=0,
                order_coid=C_ENTRY,
            )
        ],
    )


def _as_read(venue: str, truth: Truth) -> str:
    """``truth`` to the last digit of every Decimal, to compare two reads.

    A Coinbase fill's ``ts_ms`` is left out: List Fills gives ``trade_time``
    in RFC 3339, which the adapter does not turn into a time, and that is
    not what this file pins.
    """
    if venue == "coinbase":
        truth = replace(truth, recent_fills=[replace(fill, ts_ms=0) for fill in truth.recent_fills])
    return repr(truth)


# ---- replies the snapshot cannot read ----------------------------------------------------

K_BALANCE_LIST = "kraken did not return a readable balance list"
K_BALANCE_ROW = "kraken listed a balance it cannot read"
K_ORDER_LIST = "kraken did not return a readable open-order list"
K_ORDER_ROW = "kraken listed an open order it cannot read"
K_TRADE_LIST = "kraken did not return a readable trade list"
K_TRADE_ROW = "kraken listed a trade it cannot read"
C_ACCOUNT_LIST = "coinbase did not return a readable account list"
C_ACCOUNT_ROW = "coinbase listed an account it cannot read"
C_ORDER_LIST = "coinbase did not return a readable order list"
C_NO_HAS_NEXT = "coinbase did not say whether the order list goes on"
C_NO_CURSOR = "coinbase said the order list goes on but gave no cursor"
C_FILL_LIST = "coinbase did not return a readable fill list"
C_FILL_ROW = "coinbase listed a fill it cannot read"


def _shape(venue: str, listed: str, name: str, reply: object, refusal: str, *, reads: int = 3) -> object:
    """``reply`` in place of ``listed``'s, refused with ``refusal`` after ``reads`` of the snapshot's reads."""
    return pytest.param(venue, listed, reply, refusal, reads, id=f"{venue}-{listed}-{name}")


def _kraken_shapes() -> list:
    stop = _kraken_stop("5.00000000", "6.0000", refid=K_ENTRY_TXID)
    nothing = _documented("kraken", "no_response")
    return [
        _shape("kraken", "balances", "missing_list", {"error": []}, K_BALANCE_LIST),
        _shape("kraken", "balances", "wrong_type", {"error": [], "result": [["ZUSD", "1000.0000"]]}, K_BALANCE_LIST),
        _shape("kraken", "balances", "error_not_a_list", {"error": "EService:Unavailable"}, K_BALANCE_LIST),
        _shape("kraken", "balances", "no_body", nothing, K_BALANCE_LIST),
        _shape(
            "kraken",
            "balances",
            "unreadable_row",
            {"error": [], "result": {"ZUSD": "1", K_BASE: "lots"}},
            K_BALANCE_ROW,
        ),
        _shape(
            "kraken", "balances", "non_finite", {"error": [], "result": {"ZUSD": "1", K_BASE: "NaN"}}, K_BALANCE_ROW
        ),
        _shape("kraken", "open_orders", "missing_list", {"error": [], "result": {}}, K_ORDER_LIST),
        _shape("kraken", "open_orders", "wrong_type", {"error": [], "result": {"open": [K_ARM_STOP]}}, K_ORDER_LIST),
        _shape("kraken", "open_orders", "no_body", nothing, K_ORDER_LIST),
        _shape("kraken", "open_orders", "row_not_an_object", _kraken_open("open"), K_ORDER_ROW),
        _shape("kraken", "open_orders", "unreadable_row", _kraken_open({**stop, "vol": None}), K_ORDER_ROW),
        _shape("kraken", "open_orders", "non_finite", _kraken_open({**stop, "vol": "Infinity"}), K_ORDER_ROW),
        _shape("kraken", "recent_fills", "missing_list", {"error": [], "result": {"count": 1}}, K_TRADE_LIST),
        _shape("kraken", "recent_fills", "wrong_type", {"error": [], "result": {"trades": [K_TRADE]}}, K_TRADE_LIST),
        _shape("kraken", "recent_fills", "no_body", nothing, K_TRADE_LIST),
        _shape("kraken", "recent_fills", "row_not_an_object", _kraken_trades("buy"), K_TRADE_ROW),
        _shape("kraken", "recent_fills", "unreadable_row", _kraken_trades(_kraken_trade(vol="five")), K_TRADE_ROW),
        _shape("kraken", "recent_fills", "non_finite", _kraken_trades(_kraken_trade(price="NaN")), K_TRADE_ROW),
        _shape("kraken", "recent_fills", "no_price", _kraken_trades(_without(_kraken_trade(), "price")), K_TRADE_ROW),
        _shape("kraken", "recent_fills", "non_finite_vol", _kraken_trades(_kraken_trade(vol="Infinity")), K_TRADE_ROW),
        _shape("kraken", "recent_fills", "no_time", _kraken_trades(_without(_kraken_trade(), "time")), K_TRADE_ROW),
        _shape("kraken", "recent_fills", "time_not_a_number", _kraken_trades(_kraken_trade(time="NaN")), K_TRADE_ROW),
        _shape("kraken", "recent_fills", "time_infinite", _kraken_trades(_kraken_trade(time="Infinity")), K_TRADE_ROW),
        _shape(
            "kraken", "recent_fills", "time_too_large", _kraken_trades(_kraken_trade(time="1E+999999")), K_TRADE_ROW
        ),
    ]


def _coinbase_shapes() -> list:
    usd = _coinbase_account("USD", "1000.00", "0")
    error, nothing = _documented("coinbase", "rate_limit"), _documented("coinbase", "no_response")
    stops = [_arm_stop(), _hand_stop()]
    # A List Orders page the snapshot refuses is refused before List Fills is read.
    page = {"reads": 2}
    return [
        _shape("coinbase", "balances", "missing_list", {"has_next": False, "cursor": "", "size": 0}, C_ACCOUNT_LIST),
        _shape("coinbase", "balances", "wrong_type", {"accounts": {"USD": usd}, "size": 1}, C_ACCOUNT_LIST),
        _shape("coinbase", "balances", "error_body", error, C_ACCOUNT_LIST),
        _shape("coinbase", "balances", "no_body", nothing, C_ACCOUNT_LIST),
        _shape("coinbase", "balances", "row_not_an_object", _accounts(usd, C_BASE), C_ACCOUNT_ROW),
        _shape(
            "coinbase",
            "balances",
            "unreadable_row",
            _accounts(usd, _coinbase_account(C_BASE, "lots", "5")),
            C_ACCOUNT_ROW,
        ),
        _shape(
            "coinbase", "balances", "non_finite", _accounts(usd, _coinbase_account(C_BASE, "NaN", "5")), C_ACCOUNT_ROW
        ),
        _shape("coinbase", "open_orders", "missing_list", {"has_next": False, "cursor": ""}, C_ORDER_LIST, **page),
        _shape(
            "coinbase",
            "open_orders",
            "wrong_type",
            {"orders": {"o": stops[0]}, "has_next": False},
            C_ORDER_LIST,
            **page,
        ),
        _shape("coinbase", "open_orders", "error_body", error, C_ORDER_LIST, **page),
        _shape("coinbase", "open_orders", "no_body", nothing, C_ORDER_LIST, **page),
        _shape(
            "coinbase", "open_orders", "row_not_an_object", _orders_page(["order-1", stops[1]]), C_ORDER_LIST, **page
        ),
        _shape("coinbase", "open_orders", "no_has_next", {"orders": stops, "cursor": ""}, C_NO_HAS_NEXT, **page),
        _shape(
            "coinbase",
            "open_orders",
            "has_next_without_cursor",
            {"orders": stops, "has_next": True},
            C_NO_CURSOR,
            **page,
        ),
        _shape("coinbase", "recent_fills", "missing_list", {"cursor": ""}, C_FILL_LIST),
        _shape("coinbase", "recent_fills", "wrong_type", {"fills": {"fill-entry": _coinbase_fill()}}, C_FILL_LIST),
        _shape("coinbase", "recent_fills", "error_body", error, C_FILL_LIST),
        _shape("coinbase", "recent_fills", "no_body", nothing, C_FILL_LIST),
        _shape("coinbase", "recent_fills", "row_not_an_object", {"fills": ["fill-entry"], "cursor": ""}, C_FILL_ROW),
        _shape("coinbase", "recent_fills", "unreadable_row", {"fills": [_coinbase_fill(size="lots")]}, C_FILL_ROW),
        _shape("coinbase", "recent_fills", "non_finite", {"fills": [_coinbase_fill(price="NaN")]}, C_FILL_ROW),
        _shape("coinbase", "recent_fills", "no_price", {"fills": [_without(_coinbase_fill(), "price")]}, C_FILL_ROW),
        _shape("coinbase", "recent_fills", "non_finite_size", {"fills": [_coinbase_fill(size="Infinity")]}, C_FILL_ROW),
        *(
            _shape("coinbase", "recent_fills", name, {"fills": [_coinbase_fill(trade_time=time)]}, C_FILL_ROW)
            for name, time in [
                ("time_not_a_number", "NaN"),
                ("time_infinite", "Infinity"),
                ("time_too_large", "1E+999999"),
            ]
        ),
    ]


SHAPES = pytest.mark.parametrize(
    ("venue", "listed", "reply", "refusal", "reads"), _kraken_shapes() + _coinbase_shapes()
)


# ---- Coinbase rows the snapshot cannot read ----------------------------------------------

ARMS, OTHERS = "arm", "other"  # whose a row may be: the arm's, or someone else's


def _unreadable_row(
    name: str, row: dict, *, whose: str, beside: tuple[str, ...] = ("arm", "hand"), first: bool = False
) -> object:
    """``row``, which the snapshot cannot read, on a List Orders page beside the healthy stops ``beside`` names.

    ``whose`` is ``ARMS`` when the row may be the arm's: its ``client_order_id``
    is the arm's, or it gives none the adapter can read (none, or a blank
    one), on the arm's product or one the adapter cannot read. It is
    ``OTHERS`` when its ``client_order_id`` is someone else's, or it is on
    another product. A queued ``row`` goes on a ``_FilteredPage``: it is
    listed only because the snapshot asks for its status.
    """
    healthy = {"arm": _arm_stop(), "hand": _hand_stop()}
    rows = [healthy[kept] for kept in beside]
    page = _orders_page([row, *rows] if first else [*rows, row])
    queued = row.get("status") in C_QUEUED_STATUSES
    return pytest.param(_FilteredPage(page) if queued else page, beside, whose, id=name)


def _who_it_may_be(row: dict) -> UnreadOrder:
    """Who the snapshot reads ``row``, which it cannot read, as: its ``client_order_id`` and ``product_id``.

    Each is left out where the row does not give one the adapter can read: a
    ``client_order_id`` that is not a string or is blank, and a ``product_id``
    that is not ``BASE-QUOTE``.
    """
    client, product = row.get("client_order_id"), row.get("product_id")
    return UnreadOrder(
        coid=client if isinstance(client, str) and client.strip() else None,
        pair=product if isinstance(product, str) and re.fullmatch(r"[^-]+-[^-]+", product) else None,
    )


def _coinbase_rows_it_cannot_read() -> list:
    rows = [
        *(
            _unreadable_row(f"{status}_{name}", {**row, "status": status}, whose=whose, beside=("arm",))
            for status in C_QUEUED_STATUSES
            for name, row, whose in [
                ("empty_configuration", {**_hand_stop(), "order_configuration": {}}, OTHERS),
                ("missing_configuration", _without(_arm_stop(), "order_configuration"), ARMS),
                ("bad_size", _arm_stop("lots"), ARMS),
                ("missing_client", _without(_arm_stop(), "client_order_id"), ARMS),
                ("bad_fill", {**_arm_stop(), "filled_size": "NaN"}, ARMS),
                ("overfilled", {**_arm_stop(), "filled_size": "6"}, ARMS),
                ("invalid_product", {**_arm_stop(), "product_id": "BTC"}, ARMS),
                ("missing_side", _without(_arm_stop(), "side"), ARMS),
                ("bad_trigger", _coinbase_stop(C_ENTRY + "_stop", "5", "NaN"), ARMS),
            ]
        ),
        _unreadable_row("unreadable_row", _arm_stop("lots"), whose=ARMS, beside=("hand",), first=True),
        _unreadable_row("non_finite", _arm_stop("Infinity"), whose=ARMS, beside=("hand",), first=True),
        # A row whose status the snapshot cannot read, and an OPEN row it cannot size, whatever its side or type.
        *(
            _unreadable_row(name, row, whose=whose)
            for name, row, whose in [
                ("missing_status", _without(_arm_stop(), "status"), ARMS),
                ("null_status", {**_arm_stop(), "status": None}, ARMS),
                ("empty_status", {**_arm_stop(), "status": ""}, ARMS),
                ("numeric_status", {**_arm_stop(), "status": 1}, ARMS),
                ("unknown_status", {**_arm_stop(), "status": "UNKNOWN_ORDER_STATUS"}, ARMS),
                ("future_status", {**_arm_stop(), "status": "NEW_STATE"}, ARMS),
                ("unclassified_sell_with_hold", _without(_arm_stop(), "order_configuration"), ARMS),
                ("missing_base_partial_fill", _without_base(_arm_stop()), ARMS),
                ("zero_base", _arm_stop("0"), ARMS),
                ("negative_base", _arm_stop("-1"), ARMS),
                (
                    "two_configurations",
                    {
                        **_arm_stop(),
                        "order_configuration": {
                            **_arm_stop()["order_configuration"],
                            "market_market_ioc": {"base_size": "5"},
                        },
                    },
                    ARMS,
                ),
                ("blank_client", {**_arm_stop("lots"), "client_order_id": "   "}, ARMS),
                ("empty_client", {**_arm_stop("lots"), "client_order_id": ""}, ARMS),
                (
                    "missing_client_on_another_product",
                    {**_without(_arm_stop("lots"), "client_order_id"), "product_id": "ETH-USD"},
                    OTHERS,
                ),
                (
                    "mixed_configuration",
                    {
                        **_sized_by_quote(),
                        "order_configuration": {"limit_limit_gtc": {"quote_size": "10"}, "trigger_bracket_gtc": {}},
                    },
                    OTHERS,
                ),
                (
                    "nested_trigger",
                    {
                        **_sized_by_quote(),
                        "order_configuration": {"limit_limit_gtc": {"quote_size": "10", "stop_price": "5"}},
                    },
                    OTHERS,
                ),
                (
                    "unknown_box",
                    {**_sized_by_quote(), "order_configuration": {"unknown": {"quote_size": "10"}}},
                    OTHERS,
                ),
                ("broken_box", {**_sized_by_quote(), "order_configuration": {"limit_limit_gtc": None}}, OTHERS),
                ("contradictory_type", {**_sized_by_quote(), "order_type": "STOP_LIMIT"}, OTHERS),
                ("missing_quote", {**_sized_by_quote(), "order_configuration": {"limit_limit_gtc": {}}}, OTHERS),
                (
                    "bad_quote",
                    {**_sized_by_quote(), "order_configuration": {"limit_limit_gtc": {"quote_size": "NaN"}}},
                    OTHERS,
                ),
                (
                    "attached_stop",
                    {**_sized_by_quote(), "attached_order_configuration": {"trigger_bracket_gtc": {}}},
                    OTHERS,
                ),
                ("sell_sized_by_quote", _sized_by_quote(side="SELL"), OTHERS),
                (
                    "sell_of_null_size_on_the_arms_product",
                    _sized_by_quote(product_id=C_PAIR, side="SELL", base_size=None),
                    OTHERS,
                ),
                ("stop_buy_sized_by_quote", _sized_by_quote(box="stop_limit_stop_limit_gtc"), OTHERS),
                ("trigger_buy_sized_by_quote", _sized_by_quote(box="trigger_bracket_gtc"), OTHERS),
                (
                    "buy_without_a_configuration",
                    _without(_sized_by_quote(), "order_configuration", "filled_size"),
                    OTHERS,
                ),
                (
                    "buy_of_an_empty_configuration",
                    {**_without(_sized_by_quote(), "filled_size"), "order_configuration": {}},
                    OTHERS,
                ),
                ("no_side_sized_by_quote", _without(_sized_by_quote(), "side"), OTHERS),
                ("null_side_sized_by_quote", _sized_by_quote(side=None), OTHERS),
                ("unknown_side_sized_by_quote", _sized_by_quote(side="UNKNOWN_ORDER_SIDE"), OTHERS),
            ]
        ),
        # A queued row, which rests as an OPEN one does, that the snapshot cannot read in full.
        *(
            _unreadable_row(name, row, whose=OTHERS if name.endswith("_stop_limit_gtd") else ARMS)
            for status in C_QUEUED_STATUSES
            for name, row in _queued_rows_it_cannot_read(status)
        ),
    ]
    return rows


ROWS_IT_CANNOT_READ = pytest.mark.parametrize(("page", "beside", "whose"), _coinbase_rows_it_cannot_read())
ROWS_THAT_MAY_BE_THE_ARMS = pytest.mark.parametrize(
    ("page", "beside", "whose"), [row for row in _coinbase_rows_it_cannot_read() if row.values[2] == ARMS]
)


# ---- a live arm in an isolated home ------------------------------------------------------


@pytest.fixture
def live_home(home, monkeypatch, fresh_keyring, live_capable_release):
    """An isolated ``KRELLBOT_HOME`` for a live tick: the fake keyring, live enabled, the release gate patched."""
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    return home


# The pack enters when close crosses above sma2 and exits when it crosses below.
CROSSING = {
    "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
    "entry": ["close", "crosses_above", "sma2"],
    "exit": ["close", "crosses_below", "sma2"],
    "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 50}},
}


def _arm_live(
    home: Path,
    account: _KrakenAccount | _CoinbaseAccount | _CoinbaseBook,
    *,
    rules: dict = CROSSING,
    bought: bool = True,
) -> None:
    """A live arm on the account's venue and pair, under the operator's grant, that bought QTY at ENTRY_BAR.

    Without ``bought`` it has bought nothing: its journal holds no entry.
    """
    venue, pair = account.venue, account.pair
    write_grant(home, venue=venue, pair=pair)
    pack = {
        "schema_version": 1,
        "id": PACK,
        "version": VERSION,
        "label": "Partial snapshot",
        "author": "krellbot tests",
        "timeframe": "1h",
        **rules,
        "markets": [{"venue": venue, "pair": pair}],
    }
    pack_path = home / "packs" / f"{PACK}.json"
    pack_path.parent.mkdir(parents=True, exist_ok=True)
    pack_path.write_text(json.dumps(pack), encoding="utf-8")
    armed = ArmedPack(
        pack_path=str(pack_path),
        pack_sha256="0" * 64,
        pack_id=PACK,
        pack_version=VERSION,
        venue=venue,
        pair=pair,
        cap=Decimal(100),
        stop=Decimal(5),
        mode="live",
        starting_cash=Decimal(1000),
        requires_license=False,
        armed_at_ts=1,
    )
    save_config(home, Config(armed=[armed]))
    if not bought:
        return
    detail = {"pair": pair, "mode": "live", "reason": "entry", "entry_qty": str(QTY), "exit_qty": "0", "stop_qty": "0"}
    kb_journal.append(
        {
            "ts": 2,
            "kind": "tick",
            "venue": venue,
            "pack": PACK,
            "bar_ts": ENTRY_BAR,
            "detail": {**detail, "entry_coid": account.entry},
        }
    )


def _records(home: Path) -> list[dict]:
    return kb_journal.read_records_lenient(home)


def _files(home: Path) -> dict[str, str]:
    """Each file under ``home`` with its SHA-256, but those any run rewrites whatever it reads.

    The tick lock and Kraken's nonce counter change with every run and every
    private call. The operational store opens before the snapshot; its
    ledger is checked on its own.
    """
    skipped = {"run/kraken.lock", "run/coinbase.lock", "run/kraken.nonce"}
    files: dict[str, str] = {}
    for path in sorted(home.rglob("*")):
        relative = path.relative_to(home).as_posix()
        if path.is_file() and relative not in skipped and not relative.startswith("ops.sqlite"):
            files[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    return files


def _ledger(home: Path) -> list:
    return OperationalStore(home / "ops.sqlite").read_ledger()


def _lock_is_free(home: Path, venue: str) -> bool:
    lock = TickLock(home, venue)
    try:
        return lock.acquire()
    finally:
        lock.release()


def _owned(home: Path, account: _KrakenAccount | _CoinbaseAccount) -> Decimal:
    identity = OwnershipIdentity(pack_id=PACK, venue=account.venue, pair=account.pair, mode="live")
    return project_ownership(home, identity).attributable_qty


def _close(
    home: Path, account: _KrakenAccount | _CoinbaseAccount | _CoinbaseBook, adapter: object
) -> run.ClosePositionResult:
    return run.close_position(
        venue=account.venue,
        pair=account.pair,
        confirmation=account.pair,
        open_venue=lambda _armed: (adapter, lambda _venue, _pair: _bars(HOLD)),
        home=home,
        clock=lambda: NOW,
    )


# ---- the snapshot refuses what it cannot read --------------------------------------------


@SHAPES
def test_a_snapshot_refuses_a_reply_without_its_list_or_with_a_row_it_cannot_read(
    home, venue, listed, reply, refusal, reads
):
    account = ACCOUNTS[venue]()
    account.swap(listed, reply)

    with pytest.raises(RuntimeError, match=re.escape(refusal)):
        account.adapter(home).snapshot()


@SHAPES
def test_a_tick_on_such_a_reply_holds_and_sends_journals_and_saves_nothing(
    live_home, venue, listed, reply, refusal, reads
):
    """The tick stops at its snapshot: only the snapshot's reads are made, and the lock is released."""
    account = ACCOUNTS[venue]()
    _arm_live(live_home, account)
    adapter = account.adapter(live_home)
    account.swap(listed, reply)
    files, records = _files(live_home), _records(live_home)

    with pytest.raises(RuntimeError, match=re.escape(refusal)):
        run.tick(
            venue=venue,
            venue_obj=adapter,
            reader=lambda _venue, _pair: _bars(HOLD),
            home=live_home,
            clock=lambda: NOW + 60,
        )

    assert account.requests() == account.snapshot_reads(reads), "the snapshot's reads, and nothing sent"
    assert _records(live_home) == records, "nothing journaled"
    assert _files(live_home) == files, "nothing saved"
    assert _ledger(live_home) == [], "no intent recorded"
    assert _lock_is_free(live_home, venue), "the tick lock is released"


@SHAPES
def test_a_close_on_such_a_reply_answers_venue_unavailable_before_any_cancel(
    live_home, venue, listed, reply, refusal, reads
):
    """The close's first snapshot refuses, so no stop is read for a cancel, none is cancelled and nothing is sold."""
    del refusal  # every refusal answers the same code
    account = ACCOUNTS[venue]()
    _arm_live(live_home, account)
    adapter = account.adapter(live_home)
    account.swap(listed, reply)
    files, records = _files(live_home), _records(live_home)

    result = _close(live_home, account, adapter)

    assert (result.code, result.ok, result.effect) == ("venue_unavailable", False, "refused")
    assert account.requests() == account.snapshot_reads(reads), "the snapshot's reads, and nothing sent"
    assert (_records(live_home), _files(live_home), _ledger(live_home)) == (records, files, [])
    assert _owned(live_home, account) == QTY
    assert _lock_is_free(live_home, venue)


# ---- Coinbase: a row the snapshot cannot read is counted as unread, never read as gone ----


@ROWS_IT_CANNOT_READ
def test_a_coinbase_snapshot_counts_a_row_it_cannot_read_as_unread_and_reads_the_rest_as_before(page, beside, whose):
    """The row is no open order and is counted as unread; the rest of the account reads as the healthy one does.

    The snapshot still reads every list, and links the fill it lists to its order.
    """
    del whose  # whoever's it may be, the snapshot reads it the same
    account = _CoinbaseAccount()
    account.swap("open_orders", page)

    truth = account.adapter().snapshot()

    healthy = dict(zip(("arm", "hand"), _healthy("coinbase").open_orders, strict=True))
    [row] = [row for row in page["orders"] if row not in (_arm_stop(), _hand_stop())]
    expected = replace(
        _healthy("coinbase"), open_orders=[healthy[kept] for kept in beside], unread=(_who_it_may_be(row),)
    )
    assert _as_read("coinbase", truth) == _as_read("coinbase", expected)
    assert account.requests() == [*C_READS, C_LOOKUP]


@ROWS_IT_CANNOT_READ
@pytest.mark.usefixtures("live_capable_release")
def test_after_such_a_snapshot_the_arms_stop_read_refuses_a_row_that_may_be_the_arms_and_reads_past_anyone_elses(
    page, beside, whose
):
    """The read an exit's or a close's cancel starts with goes by what the snapshot could not read.

    A row that may be the arm's refuses it before it reads anything, whether
    or not its own List Orders read would list that row: it could be the
    arm's stop. Someone else's row does not: the read finds the arm's stop.
    """
    del beside
    account = _CoinbaseAccount()
    account.swap("open_orders", page)
    adapter = account.adapter()
    adapter.snapshot()
    read = len(account.calls)

    if whose == ARMS:
        with pytest.raises(RuntimeError, match="coinbase listed a resting order it cannot read"):
            adapter.own_stops(C_PAIR, {C_ENTRY})
        assert len(account.calls) == read, "refused before it reads"
    else:
        assert [order.coid for order in adapter.own_stops(C_PAIR, {C_ENTRY})] == [f"{C_ENTRY}_stop"]


# ---- what the snapshot can read reads as before ------------------------------------------

EMPTY = {
    ("kraken", "balances"): {"error": [], "result": {}},
    ("kraken", "open_orders"): {"error": [], "result": {"open": {}}},
    ("kraken", "recent_fills"): {"error": [], "result": {"trades": {}, "count": 0}},
    ("coinbase", "balances"): _accounts(),
    ("coinbase", "open_orders"): _orders_page([]),
    ("coinbase", "recent_fills"): {"fills": [], "cursor": ""},
}


@pytest.mark.parametrize(("venue", "listed"), sorted(EMPTY), ids=[f"{v}-{listed}" for v, listed in sorted(EMPTY)])
def test_an_empty_list_still_reads_as_empty(home, venue, listed):
    account = ACCOUNTS[venue]()
    account.swap(listed, EMPTY[venue, listed])

    truth = account.adapter(home).snapshot()

    assert _as_read(venue, truth) == _as_read(venue, replace(_healthy(venue), **{listed: []}))


@pytest.mark.parametrize("venue", sorted(ACCOUNTS))
def test_a_healthy_reply_reads_exactly_as_before(home, venue):
    truth = ACCOUNTS[venue]().adapter(home).snapshot()

    assert _as_read(venue, truth) == _as_read(venue, _healthy(venue))


@pytest.mark.parametrize("trades", [True, False], ids=["a_trade_to_link", "no_trade"])
def test_a_healthy_kraken_snapshot_reads_each_list_once(home, trades):
    """Query Orders Info is read only for an order a listed trade names."""
    account = _KrakenAccount(trades=trades)

    account.adapter(home).snapshot()

    assert account.requests() == K_READS + (["QueryOrders"] if trades else [])


@pytest.mark.parametrize("fills", [True, False], ids=["a_fill_to_link", "no_fill"])
def test_a_healthy_coinbase_snapshot_reads_each_list_once(fills):
    """One List Orders page holds every open order here; ``order_ids`` is read only for a listed fill's order."""
    account = _CoinbaseAccount(fills=fills)

    account.adapter().snapshot()

    assert account.requests() == C_READS + ([C_LOOKUP] if fills else [])


# ---- Coinbase: the open rows the snapshot keeps --------------------------------------------

PLAIN_BUYS_IT_CANNOT_SIZE = [
    pytest.param(_sized_by_quote(), id="limit_buy_on_another_product"),
    pytest.param(_sized_by_quote(base_size=None), id="limit_buy_of_null_size"),
    pytest.param(_sized_by_quote(box="market_market_ioc"), id="market_buy"),
    pytest.param(_sized_by_quote(product_id=C_PAIR), id="limit_buy_on_the_arms_product"),
    pytest.param(_sized_by_quote(base_size="Infinity"), id="limit_buy_of_no_finite_size"),
]


@pytest.mark.parametrize("row", PLAIN_BUYS_IT_CANNOT_SIZE)
def test_coinbase_snapshot_counts_an_open_buy_it_cannot_size_that_names_no_stop_as_unread(row):
    """Such a buy is read as any OPEN row the snapshot cannot size is, whatever its side or type: as unread.

    It is not left out unseen on the ground that no reader of the snapshot's
    open orders counts a buy without a stop price: it is counted
    (``unread``), so a live tick holds its entries while it rests, and
    it is never sized. The rest of the account reads as the healthy one does.
    """
    account = _CoinbaseAccount()
    account.swap("open_orders", _orders_page([_arm_stop(), row, _hand_stop()]))

    truth = account.adapter().snapshot()

    expected = replace(_healthy("coinbase"), unread=(_who_it_may_be(row),))
    assert _as_read("coinbase", truth) == _as_read("coinbase", expected)
    assert account.requests() == [*C_READS, C_LOOKUP]


def test_coinbase_snapshot_keeps_an_open_buy_it_can_size():
    buy = order_record(
        client_order_id="person-buy", status="OPEN", filled_size="0", base_size="2", product_id="ETH-USD"
    )
    account = _CoinbaseAccount()
    account.swap("open_orders", _orders_page([_arm_stop(), buy, _hand_stop()]))

    truth = account.adapter().snapshot()

    healthy = _healthy("coinbase").open_orders
    kept = OpenOrder(
        id="order-person-buy", coid="person-buy", pair="ETH-USD", side="buy", qty=Decimal(2), filled_qty=Decimal(0)
    )
    assert truth.open_orders == [healthy[0], kept, healthy[1]]


def test_coinbase_snapshot_leaves_out_the_final_rows_of_its_order_list():
    """A row of a final status is no open order, and is left out before it is read."""
    filled = order_record(
        client_order_id="person-filled", status="FILLED", filled_size="2", base_size="2", product_id=C_PAIR
    )
    cancelled = {**_coinbase_stop("person-cancelled", "lots", "5.50"), "status": "CANCELLED"}
    account = _CoinbaseAccount()
    account.swap("open_orders", _orders_page([_arm_stop(), filled, cancelled, _hand_stop()]))

    truth = account.adapter().snapshot()

    assert _as_read("coinbase", truth) == _as_read("coinbase", _healthy("coinbase"))


@pytest.mark.parametrize("product", ["ETH-USD", C_PAIR], ids=["on_another_product", "on_the_arms_product"])
def test_a_live_coinbase_tick_runs_beside_the_persons_buy_it_cannot_size(live_home, product):
    """The person's quote-sized buy rests beside the arm's stop, and on a bar without a signal the arm ticks."""
    account = _CoinbaseAccount()
    _arm_live(live_home, account)
    account.swap("open_orders", _orders_page([_arm_stop(), _sized_by_quote(product_id=product), _hand_stop()]))
    records = _records(live_home)

    run.tick(
        venue="coinbase",
        venue_obj=account.adapter(),
        reader=lambda _venue, _pair: _bars(HOLD),
        home=live_home,
        clock=lambda: NOW + 60,
    )

    ticked = [(record["kind"], record["pack"], record["bar_ts"]) for record in _records(live_home)[len(records) :]]
    assert ticked == [("tick", PACK, 3 * H)]
    assert [request for request in account.requests() if not request.startswith("GET ")] == [], "nothing sent"
    assert _owned(live_home, account) == QTY
    assert _lock_is_free(live_home, "coinbase")


# ---- Coinbase: a row is read by its status and the size its configuration gives -----------

# A row whose status the snapshot cannot read is counted as unread through
# ``_coinbase_rows_it_cannot_read``, and so is a row of a status that is not final that it
# cannot size, whatever its side or type, and a queued one it cannot read in full. A row of a
# final status is left out (``test_coinbase_snapshot_skips_a_final_status_before_size_validation``).


def _status_account(row: dict) -> _CoinbaseAccount:
    """The healthy account, whose snapshot's List Orders read lists ``row`` and the person's stop."""
    account = _CoinbaseAccount()
    account.swap("open_orders", _orders_page([row, _hand_stop()]))
    return account


@pytest.mark.parametrize("status", ["OPEN", "open"])
def test_a_coinbase_snapshot_reads_an_open_row_as_before(status):
    """An OPEN row is an open order, its ``status`` read without regard to case as before."""
    account = _status_account({**_arm_stop(), "status": status})

    truth = account.adapter().snapshot()

    assert _as_read("coinbase", truth) == _as_read("coinbase", _healthy("coinbase"))
    assert account.requests() == [*C_READS, C_LOOKUP]


@pytest.mark.parametrize("status", [*C_QUEUED_STATUSES, "cancel_queued"])
def test_a_coinbase_snapshot_reads_a_queued_row_as_an_open_order(status):
    """A row of the arm's stop listed queued is an open order, read as the same row listed OPEN is.

    Its ``status`` is read without regard to case. Left out, the arm's stop
    would read as missing, and the base Coinbase holds for it as no one's.
    """
    account = _status_account({**_arm_stop(), "status": status})

    truth = account.adapter().snapshot()

    assert _as_read("coinbase", truth) == _as_read("coinbase", _healthy("coinbase"))
    assert account.requests() == [*C_READS, C_LOOKUP]


# ---- Coinbase: a queued stop of the arm's rests as an OPEN one does -----------------------

C_ORDERS_PATH = "/api/v3/brokerage/orders"
C_CANCEL_PATH = "/api/v3/brokerage/orders/batch_cancel"
C_EDIT_PATH = "/api/v3/brokerage/orders/edit"
C_FINAL = frozenset({"FILLED", "CANCELLED", "EXPIRED", "FAILED"})
C_DOCUMENTED = C_FINAL | frozenset(C_RESTING_STATUSES)  # every status List Orders documents
C_FILTERS = (("product_ids", "product_id"), ("order_status", "status"), ("order_ids", "order_id"))
C_PRICE = Decimal(10)  # what a market order executes at on the book below
# Entry, exit and stop as the DCA starter (``src/krellbot/packs/modes/mode-dca.json``) has them:
# the entry is true on every bar, and the stop it rests is 15% under the close of 10.
C_ALWAYS = {
    "indicators": {"anchor": {"fn": "sma", "src": "close", "len": 2}},
    "entry": {"all": [["close", ">", 0], ["anchor", ">", 0]]},
    "exit": ["close", "<=", 0],
    "risk": {"max_account_pct": 5, "stop": {"type": "pct", "pct": 15}},
}
C_FLAT = ("10", "10", "10", "10")  # the always-true entry is true on bar 3, as on every bar
C_ALWAYS_STOP = "8.50"  # the stop the always-true entry rested, which no bar of C_FLAT raises
EXIT = (*HOLD, "10")  # the crossing pack exits on bar 4
AFTER = (*EXIT, "10")  # bar 5 neither enters nor exits


class _CoinbaseBook(FakeCoinbaseTransport):
    """A Coinbase account whose List Accounts says what its resting orders hold.

    ``totals`` is what each currency's account holds in all. List Accounts
    answers ``available_balance`` and ``hold``: the base each sell that is not
    final has left to sell is held, whatever its status. That Coinbase holds
    a queued order's base is how this file reads ``hold``'s documented
    meaning; nothing here checks it against the live API. List Orders applies
    the ``product_ids``, ``order_status`` and ``order_ids`` filters, as
    Coinbase documents them, so a read for ``order_status=OPEN`` alone lists
    no queued order. List Fills lists ``fill_rows``. Create Order goes by the
    product it names: it rests a stop-limit sell as OPEN, and a market order
    executes in full at ``C_PRICE``, moves the product's base and USD and
    adds a fill. Cancel Orders answers one ``results`` entry per order, as
    the shared fake does: a listed order that is not final has its cancel
    submitted and becomes CANCELLED, or, with ``cancel_stays_queued``,
    CANCEL_QUEUED, as a cancel Coinbase has not applied yet. Edit Order moves
    a resting stop's trigger. Any other request fails the test. Every call is
    recorded.

    A row whose ``status`` is not one List Orders documents (left out, null or
    unknown) is listed by every read, whatever statuses it asks for, as a
    reply that carries one would list it. ``unread_holds`` says what Coinbase
    holds for each row whose size this book cannot read from its
    configuration, by ``order_id``. A row whose ``client_order_id`` is in
    ``snapshot_only`` is listed only by reads that name no product (the
    snapshot's, and the ``order_ids`` lookup): the read of the product's
    resting orders does not list it.
    """

    venue, pair, entry = "coinbase", C_PAIR, C_ENTRY

    def __init__(self, rows: list[dict]) -> None:
        super().__init__(
            product={
                "product_id": C_PAIR,
                "base_increment": "0.00000001",
                "quote_increment": "0.01",
                "base_min_size": "0.00000001",
                "quote_min_size": "1",
                "price": str(C_PRICE),
            }
        )
        self.rows = copy.deepcopy(rows)
        self.totals = {"USD": Decimal(1000), C_BASE: QTY}
        self.fill_rows: list[dict] = []
        self.cancel_stays_queued = False
        self.unread_holds: dict[str, Decimal] = {}
        self.snapshot_only: set[str] = set()

    def held(self, currency: str) -> Decimal:
        """What Coinbase holds of ``currency``: what each sell on it that is not final has left to sell."""
        held = Decimal(0)
        for row in self.rows:
            on = str(row.get("product_id")).partition("-")[0]
            if row.get("status") in C_FINAL or row.get("side") != "SELL" or on != currency:
                continue
            if row["order_id"] in self.unread_holds:
                held += self.unread_holds[row["order_id"]]
                continue
            [box] = row["order_configuration"].values()
            held += Decimal(box["base_size"]) - Decimal(row.get("filled_size") or "0")
        return held

    def _listed(self, row: dict, query: dict[str, list[str]]) -> bool:
        """Whether List Orders lists ``row`` for ``query``; see the class docstring."""
        if "product_ids" in query and row.get("client_order_id") in self.snapshot_only:
            return False
        for name, field in C_FILTERS:
            if name not in query or (name == "order_status" and row.get(field) not in C_DOCUMENTED):
                continue
            if row.get(field) not in query[name]:
                return False
        return True

    def available(self, currency: str) -> Decimal:
        return self.totals.get(currency, Decimal(0)) - self.held(currency)

    def get(self, url: str, headers: dict[str, str]) -> object:
        split = urllib.parse.urlsplit(url)
        query = urllib.parse.parse_qs(split.query)
        if split.path == C_ACCOUNTS:
            accounts = [_coinbase_account(c, str(self.available(c)), str(self.held(c))) for c in sorted(self.totals)]
            reply: object = _accounts(*accounts)
        elif split.path == C_LIST_ORDERS:
            reply = _orders_page([row for row in self.rows if self._listed(row, query)])
        elif split.path == C_FILLS_PATH:
            reply = {"fills": self.fill_rows, "cursor": ""}
        else:
            return super().get(url, headers)
        self.calls.append(CoinbaseCall(method="GET", url=url, headers=dict(headers)))
        return copy.deepcopy(reply)

    def post(self, url: str, body: dict, headers: dict[str, str]) -> dict:
        self.calls.append(CoinbaseCall(method="POST", url=url, headers=dict(headers), body=copy.deepcopy(body)))
        if url == f"{COINBASE_URL}{C_CANCEL_PATH}":
            return {"results": [self._cancel(str(order_id)) for order_id in body["order_ids"]]}
        if url == f"{COINBASE_URL}{C_ORDERS_PATH}":
            return self._create(body)
        if url == f"{COINBASE_URL}{C_EDIT_PATH}":
            [row] = [row for row in self.rows if row["order_id"] == body["order_id"]]
            row["order_configuration"]["stop_limit_stop_limit_gtc"]["stop_price"] = body["stop_price"]
            return {"success": True}
        raise AssertionError(f"the book answers no POST to {url}")

    def _cancel(self, order_id: str) -> dict:
        row = next((row for row in self.rows if row["order_id"] == order_id), None)
        if row is None or row["status"] in C_FINAL:
            return {"success": False, "failure_reason": "UNKNOWN_CANCEL_ORDER", "order_id": order_id}
        row["status"] = "CANCEL_QUEUED" if self.cancel_stays_queued else "CANCELLED"
        return {"success": True, "failure_reason": "UNKNOWN_CANCEL_FAILURE_REASON", "order_id": order_id}

    def _create(self, body: dict) -> dict:
        coid, side, product = body["client_order_id"], body["side"], body["product_id"]
        base = product.partition("-")[0]
        [(kind, box)] = body["order_configuration"].items()
        size = Decimal(box["base_size"])
        accepted = {"order_id": f"order-{coid}", "product_id": product, "side": side, "client_order_id": coid}
        if kind == "stop_limit_stop_limit_gtc":
            self.rows.append(
                order_record(
                    client_order_id=coid,
                    status="OPEN",
                    filled_size="0",
                    base_size=box["base_size"],
                    product_id=product,
                    side="SELL",
                    stop_price=box["stop_price"],
                )
            )
            return {"success": True, "success_response": accepted}
        short = size > self.available(base) if side == "SELL" else size * C_PRICE > self.available("USD")
        if short:
            return _documented("coinbase", "insufficient_funds")
        row = order_record(
            client_order_id=coid,
            status="FILLED",
            filled_size=str(size),
            base_size=str(size),
            product_id=product,
            side=side,
        )
        self.rows.append(row)
        sign = Decimal(1) if side == "BUY" else Decimal(-1)
        self.totals[base] = self.totals.get(base, Decimal(0)) + sign * size
        self.totals["USD"] -= sign * size * C_PRICE
        self.fill_rows.append(
            {
                "entry_id": f"fill-{row['order_id']}",
                "trade_id": f"trade-{row['order_id']}",
                "order_id": row["order_id"],
                "trade_time": "2026-11-26T10:00:00Z",
                "trade_type": "FILL",
                "price": str(C_PRICE),
                "size": str(size),
                "commission": "0.01",
                "product_id": product,
                "side": side,
            }
        )
        return {"success": True, "success_response": {**accepted, "status": "FILLED"}}

    def adapter(self, home: Path | None = None) -> CoinbaseVenue:
        del home  # Coinbase keeps nothing under the home
        return CoinbaseVenue(
            COINBASE_KEY, COINBASE_SECRET, self, product_id=C_PAIR, now_fn=lambda: NOW, nonce_fn=lambda: "aa" * 16
        )

    def requests(self) -> list[str]:
        """Each call made, as ``<method> <path and query>``."""
        return [f"{call.method} {call.url.removeprefix(COINBASE_URL)}" for call in self.calls]

    def sent(self) -> list[tuple[str, object]]:
        """Each request that writes, in turn: a cancel and its order ids, an edit and its new trigger price,
        or an order (stop, buy or sell) and its size."""
        out: list[tuple[str, object]] = []
        for call in self.calls:
            if call.method != "POST" or call.body is None:
                continue
            if call.url.endswith(C_CANCEL_PATH):
                out.append(("cancel", list(call.body["order_ids"])))
                continue
            if call.url.endswith(C_EDIT_PATH):
                out.append(("edit", Decimal(call.body["stop_price"])))
                continue
            [(kind, box)] = call.body["order_configuration"].items()
            out.append(("stop" if "stop" in kind else call.body["side"].lower(), Decimal(box["base_size"])))
        return out

    def status_of(self, client_order_id: str) -> str:
        [status] = [row["status"] for row in self.rows if row["client_order_id"] == client_order_id]
        return status


def _book(status: str, *, stop: str = "6.00", sold: str = "0") -> _CoinbaseBook:
    """The arm's entry of QTY, and its stop for all of it listed ``status``, which has sold ``sold`` of it.

    Coinbase holds for the stop what it has left to sell, which is all the
    base the account has left.
    """
    entry = order_record(
        client_order_id=C_ENTRY, status="FILLED", filled_size=str(QTY), base_size=str(QTY), product_id=C_PAIR
    )
    stop_row = {**_coinbase_stop(f"{C_ENTRY}_stop", str(QTY), stop), "status": status, "filled_size": sold}
    book = _CoinbaseBook([entry, stop_row])
    book.totals[C_BASE] = QTY - Decimal(sold)
    return book


def _book_tick(home: Path, book: _CoinbaseBook, closes: tuple[str, ...]) -> dict:
    """Tick the live arm over ``closes``; the detail it journaled for the last bar."""
    assert (
        run.tick(
            venue="coinbase",
            venue_obj=book.adapter(),
            reader=lambda _venue, _pair: _bars(closes),
            home=home,
            clock=lambda: NOW + 60,
        )
        == 0
    )
    [record] = [
        record
        for record in _records(home)
        if record.get("kind") == "tick"
        and record.get("pack") == PACK
        and record.get("bar_ts") == (len(closes) - 1) * H
        and "resolved_coid" not in record["detail"]
    ]
    return record["detail"]


WAYS_OUT = pytest.mark.parametrize("way_out", ["exit", "close"])


def test_the_coinbase_snapshot_asks_list_orders_for_every_status_that_is_not_final():
    """The snapshot's List Orders read names each status that is not final, once, as an ``order_status``.

    List Orders lists only the statuses a read asks for, so a read for OPEN
    alone would list no stop of the arm's that is queued. The read names no
    product: it lists the whole account's orders.
    """
    account = _CoinbaseAccount()

    account.adapter().snapshot()

    reads = [urllib.parse.urlsplit(call.url) for call in account.calls]
    asked = [urllib.parse.parse_qs(read.query) for read in reads if read.path == C_LIST_ORDERS]
    [query] = [query for query in asked if "order_ids" not in query]  # the other is the fill's order lookup
    assert sorted(query) == ["order_status"]
    assert sorted(query["order_status"]) == sorted(C_RESTING_STATUSES)


@pytest.mark.parametrize("sold", ["0", "2"])
@pytest.mark.parametrize("status", C_RESTING_STATUSES)
def test_the_base_coinbase_holds_for_the_arms_stop_is_the_arms_in_every_resting_status(status, sold):
    """List Orders lists the arm's stop ``status`` because the snapshot asks for it, and Coinbase holds for it
    what it has left to sell: QTY, or QTY less the 2 it sold. None of the base is available."""
    book = _book(status, sold=sold)
    adapter = book.adapter()

    truth = adapter.snapshot()

    left = QTY - Decimal(sold)
    assert adapter.held_by_own_stops(truth, C_PAIR, base=C_BASE, own={C_ENTRY}) == left
    assert [order.coid for order in truth.open_orders] == [f"{C_ENTRY}_stop"]
    assert {balance.asset: (balance.free, balance.locked) for balance in truth.balances}[C_BASE] == (0, left)
    assert book.requests() == C_READS, "List Orders is asked for every status that is not final"


@pytest.mark.parametrize("status", C_RESTING_STATUSES)
def test_an_entry_true_on_every_bar_sends_nothing_while_the_arms_stop_rests_in_any_resting_status(live_home, status):
    """What Coinbase holds for the arm's stop is the arm's, whatever the stop's status.

    So the arm owns QTY and its entry, true on every bar as the DCA starter's
    is, buys nothing more; the stop the snapshot lists rests, so no second
    stop is sent; and it is already at the price the pack's stop rule gives,
    so it is not edited.
    """
    book = _book(status, stop=C_ALWAYS_STOP)
    _arm_live(live_home, book, rules=C_ALWAYS)

    detail = _book_tick(live_home, book, C_FLAT)

    assert (detail["reason"], detail["entry_qty"], Decimal(detail["owned_qty_after"])) == ("entry", "0", QTY)
    assert book.sent() == [], "no entry, no second stop, no edit of the arm's stop"
    assert book.status_of(f"{C_ENTRY}_stop") == status


@WAYS_OUT
@pytest.mark.parametrize("status", C_RESTING_STATUSES)
def test_an_exit_or_close_cancels_the_arms_stop_in_any_resting_status_and_then_sells_once(live_home, status, way_out):
    """The exit on the pack's exit bar, or Close, cancels the arm's stop, confirms it is gone, then sells QTY once."""
    book = _book(status)
    _arm_live(live_home, book)

    if way_out == "exit":
        detail = _book_tick(live_home, book, EXIT)
        assert (detail["reason"], detail["intent_refused"]) == ("exit", None)
    else:
        result = _close(live_home, book, book.adapter())
        assert (result.code, result.ok, result.requested_qty) == ("close_pending", True, QTY)

    assert book.sent() == [("cancel", [f"order-{C_ENTRY}_stop"]), ("sell", QTY)], "the stop goes first; one sale"
    assert (book.status_of(f"{C_ENTRY}_stop"), book.totals[C_BASE]) == ("CANCELLED", 0)


@WAYS_OUT
@pytest.mark.parametrize("status", C_RESTING_STATUSES)
def test_nothing_is_sold_while_the_arms_stop_still_rests_after_its_cancel_whatever_its_status(
    live_home, status, way_out
):
    """Coinbase submits the cancel but has not applied it: the stop rests CANCEL_QUEUED and can still sell.

    The exit holds and Close answers ``stop_cancel_failed``, as for a stop
    listed OPEN. The next tick still reads the stop as resting and what
    Coinbase holds for it as the arm's: it sends nothing, no sale, no second
    stop and no cancel.
    """
    book = _book(status)
    book.cancel_stays_queued = True
    _arm_live(live_home, book)

    if way_out == "exit":
        detail = _book_tick(live_home, book, EXIT)
        assert (detail["reason"], detail["intent_refused"], detail["exit_qty"]) == ("exit", run.STOP_CANCEL_FAILED, "0")
    else:
        assert _close(live_home, book, book.adapter()).code == run.STOP_CANCEL_FAILED
    assert book.sent() == [("cancel", [f"order-{C_ENTRY}_stop"])], "one cancel, and no sale under the stop"
    assert book.status_of(f"{C_ENTRY}_stop") == "CANCEL_QUEUED"

    detail = _book_tick(live_home, book, AFTER)

    assert (detail["intent_refused"], detail["stop_cancel_pending"]) == (run.STOP_CANCEL_UNRECONCILED, True)
    assert Decimal(detail["owned_qty_after"]) == QTY
    assert book.sent() == [("cancel", [f"order-{C_ENTRY}_stop"])], "nothing more is cancelled, sold or rested"
    assert book.totals[C_BASE] == QTY


# ---- Coinbase reads every page of open orders, and no more than five ---------------------


@pytest.mark.parametrize("pages", [2, 3, 5])
def test_coinbase_reads_open_orders_page_by_page_until_has_next_is_false(pages):
    rows = _person_stops(pages)
    account = _CoinbaseAccount()
    account.open_pages = [
        _orders_page([row], cursor=f"page-{n + 2}" if n + 1 < pages else "") for n, row in enumerate(rows)
    ]

    truth = account.adapter().snapshot()

    assert [order.coid for order in truth.open_orders] == [row["client_order_id"] for row in rows]
    assert account.open_reads() == [f"GET {C_RESTING}"] + [
        f"GET {C_RESTING}&cursor=page-{n}" for n in range(2, pages + 1)
    ]


def test_coinbase_reads_150_open_orders_listed_100_a_page_in_two_requests():
    rows = _person_stops(150)
    account = _CoinbaseAccount()
    account.open_pages = [_orders_page(rows[:100], cursor="page-2"), _orders_page(rows[100:])]

    truth = account.adapter().snapshot()

    assert len(truth.open_orders) == 150
    assert account.requests() == [*C_READS[:2], f"GET {C_RESTING}&cursor=page-2", C_READS[2], C_LOOKUP]


@pytest.mark.parametrize("then", ["the_list_ends", "the_list_goes_on"])
@pytest.mark.parametrize("status", C_QUEUED_STATUSES)
def test_a_queued_stop_of_the_arms_shares_the_five_pages_of_the_snapshots_one_list(status, then):
    """Queued orders get no pages of their own: one read lists every status that is not final, five pages at most.

    The arm's stop, listed ``status`` on the fifth page, is read, and what it
    has left is the arm's. A list that goes on after that page is refused, as
    any list longer than five pages is, with no sixth read.
    """
    account = _CoinbaseAccount()
    account.open_pages = [_FilteredPage(_orders_page([], cursor=f"page-{n}")) for n in range(2, 6)]
    last = _orders_page([{**_arm_stop(), "status": status}], cursor="page-6" if then == "the_list_goes_on" else "")
    account.open_pages.append(_FilteredPage(last))
    venue = account.adapter()

    if then == "the_list_goes_on":
        with pytest.raises(RuntimeError, match="coinbase lists more orders than krellbot reads"):
            venue.snapshot()
    else:
        truth = venue.snapshot()
        assert venue.held_by_own_stops(truth, C_PAIR, base=C_BASE, own={C_ENTRY}) == QTY
    assert account.open_reads() == [f"GET {C_RESTING}"] + [f"GET {C_RESTING}&cursor=page-{n}" for n in range(2, 6)]


@pytest.mark.parametrize("after", ["the_list_goes_on", "the_list_then_ends"])
def test_coinbase_refuses_an_open_order_page_that_gives_a_cursor_again(after):
    """Reading on would list the same orders again, or read to the five-page bound for nothing."""
    account = _CoinbaseAccount()
    again = _orders_page(_person_stops(1), cursor="c-1")
    rest = [again] * 4 if after == "the_list_goes_on" else [_orders_page(_person_stops(1))]
    account.open_pages = [_orders_page([_arm_stop()], cursor="c-1"), again, *rest]

    with pytest.raises(RuntimeError, match="coinbase gave an order-list cursor it gave before"):
        account.adapter().snapshot()

    assert account.open_reads() == [f"GET {C_RESTING}", f"GET {C_RESTING}&cursor=c-1"]


def test_coinbase_refuses_an_open_order_cursor_that_comes_back_after_another():
    """A cursor is checked against every cursor an earlier page gave, not only the last one."""
    account = _CoinbaseAccount()
    account.open_pages = [_orders_page(_person_stops(1), cursor=cursor) for cursor in ("c-a", "c-b", "c-a", "c-b")]
    account.open_pages.append(_orders_page([]))

    with pytest.raises(RuntimeError, match="coinbase gave an order-list cursor it gave before"):
        account.adapter().snapshot()

    assert account.open_reads() == [f"GET {C_RESTING}", f"GET {C_RESTING}&cursor=c-a", f"GET {C_RESTING}&cursor=c-b"]


CURSORS = [
    pytest.param("AZaz09-._~", "AZaz09-._~", id="unreserved_as_it_is"),
    pytest.param("a b&c#d+e%f=g/h", "a%20b%26c%23d%2Be%25f%3Dg%2Fh", id="reserved_percent_encoded"),
    pytest.param("café", "caf%C3%A9", id="non_ascii_percent_encoded"),
]


def _cursor_read(read: str, account: _CoinbaseAccount, cursor: str) -> object:
    """Read ``read`` over two List Orders pages, the first of which gives ``cursor``."""
    venue = account.adapter()
    if read == "snapshot":
        account.open_pages = [_orders_page([_arm_stop()], cursor=cursor), _orders_page([_hand_stop()])]
        return venue.snapshot()
    if read == "own_stops":
        account.stop_pages = [_orders_page([_arm_stop()], cursor=cursor), _orders_page([])]
        return venue.own_stops(C_PAIR, {C_ENTRY})
    account.stop_pages = [_orders_page([], cursor=cursor), _orders_page([account.records[f"order-{C_ENTRY}"]])]
    return venue.order_by_coid(C_ENTRY)


@pytest.mark.parametrize("read", ["snapshot", "own_stops", "order_by_coid"])
@pytest.mark.parametrize(("cursor", "sent"), CURSORS)
def test_coinbase_sends_an_order_list_cursor_back_as_one_query_value(read, cursor, sent):
    """The snapshot, the arm's stop read and the order lookup send a page's cursor back percent-encoded.

    A cursor of letters, digits and ``-._~`` goes back as it came. Any other
    character is encoded, so ``http.client`` can send the request and the
    query reads back one ``cursor``, the one the page gave: sent raw, a space
    is refused before anything is sent, ``&`` and ``#`` cut the cursor short,
    ``+`` reads as a space and ``%`` starts an escape.
    """
    account = _CoinbaseAccount()

    assert _cursor_read(read, account, cursor) is not None

    pages = [request for request in account.requests() if request.startswith(f"GET {C_LIST_ORDERS}?")]
    pages = [request for request in pages if "order_ids=" not in request]
    assert len(pages) == 2
    assert pages[1] == f"{pages[0]}&cursor={sent}"
    assert urllib.parse.parse_qs(urllib.parse.urlsplit(pages[1]).query)["cursor"] == [cursor]


def test_coinbase_refuses_an_open_order_list_longer_than_five_pages():
    """The sixth page is never read, although the list would end on the seventh."""
    account = _CoinbaseAccount()
    account.open_pages = [_orders_page(_person_stops(1), cursor=f"c-{n}") for n in range(1, 7)] + [_orders_page([])]

    with pytest.raises(RuntimeError, match="coinbase lists more orders than krellbot reads"):
        account.adapter().snapshot()

    assert account.open_reads() == [f"GET {C_RESTING}"] + [f"GET {C_RESTING}&cursor=c-{n}" for n in range(1, 5)]


LATER_PAGE_FAILURES = [
    pytest.param(OSError("connection reset by peer"), OSError, id="unreachable"),
    pytest.param(_documented("coinbase", "no_response"), RuntimeError, id="no_body"),
    pytest.param({"has_next": False, "cursor": ""}, RuntimeError, id="no_list"),
]


@pytest.mark.parametrize(("second_page", "raised"), LATER_PAGE_FAILURES)
def test_coinbase_refuses_an_open_order_list_whose_later_page_fails(second_page, raised):
    account = _CoinbaseAccount()
    account.open_pages = [_orders_page([_arm_stop(), _hand_stop()], cursor="page-2"), second_page]

    with pytest.raises(raised):
        account.adapter().snapshot()

    assert account.open_reads() == [f"GET {C_RESTING}", f"GET {C_RESTING}&cursor=page-2"]


@pytest.mark.parametrize(("second_page", "raised"), LATER_PAGE_FAILURES)
def test_a_close_answers_venue_unavailable_when_a_later_open_order_page_fails(live_home, second_page, raised):
    del raised  # the close answers the same code whatever the page raised
    account = _CoinbaseAccount()
    _arm_live(live_home, account)
    account.open_pages = [_orders_page([_arm_stop(), _hand_stop()], cursor="page-2"), second_page]
    files, records = _files(live_home), _records(live_home)

    result = _close(live_home, account, account.adapter())

    assert (result.code, result.ok, result.effect) == ("venue_unavailable", False, "refused")
    assert account.requests() == [*C_READS[:2], f"GET {C_RESTING}&cursor=page-2"], "nothing cancelled or sold"
    assert (_records(live_home), _files(live_home), _ledger(live_home)) == (records, files, [])
    assert _owned(live_home, account) == QTY


# ---- the arm's own stops: the same refusal of a repeated cursor --------------------------

OWN_STOP_READS = {
    "own_stops": lambda venue: venue.own_stops(C_PAIR, {C_ENTRY}),
    "cancel_stops": lambda venue: venue.cancel_stops(C_PAIR, own={C_ENTRY}),
    "raise_linked_stop": lambda venue: venue.raise_linked_stop(C_PAIR, Decimal(9), order_coids={C_ENTRY}),
}


@pytest.mark.parametrize("after", ["the_list_goes_on", "the_list_then_ends"])
@pytest.mark.parametrize("read", sorted(OWN_STOP_READS))
@pytest.mark.usefixtures("live_capable_release")
def test_a_repeated_cursor_refuses_the_arms_stop_read_before_anything_is_sent(read, after):
    """``own_stops``, ``cancel_stops`` and ``raise_linked_stop`` read the product's resting orders page by page.

    A page that gives a cursor an earlier page gave is refused at that page,
    before anything is sent: reading on would list the arm's stop twice, so
    that a cancel or an edit went out for it twice, or read to the five-page
    bound for nothing.
    """
    account = _CoinbaseAccount()
    again = _orders_page([], cursor="c-1")
    rest = [again] * 4 if after == "the_list_goes_on" else [_orders_page([_arm_stop()])]
    account.stop_pages = [_orders_page([_arm_stop()], cursor="c-1"), again, *rest]

    with pytest.raises(RuntimeError, match="coinbase gave an order-list cursor it gave before"):
        OWN_STOP_READS[read](account.adapter())

    reads = account.requests()
    assert [request.split("?")[0] for request in reads] == [f"GET {C_LIST_ORDERS}"] * 2, "two reads, nothing sent"
    assert "product_ids=" in reads[0]
    assert reads[1] == f"{reads[0]}&cursor=c-1"


# ---- the arm's own stops: the person's buy it cannot size, on the arm's product -----------


@pytest.mark.usefixtures("live_capable_release")
def test_the_raise_refuses_the_persons_buy_it_cannot_size_on_the_arms_product():
    """The raise reads every resting order on the product and refuses one it cannot size, before it edits."""
    account = _CoinbaseAccount()
    account.swap("open_orders", _orders_page([_arm_stop(), _sized_by_quote(product_id=C_PAIR), _hand_stop()]))

    with pytest.raises(RuntimeError, match="coinbase listed a resting order it cannot read"):
        OWN_STOP_READS["raise_linked_stop"](account.adapter())

    assert [request.split("?")[0] for request in account.requests()] == [f"GET {C_LIST_ORDERS}"], (
        "one read, nothing sent"
    )


@pytest.mark.usefixtures("live_capable_release")
def test_the_read_of_the_arms_stops_reads_past_the_persons_buy_it_cannot_size_on_the_arms_product():
    """Its ``client_order_id`` is the person's, so ``own_stops`` finds the arm's stop and leaves the buy unread."""
    account = _CoinbaseAccount()
    account.swap("open_orders", _orders_page([_arm_stop(), _sized_by_quote(product_id=C_PAIR), _hand_stop()]))

    assert [order.coid for order in account.adapter().own_stops(C_PAIR, {C_ENTRY})] == [f"{C_ENTRY}_stop"]
    assert [request.split("?")[0] for request in account.requests()] == [f"GET {C_LIST_ORDERS}"], (
        "one read, nothing sent"
    )


def test_a_close_beside_the_persons_buy_it_cannot_size_on_the_arms_product_sells_what_the_arm_owns(live_home):
    """The close's snapshot counts the buy as unread, its cancel reads past it, and it sells QTY once."""
    book = _book("OPEN")
    book.rows.append(_sized_by_quote(product_id=C_PAIR))
    _arm_live(live_home, book)

    result = _close(live_home, book, book.adapter())

    assert (result.code, result.ok, result.requested_qty) == ("close_pending", True, QTY)
    assert book.sent() == [("cancel", [f"order-{C_ENTRY}_stop"]), ("sell", QTY)]
    assert book.status_of("person-sized-by-quote") == "OPEN", "the person's buy rests as it did"
    assert _lock_is_free(live_home, "coinbase")


# ---- Coinbase: an order it cannot read holds entries, stop repair and raise; exits sell ----

THEIRS = Decimal(7)  # what someone else's sell resting on the arm's product holds of the base
OUTSIDE = Decimal(100)  # base the person holds free on the account, beside the arm's


def _their_sell() -> dict:
    """Someone else's sell resting on the arm's product: a stop-limit GTC for THEIRS, nothing executed."""
    return _coinbase_stop("their-own-order", str(THEIRS), "5.50")


def _without_size(row: dict) -> dict:
    row = copy.deepcopy(row)
    del next(iter(row["order_configuration"].values()))["base_size"]
    return row


def _of_null_status(row: dict) -> dict:
    return {**row, "status": None}


def _without_configuration(row: dict) -> dict:
    return {**_without(row, "order_configuration"), "filled_size": row.get("filled_size") or "0"}


# A resting sell as List Orders may list it so that the snapshot cannot read it: without a size in
# its configuration, with a null status, or without a configuration at all.
UNREADABLE = {"missing_size": _without_size, "null_status": _of_null_status, "no_configuration": _without_configuration}
UNREADABLE_SHAPES = pytest.mark.parametrize("shape", sorted(UNREADABLE))


def _rest_unreadable(book: _CoinbaseBook, row: dict, shape: str) -> None:
    """Rest the sell ``row`` in ``book``, listed as ``shape`` shows it; Coinbase holds what it has left to sell."""
    [box] = row["order_configuration"].values()
    listed = UNREADABLE[shape](row)
    book.rows.append(listed)
    book.unread_holds[listed["order_id"]] = Decimal(box["base_size"]) - Decimal(row.get("filled_size") or "0")


def _unprotected_book() -> _CoinbaseBook:
    """The arm's entry of QTY, with no stop resting: all of it is available."""
    entry = order_record(
        client_order_id=C_ENTRY, status="FILLED", filled_size=str(QTY), base_size=str(QTY), product_id=C_PAIR
    )
    return _CoinbaseBook([entry])


def _detail_at(home: Path, bar_ts: int, *, pack: str = PACK) -> dict:
    """The detail of the tick record the arm of ``pack`` journaled for ``bar_ts``."""
    [record] = [
        record
        for record in _records(home)
        if (record.get("kind"), record.get("pack"), record.get("bar_ts")) == ("tick", pack, bar_ts)
        and "resolved_coid" not in record["detail"]
    ]
    return record["detail"]


def _posts(account: _CoinbaseAccount) -> list[str]:
    return [request for request in account.requests() if request.startswith("POST ")]


@UNREADABLE_SHAPES
def test_someone_elses_sell_coinbase_cannot_read_holds_a_live_entry_and_nothing_is_bought(live_home, shape):
    """The arm holds nothing, and its entry, true on every bar, would buy: it holds instead, and says why.

    The sell may hold base the snapshot cannot see, so the account cannot be
    shown to hold nothing of the arm's. Nothing is bought and no stop rested.
    """
    book = _CoinbaseBook([])
    book.totals[C_BASE] = THEIRS
    _rest_unreadable(book, _their_sell(), shape)
    _arm_live(live_home, book, rules=C_ALWAYS, bought=False)

    detail = _book_tick(live_home, book, C_FLAT)

    assert (detail["reason"], detail["entry_qty"], detail["intent_refused"]) == ("entry", "0", run.OPEN_ORDERS_UNREAD)
    assert book.sent() == [], "nothing bought, no stop rested"


def test_the_same_sell_read_in_full_leaves_the_live_entry_to_buy(live_home):
    book = _CoinbaseBook([_their_sell()])
    book.totals[C_BASE] = THEIRS
    _arm_live(live_home, book, rules=C_ALWAYS, bought=False)

    detail = _book_tick(live_home, book, C_FLAT)

    assert (detail["reason"], detail["intent_refused"]) == ("entry", None)
    assert [kind for kind, _size in book.sent()] == ["buy", "stop"]


@pytest.mark.parametrize("product", ["ETH-USD", C_PAIR], ids=["on_another_product", "on_the_arms_product"])
def test_the_persons_buy_coinbase_cannot_size_holds_a_live_entry_and_nothing_is_bought(live_home, product):
    """The person's buy sized in the quote currency rests: the arm's entry holds, as beside any order it cannot read."""
    book = _CoinbaseBook([_sized_by_quote(product_id=product)])
    book.totals[C_BASE] = Decimal(0)
    _arm_live(live_home, book, rules=C_ALWAYS, bought=False)

    detail = _book_tick(live_home, book, C_FLAT)

    assert (detail["reason"], detail["entry_qty"], detail["intent_refused"]) == ("entry", "0", run.OPEN_ORDERS_UNREAD)
    assert book.sent() == []


@WAYS_OUT
@UNREADABLE_SHAPES
def test_an_exit_or_close_sells_exactly_what_the_arm_owns_beside_someone_elses_sell_coinbase_cannot_read(
    live_home, shape, way_out
):
    """The arm's stop holds all QTY it owns, their sell holds THEIRS, and none of the base is available.

    What Coinbase holds counts for the arm's stop as it would with their sell
    unlisted (``held_by_own_stops``), so the arm owns QTY. The cancel's read of
    the arm's stops reads past their sell, cancels the arm's stop alone and
    confirms it is gone; then QTY is sold once, and nothing is journaled as
    refused. Their sell and what it holds stay as they were.
    """
    book = _book("OPEN")
    book.totals[C_BASE] += THEIRS
    _rest_unreadable(book, _their_sell(), shape)
    _arm_live(live_home, book)

    if way_out == "exit":
        detail = _book_tick(live_home, book, EXIT)
        assert (detail["reason"], detail["intent_refused"]) == ("exit", None)
    else:
        result = _close(live_home, book, book.adapter())
        assert (result.code, result.ok, result.requested_qty) == ("close_pending", True, QTY)

    assert book.sent() == [("cancel", [f"order-{C_ENTRY}_stop"]), ("sell", QTY)], "the arm's stop alone; one sale"
    assert (book.totals[C_BASE], book.held(C_BASE)) == (THEIRS, THEIRS), "their base untouched, still held"


@WAYS_OUT
@pytest.mark.parametrize("free", [OUTSIDE, Decimal(0)], ids=["beside_the_persons_free_base", "holding_all_the_base"])
@pytest.mark.parametrize("listed", ["in_every_read", "in_the_snapshot_only"])
@UNREADABLE_SHAPES
def test_an_exit_or_close_sells_nothing_while_the_arms_own_stop_is_listed_so_it_cannot_be_read(
    live_home, shape, listed, free, way_out
):
    """The arm's stop rests for QTY, listed as ``shape`` shows it, beside ``free`` base the person holds free.

    What Coinbase holds counts for the arm's stops, as the row may be the
    arm's stop holding it (``held_by_own_stops``), so the arm owns QTY even
    with no base free, and the exit and Close go to their cancel. The read of
    the arm's stops it starts with refuses before it reads or sends anything,
    whether its own read would list the stop or only the snapshot did: the
    row may be the arm's stop, still able to sell. Nothing is cancelled or
    sold, and the exit and Close say the stop could not be confirmed
    cancelled.
    """
    book = _book("OPEN")
    _rest_unreadable(book, book.rows.pop(), shape)
    book.totals[C_BASE] += free
    if listed == "in_the_snapshot_only":
        book.snapshot_only.add(f"{C_ENTRY}_stop")
    _arm_live(live_home, book)

    if way_out == "exit":
        detail = _book_tick(live_home, book, EXIT)
        assert (detail["reason"], detail["intent_refused"]) == ("exit", run.STOP_CANCEL_FAILED)
        assert Decimal(detail["owned_qty_after"]) == QTY
    else:
        result = _close(live_home, book, book.adapter())
        assert (result.code, result.ok) == (run.STOP_CANCEL_FAILED, False)

    assert book.sent() == [], "no cancel, no sale"
    assert book.totals[C_BASE] == QTY + free


@UNREADABLE_SHAPES
def test_a_tick_keeps_what_the_arm_owns_and_its_pending_version_while_its_own_stop_is_listed_so_it_cannot_be_read(
    live_home, shape
):
    """The arm's stop holds all QTY the arm owns, listed as ``shape`` shows it, on a bar that neither enters nor exits.

    The arm is not read as owning nothing: what Coinbase holds counts for its
    stops, as the row may be its stop (``held_by_own_stops``). So the tick
    keeps QTY as what it owns, a pack version that waits for the arm to be
    flat keeps waiting, and no other stop is rested beside the row: the tick
    says why. Nothing is sent.
    """
    book = _book("OPEN")
    _rest_unreadable(book, book.rows.pop(), shape)
    _arm_live(live_home, book)
    config = load_config(live_home)
    config.armed[0].pending_version = "2.0.0"
    save_config(live_home, config)

    detail = _book_tick(live_home, book, HOLD)

    [armed] = load_config(live_home).armed
    assert (detail["intent_refused"], Decimal(detail["owned_qty_after"])) == (run.OPEN_ORDERS_UNREAD, QTY)
    assert (armed.owned_qty, armed.pack_version, armed.pending_version) == (QTY, VERSION, "2.0.0")
    assert book.sent() == []


@pytest.mark.parametrize("their_sell", ["listed_so_it_cannot_be_read", "read_in_full"])
def test_a_flat_arm_takes_its_pending_version_only_on_a_tick_whose_snapshot_read_every_order(live_home, their_sell):
    """The arm owns nothing; a version of its pack waits for it to be flat, beside someone else's sell.

    A tick reads what each arm owns from its snapshot, and an order that
    snapshot could not read may hold what an arm owns. So the pending
    version is taken on a tick whose snapshot read every order, and waits on
    a tick whose snapshot could not read one, whoever's it may be.
    """
    book = _CoinbaseBook([])
    book.totals[C_BASE] = THEIRS
    if their_sell == "read_in_full":
        book.rows.append(_their_sell())
    else:
        _rest_unreadable(book, _their_sell(), "missing_size")
    _arm_live(live_home, book, bought=False)
    config = load_config(live_home)
    config.armed[0].pending_version = "2.0.0"
    save_config(live_home, config)

    _book_tick(live_home, book, HOLD)

    [armed] = load_config(live_home).armed
    waits = their_sell == "listed_so_it_cannot_be_read"
    assert armed.owned_qty == 0
    assert (armed.pack_version, armed.pending_version) == ((VERSION, "2.0.0") if waits else ("2.0.0", None))
    assert book.sent() == []


@UNREADABLE_SHAPES
def test_someone_elses_sell_coinbase_cannot_read_holds_the_repair_of_the_arms_stop(live_home, shape):
    """The arm owns QTY with no stop resting, which a tick would repair: it holds instead, and says why.

    The sell could be listed so because it is a stop of the arm's that the
    snapshot cannot read, and a second stop could sell the same units twice.
    """
    book = _unprotected_book()
    book.totals[C_BASE] += THEIRS
    _rest_unreadable(book, _their_sell(), shape)
    _arm_live(live_home, book)

    detail = _book_tick(live_home, book, HOLD)

    assert (detail["intent_refused"], Decimal(detail["owned_qty_after"])) == (run.OPEN_ORDERS_UNREAD, QTY)
    assert book.sent() == [], "no stop rested"


def test_with_every_order_read_the_arms_unprotected_base_gets_its_stop(live_home):
    book = _unprotected_book()
    _arm_live(live_home, book)

    detail = _book_tick(live_home, book, HOLD)

    assert detail["intent_refused"] is None
    assert book.sent() == [("stop", QTY)]


@UNREADABLE_SHAPES
def test_someone_elses_sell_coinbase_cannot_read_holds_the_raise_of_the_arms_stop(live_home, shape):
    """The entry true on every bar puts its stop 15% under the close, 8.50, above the arm's stop at 6.00.

    The tick would raise the arm's stop: it holds instead, and says why.
    """
    book = _book("OPEN")
    book.totals[C_BASE] += THEIRS
    _rest_unreadable(book, _their_sell(), shape)
    _arm_live(live_home, book, rules=C_ALWAYS)

    detail = _book_tick(live_home, book, C_FLAT)

    assert (detail["intent_refused"], Decimal(detail["owned_qty_after"])) == (run.OPEN_ORDERS_UNREAD, QTY)
    assert book.sent() == [], "the arm's stop stays at 6.00"


def test_with_every_order_read_the_arms_stop_is_raised(live_home):
    book = _book("OPEN")
    _arm_live(live_home, book, rules=C_ALWAYS)

    detail = _book_tick(live_home, book, C_FLAT)

    assert detail["intent_refused"] is None
    assert book.sent() == [("edit", Decimal(C_ALWAYS_STOP))]


@UNREADABLE_SHAPES
def test_the_base_a_sell_coinbase_cannot_read_holds_counts_as_an_order_the_snapshot_does_not_list(shape):
    """Their sell is left out of the open orders and counted as unread; the arm's stop counts what it has left.

    That is QTY, as with their sell unlisted: not 0, though what Coinbase
    holds for the sell is not known, and never more than the stop has left.
    """
    book = _book("OPEN")
    book.totals[C_BASE] += THEIRS
    _rest_unreadable(book, _their_sell(), shape)
    adapter = book.adapter()

    truth = adapter.snapshot()

    assert ([order.coid for order in truth.open_orders], truth.unread_orders) == ([f"{C_ENTRY}_stop"], 1)
    assert {balance.asset: (balance.free, balance.locked) for balance in truth.balances}[C_BASE] == (0, QTY + THEIRS)
    assert adapter.held_by_own_stops(truth, C_PAIR, base=C_BASE, own={C_ENTRY}) == QTY


@pytest.mark.parametrize("beside", ["alone", "beside_their_sell_read_in_full"])
@UNREADABLE_SHAPES
def test_the_base_held_while_the_arms_own_stop_cannot_be_read_counts_for_the_arms_stops(shape, beside):
    """The arm's stop holds QTY, listed as ``shape`` shows it: what the arm's stops have left is not known.

    The row may be the arm's stop, so what is left of the hold once the other
    sells listed have taken what they have left counts for the arm's stops:
    QTY, not 0. Their sell, read in full, still takes THEIRS first.
    """
    book = _book("OPEN")
    _rest_unreadable(book, book.rows.pop(), shape)
    if beside == "beside_their_sell_read_in_full":
        book.rows.append(_their_sell())
        book.totals[C_BASE] += THEIRS
    adapter = book.adapter()

    truth = adapter.snapshot()

    assert truth.unread_orders == 1
    assert f"{C_ENTRY}_stop" not in [order.coid for order in truth.open_orders]
    assert adapter.held_by_own_stops(truth, C_PAIR, base=C_BASE, own={C_ENTRY}) == QTY


def test_the_base_held_counts_for_the_arms_stops_beyond_what_they_have_left_only_by_a_snapshot_with_an_order_unread():
    """The count goes by the truth it is given: one that lists no row unread gets no more than the stops left.

    The snapshot could not read the arm's stop, so the arm's stops count for
    its whole hold. Given the same truth without that row, as if it had read
    every order, they count for what the stops it lists have left: none,
    though the adapter's latest snapshot could not read the arm's stop. A
    live tick holds entries, stop repair and raise by what the snapshot it
    reads lists unread, so the arm never owns more by this than that
    snapshot lets it act on.
    """
    book = _book("OPEN")
    _rest_unreadable(book, book.rows.pop(), "missing_size")
    adapter = book.adapter()
    truth = adapter.snapshot()

    assert adapter.held_by_own_stops(truth, C_PAIR, base=C_BASE, own={C_ENTRY}) == QTY
    assert adapter.held_by_own_stops(replace(truth, unread=()), C_PAIR, base=C_BASE, own={C_ENTRY}) == 0


def _listed_unreadable(book: _CoinbaseBook, client_order_id: str) -> None:
    """List the sell ``client_order_id`` names without its size from now on; Coinbase holds what it has left."""
    [index] = [i for i, row in enumerate(book.rows) if row["client_order_id"] == client_order_id]
    _rest_unreadable(book, book.rows.pop(index), "missing_size")


def test_the_arms_stop_a_truth_could_not_read_counts_for_its_hold_though_a_later_snapshot_reads_it_in_full():
    """``held_by_own_stops`` goes by the rows the truth it is given could not read, never by a later snapshot's.

    A tick decides every arm from the snapshot it read, while the exit of
    another arm reads a snapshot of its own after its cancel. The arm's stop
    that the tick's snapshot could not read still counts for what is left of
    that snapshot's hold, though a later snapshot reads it in full: QTY, not 0.
    """
    book = _book("OPEN")
    stop = copy.deepcopy(book.rows[-1])
    _listed_unreadable(book, f"{C_ENTRY}_stop")
    adapter = book.adapter()
    truth = adapter.snapshot()
    book.rows[-1] = stop  # listed in full from now on
    book.unread_holds.clear()
    later = adapter.snapshot()

    assert (truth.unread_orders, later.unread_orders) == (1, 0)
    assert adapter.held_by_own_stops(truth, C_PAIR, base=C_BASE, own={C_ENTRY}) == QTY


def test_a_row_only_a_later_snapshot_could_not_read_counts_nothing_more_for_the_arms_stops():
    """Nor does a later snapshot's row count the hold for the arm's stops in a truth that read them in full.

    The truth reads the arm's stop in full and could not read someone else's
    sell, so the arm's stops count for what they have left: QTY. A later
    snapshot that cannot read the arm's stop leaves that as it is: the whole
    hold, THEIRS with it, never counts for them.
    """
    book = _book("OPEN")
    book.totals[C_BASE] += THEIRS
    _rest_unreadable(book, _their_sell(), "missing_size")
    adapter = book.adapter()
    truth = adapter.snapshot()
    _listed_unreadable(book, f"{C_ENTRY}_stop")
    later = adapter.snapshot()

    assert (truth.unread_orders, later.unread_orders) == (1, 2)
    assert adapter.held_by_own_stops(truth, C_PAIR, base=C_BASE, own={C_ENTRY}) == QTY


@pytest.mark.usefixtures("live_capable_release")
def test_the_cancel_refuses_by_the_rows_its_callers_snapshot_could_not_read_though_a_later_one_reads_them():
    """``cancel_stops`` is given the rows the snapshot its caller read could not read (``unread``).

    While one of them may be the arm's, it refuses before it reads or sends
    anything, though the adapter's latest snapshot read that row in full.
    Rows that are someone else's, by their ``client_order_id`` or their
    product, do not stop it: it cancels the arm's stop.
    """
    book = _book("OPEN")
    stop = copy.deepcopy(book.rows[-1])
    _listed_unreadable(book, f"{C_ENTRY}_stop")
    adapter = book.adapter()
    truth = adapter.snapshot()
    book.rows[-1] = stop  # listed in full from now on
    book.unread_holds.clear()
    adapter.snapshot()
    read = len(book.calls)

    with pytest.raises(RuntimeError, match="coinbase listed a resting order it cannot read"):
        adapter.cancel_stops(C_PAIR, own={C_ENTRY}, unread=truth.unread)
    assert len(book.calls) == read, "refused before it reads"

    theirs = (UnreadOrder(coid="their-own-order", pair=C_PAIR), UnreadOrder(coid=None, pair="ETH-USD"))
    assert adapter.cancel_stops(C_PAIR, own={C_ENTRY}, unread=theirs) == {
        f"order-{C_ENTRY}_stop": (C_ENTRY, Decimal(0))
    }
    assert book.sent() == [("cancel", [f"order-{C_ENTRY}_stop"])]


@ROWS_THAT_MAY_BE_THE_ARMS
def test_a_live_coinbase_exit_holds_and_sends_nothing_beside_a_row_it_cannot_read_that_may_be_the_arms(
    live_home, page, beside, whose
):
    """On the pack's exit bar the exit's cancel starts with the read of the arm's stops, which refuses."""
    del beside, whose
    account = _CoinbaseAccount()
    _arm_live(live_home, account)
    adapter = account.adapter()
    account.swap("open_orders", page)

    tick = run.tick(
        venue="coinbase",
        venue_obj=adapter,
        reader=lambda _venue, _pair: _bars(EXIT),
        home=live_home,
        clock=lambda: NOW + 60,
    )

    assert tick == 0
    detail = _detail_at(live_home, (len(EXIT) - 1) * H)
    assert (detail["reason"], detail["intent_refused"]) == ("exit", run.STOP_CANCEL_FAILED)
    assert _posts(account) == [], "no cancel, no sale"
    assert _owned(live_home, account) == QTY


@ROWS_THAT_MAY_BE_THE_ARMS
def test_a_coinbase_close_sends_nothing_beside_a_row_it_cannot_read_that_may_be_the_arms(
    live_home, page, beside, whose
):
    """Close reaches its cancel, whose read of the arm's stops refuses: ``stop_cancel_failed``, nothing sent."""
    del beside, whose
    account = _CoinbaseAccount()
    _arm_live(live_home, account)
    adapter = account.adapter()
    account.swap("open_orders", page)

    result = _close(live_home, account, adapter)

    assert (result.code, result.ok) == (run.STOP_CANCEL_FAILED, False)
    assert _posts(account) == [], "no cancel, no sale"
    assert _owned(live_home, account) == QTY


@pytest.mark.usefixtures("live_capable_release")
def test_the_arms_stop_read_goes_by_the_latest_snapshot_only():
    """A row the last snapshot could not read refuses the read; once a snapshot reads every row, it no longer does.

    The arm's stop is listed without a size it can read and without a
    product, so the read by product does not list it: only the snapshot saw
    it, and read alone the arm would show no stop.
    """
    account = _CoinbaseAccount()
    account.swap("open_orders", _orders_page([_without(_arm_stop("lots"), "product_id"), _hand_stop()]))
    adapter = account.adapter()
    adapter.snapshot()
    read = len(account.calls)

    with pytest.raises(RuntimeError, match="coinbase listed a resting order it cannot read"):
        adapter.own_stops(C_PAIR, {C_ENTRY})
    assert len(account.calls) == read, "refused before it reads"

    account.swap("open_orders", _orders_page([_arm_stop(), _hand_stop()]))
    adapter.snapshot()

    assert [order.coid for order in adapter.own_stops(C_PAIR, {C_ENTRY})] == [f"{C_ENTRY}_stop"]


@pytest.mark.parametrize("status", [None, "", "UNKNOWN_ORDER_STATUS", "NEW_STATE", 1, "left_out"])
@pytest.mark.parametrize("read", sorted(OWN_STOP_READS))
@pytest.mark.usefixtures("live_capable_release")
def test_the_arms_stop_read_refuses_a_row_of_the_arms_whose_status_it_cannot_read(read, status):
    """A status that proves nothing may be one in which the stop executed: every read refuses and sends nothing.

    No snapshot was read first: the read refuses the row on its own.
    """
    row = _without(_arm_stop(), "status") if status == "left_out" else {**_arm_stop(), "status": status}
    account = _CoinbaseAccount()
    account.stop_pages = [_orders_page([row, _hand_stop()])]

    with pytest.raises(RuntimeError, match="coinbase listed a resting order it cannot read"):
        OWN_STOP_READS[read](account.adapter())

    assert [request.split("?")[0] for request in account.requests()] == [f"GET {C_LIST_ORDERS}"], (
        "one read, nothing sent"
    )


@pytest.mark.parametrize("client", ["left_out", None, "", "   "])
@pytest.mark.parametrize("read", sorted(OWN_STOP_READS))
@pytest.mark.usefixtures("live_capable_release")
def test_the_arms_stop_read_refuses_a_row_it_cannot_read_that_gives_no_client_order_id_it_can_read(read, client):
    """Without a ``client_order_id`` it can read, none or a blank one, a row it cannot read may be the arm's stop.

    Every read refuses it and sends nothing, beside the arm's stop read in
    full: only a ``client_order_id`` that is someone else's lets the read of
    the arm's stops pass over a row it cannot read. No snapshot was read
    first: the read refuses the row on its own.
    """
    row = {**_arm_stop("lots"), "order_id": "order-unnamed"}
    row = _without(row, "client_order_id") if client == "left_out" else {**row, "client_order_id": client}
    account = _CoinbaseAccount()
    account.stop_pages = [_orders_page([_arm_stop(), row, _hand_stop()])]

    with pytest.raises(RuntimeError, match="coinbase listed a resting order it cannot read"):
        OWN_STOP_READS[read](account.adapter())

    assert [request.split("?")[0] for request in account.requests()] == [f"GET {C_LIST_ORDERS}"], (
        "one read, nothing sent"
    )


SOMEONE_ELSES_ROWS_IT_CANNOT_READ = pytest.mark.parametrize(
    "row",
    [
        pytest.param(_sized_by_quote(product_id=C_PAIR), id="buy_it_cannot_size"),
        pytest.param(_sized_by_quote(product_id=C_PAIR, side="SELL", base_size=None), id="sell_it_cannot_size"),
        pytest.param({**_hand_stop(), "status": None}, id="stop_of_a_null_status"),
        pytest.param(_without_configuration(_hand_stop()), id="stop_without_a_configuration"),
    ],
)


@SOMEONE_ELSES_ROWS_IT_CANNOT_READ
@pytest.mark.usefixtures("live_capable_release")
def test_the_raise_refuses_someone_elses_resting_row_on_the_arms_product_it_cannot_read(row):
    """The raise reads every resting row on the product before it edits, and one it cannot read refuses it."""
    account = _CoinbaseAccount()
    account.stop_pages = [_orders_page([_arm_stop(), row])]

    with pytest.raises(RuntimeError, match="coinbase listed a resting order it cannot read"):
        account.adapter().raise_linked_stop(C_PAIR, Decimal(9), order_coids={C_ENTRY})

    assert [request.split("?")[0] for request in account.requests()] == [f"GET {C_LIST_ORDERS}"], (
        "one read, nothing sent"
    )


@SOMEONE_ELSES_ROWS_IT_CANNOT_READ
@pytest.mark.usefixtures("live_capable_release")
def test_the_cancel_reads_past_someone_elses_resting_row_on_the_arms_product_it_cannot_read(row):
    """Its ``client_order_id`` says whose it is: the cancel's read finds the arm's stop and cancels it alone."""
    book = _book("OPEN")
    book.rows.append(row)
    adapter = book.adapter()

    assert [order.coid for order in adapter.own_stops(C_PAIR, {C_ENTRY})] == [f"{C_ENTRY}_stop"]
    assert adapter.cancel_stops(C_PAIR, own={C_ENTRY}) == {f"order-{C_ENTRY}_stop": (C_ENTRY, Decimal(0))}
    assert book.sent() == [("cancel", [f"order-{C_ENTRY}_stop"])]


# ---- Coinbase: two arms on one account, each read from the snapshot its tick read ---------

E_PAIR, E_BASE = "ETH-USD", "ETH"
E_PACK = "partial-snapshot-eth"
E_QTY = Decimal(3)  # what the ETH arm bought at ENTRY_BAR; its stop rests for all of it
E_ENTRY = run.coid_for(
    pack_id=E_PACK, pack_version=VERSION, venue="coinbase", pair=E_PAIR, bar_ts=ENTRY_BAR, intent="entry"
)
E_HOLD = (*HOLD, "14")  # bar 4 neither enters nor exits


class _TwoArmBook(_CoinbaseBook):
    """``_book("OPEN")``, beside the ETH arm's entry of E_QTY and its stop for all of it on E_PAIR.

    Coinbase holds E_QTY of ETH for that stop. With ``unread_until_cancel``,
    List Orders lists it without its size until the BTC arm's stop is
    cancelled, and in full from then on.
    """

    def __init__(self, *, unread_until_cancel: bool) -> None:
        eth_entry = order_record(
            client_order_id=E_ENTRY, status="FILLED", filled_size=str(E_QTY), base_size=str(E_QTY), product_id=E_PAIR
        )
        super().__init__([*_book("OPEN").rows, eth_entry])
        self.totals[E_BASE] = E_QTY
        self.eth_stop = order_record(
            client_order_id=f"{E_ENTRY}_stop",
            status="OPEN",
            filled_size="0",
            base_size=str(E_QTY),
            product_id=E_PAIR,
            side="SELL",
            stop_price="5.00",
        )
        self.unread_until_cancel = unread_until_cancel
        if unread_until_cancel:
            _rest_unreadable(self, self.eth_stop, "missing_size")
        else:
            self.rows.append(copy.deepcopy(self.eth_stop))

    def _cancel(self, order_id: str) -> dict:
        answer = super()._cancel(order_id)
        if self.unread_until_cancel and order_id == f"order-{C_ENTRY}_stop":
            [index] = [i for i, row in enumerate(self.rows) if row["order_id"] == self.eth_stop["order_id"]]
            self.rows[index] = copy.deepcopy(self.eth_stop)
            del self.unread_holds[self.eth_stop["order_id"]]
            self.unread_until_cancel = False
        return answer


def _arm_eth_beside(home: Path) -> None:
    """Arm the ETH arm after the BTC arm ``_arm_live`` armed, under one grant for both pairs.

    It bought E_QTY at ENTRY_BAR, and version 2.0.0 of its pack waits for it to be flat.
    """
    grant = {
        "schema_version": "1",
        "granted_by": "operator",
        "expires_at": DEFAULT_EXPIRES_AT,
        "grants": [{"venue": "coinbase", "pair": pair} for pair in (C_PAIR, E_PAIR)],
    }
    live_gate.auth_path(home).write_text(json.dumps(grant, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    pack = {
        "schema_version": 1,
        "id": E_PACK,
        "version": VERSION,
        "label": "Partial snapshot ETH",
        "author": "krellbot tests",
        "timeframe": "1h",
        **CROSSING,
        "markets": [{"venue": "coinbase", "pair": E_PAIR}],
    }
    pack_path = home / "packs" / f"{E_PACK}.json"
    pack_path.write_text(json.dumps(pack), encoding="utf-8")
    config = load_config(home)
    config.armed.append(
        ArmedPack(
            pack_path=str(pack_path),
            pack_sha256="0" * 64,
            pack_id=E_PACK,
            pack_version=VERSION,
            venue="coinbase",
            pair=E_PAIR,
            cap=Decimal(100),
            stop=Decimal(5),
            mode="live",
            starting_cash=Decimal(1000),
            requires_license=False,
            armed_at_ts=1,
            pending_version="2.0.0",
        )
    )
    save_config(home, config)
    detail = {"pair": E_PAIR, "mode": "live", "reason": "entry", "entry_qty": str(E_QTY), "exit_qty": "0"}
    kb_journal.append(
        {
            "ts": 2,
            "kind": "tick",
            "venue": "coinbase",
            "pack": E_PACK,
            "bar_ts": ENTRY_BAR,
            "detail": {**detail, "stop_qty": "0", "entry_coid": E_ENTRY},
        }
    )


def _tick_both(home: Path, book: _TwoArmBook, eth_closes: tuple[str, ...]) -> None:
    """Tick both arms once: the BTC arm, armed first, over EXIT, so it exits on bar 4, and the ETH arm.

    The reader answers EXIT for the BTC pair and ``eth_closes`` for any other.
    """
    assert (
        run.tick(
            venue="coinbase",
            venue_obj=book.adapter(),
            reader=lambda _venue, pair: _bars(EXIT if pair == C_PAIR else eth_closes),
            home=home,
            clock=lambda: NOW + 60,
        )
        == 0
    )


@pytest.mark.parametrize("eth_stop", ["unread_until_the_btc_arms_cancel", "read_in_full_throughout"])
def test_beside_another_arms_exit_an_arm_keeps_what_it_owns_and_its_pending_version_by_its_ticks_snapshot(
    live_home, eth_stop
):
    """The BTC arm exits on bar 4, while the ETH arm beside it holds E_QTY under its own stop.

    The tick decides each arm from the snapshot it read. The BTC arm's exit
    cancels its stop and then reads a snapshot of its own, which reads the
    ETH arm's stop in full where the tick's snapshot could not. What the ETH
    arm owns still goes by the tick's snapshot, where Coinbase's hold counts
    for its stops while a row that may be one of them could not be read
    (``held_by_own_stops``). So it keeps E_QTY, and version 2.0.0 of its pack
    still waits for it to be flat. Nothing is sent for it: its stop is not
    rested again beside the row the tick could not read, and the tick says
    why. Its stop read in full throughout, it keeps the same and needs no
    stop.
    """
    book = _TwoArmBook(unread_until_cancel=eth_stop == "unread_until_the_btc_arms_cancel")
    _arm_live(live_home, book)
    _arm_eth_beside(live_home)

    _tick_both(live_home, book, E_HOLD)

    btc = _detail_at(live_home, (len(EXIT) - 1) * H)
    eth = _detail_at(live_home, (len(E_HOLD) - 1) * H, pack=E_PACK)
    [_btc_arm, eth_arm] = load_config(live_home).armed
    assert (btc["reason"], btc["intent_refused"]) == ("exit", None)
    assert (eth_arm.owned_qty, Decimal(eth["owned_qty_after"])) == (E_QTY, E_QTY)
    assert (eth_arm.pack_version, eth_arm.pending_version) == (VERSION, "2.0.0")
    read_in_full = eth_stop == "read_in_full_throughout"
    assert eth["intent_refused"] == (None if read_in_full else run.OPEN_ORDERS_UNREAD)
    assert book.sent() == [("cancel", [f"order-{C_ENTRY}_stop"]), ("sell", QTY)], "the BTC arm's exit alone"
    assert (book.status_of(f"{E_ENTRY}_stop"), book.totals[E_BASE]) == ("OPEN", E_QTY)


def test_beside_another_arms_exit_an_arms_own_exit_holds_while_the_snapshot_its_tick_read_could_not_read_its_stop(
    live_home,
):
    """Both arms exit on bar 4, and the tick's snapshot could not read the ETH arm's stop.

    The ETH arm owns E_QTY by the tick's snapshot, so its exit goes to its
    cancel, rather than read it as owning nothing and pass with nothing sent
    and nothing said. Its cancel goes by the same snapshot (``cancel_stops``'
    ``unread``), though the BTC arm's exit read the stop in full since: its
    read of the arm's stops refuses before it reads or sends anything.
    Nothing is cancelled or sold for the ETH arm, it keeps E_QTY under its
    stop, and the tick says the stop could not be confirmed cancelled, as it
    does for a lone arm whose own stop the snapshot could not read
    (``test_an_exit_or_close_sells_nothing_while_the_arms_own_stop_is_listed_so_it_cannot_be_read``).
    """
    book = _TwoArmBook(unread_until_cancel=True)
    _arm_live(live_home, book)
    _arm_eth_beside(live_home)

    _tick_both(live_home, book, EXIT)

    btc = _detail_at(live_home, (len(EXIT) - 1) * H)
    eth = _detail_at(live_home, (len(EXIT) - 1) * H, pack=E_PACK)
    [_btc_arm, eth_arm] = load_config(live_home).armed
    assert (btc["reason"], btc["intent_refused"]) == ("exit", None)
    assert (eth["reason"], eth["intent_refused"]) == ("exit", run.STOP_CANCEL_FAILED)
    assert (eth_arm.owned_qty, Decimal(eth["owned_qty_after"])) == (E_QTY, E_QTY)
    assert (eth_arm.pack_version, eth_arm.pending_version) == (VERSION, "2.0.0")
    assert book.sent() == [("cancel", [f"order-{C_ENTRY}_stop"]), ("sell", QTY)], "the BTC arm's exit alone"
    assert (book.status_of(f"{E_ENTRY}_stop"), book.totals[E_BASE]) == ("OPEN", E_QTY)


# ---- Kraken: the arm's stop read refuses a partial reply the snapshot did not see --------

# Get Open Orders replies the read of the arm's stops cannot read: no ``open`` object, a
# list in its place, or a row it cannot read.
K_PARTIAL_STOP_READS = {
    "no_open": {"error": [], "result": {}},
    "open_list": {"error": [], "result": {"open": []}},
    "unreadable_row": {"error": [], "result": {"open": {"OBROKE-AAAAA-BBBBBB": {"descr": {"pair": K_PAIR}}}}},
}
EXIT = (*HOLD, "10")  # bar 4 closes below sma2: the pack exits
EXIT_BAR = 4 * H


class _KrakenBook(FakeKrakenTransport):
    """A Kraken account whose book moves, and whose snapshot does not show the arm's stop.

    The arm's stop (``K_ARM_STOP``, the entry's conditional close) and the
    person's stop (``K_HAND``) rest on the pair, and the account holds QTY of
    the base beside 100 that are the person's. A snapshot's Get Open Orders
    (the one that follows a Get Account Balance) shows only the person's
    stop, as when the arm's stop comes onto the book after the snapshot. Any
    other Get Open Orders without a filter, which is how the read of the
    arm's stops asks, answers ``stop_read`` instead of the book; one filtered
    by ``cl_ord_id`` or ``userref`` answers the book. Query Orders Info shows
    any order by txid, Cancel Order moves a resting order to the closed book,
    a market order executes in full and moves the balance, and any other
    order rests. Every other call answers as ``FakeKrakenTransport`` does.
    All are recorded.
    """

    venue, pair, entry = "kraken", K_PAIR, K_ENTRY

    def __init__(self, stop_read: dict) -> None:
        super().__init__(
            asset_pairs={K_PAIR: {"ordermin": "0.01", "costmin": "0.5", "lot_decimals": 5, "pair_decimals": 4}},
            ticker_last="13",
            balances={"ZUSD": "1000.0000", K_BASE: "105.00000000"},
        )
        self.stop_read = stop_read
        self.stop_reads = 0  # how often ``stop_read`` was answered
        self.open_rows = {
            K_ARM_STOP: _kraken_stop("5.00000000", "6.0000", refid=K_ENTRY_TXID),
            K_HAND: _kraken_stop("40.00000000", "5.0000", refid=None),
        }
        self.closed_rows = {
            K_ENTRY_TXID: order_info(
                vol="5.00000000", vol_exec="5.00000000", status="closed", pair=K_PAIR, side="buy", cl_ord_id=K_ENTRY
            )
        }
        self._after_balance = False

    def post(self, url: str, form: dict[str, str], headers: dict[str, str]) -> object:
        endpoint = url.rsplit("/", 1)[-1]
        after_balance, self._after_balance = self._after_balance, endpoint == "Balance"
        if endpoint not in {"OpenOrders", "ClosedOrders", "QueryOrders", "CancelOrder", "AddOrder"}:
            return super().post(url, form, headers)
        self.calls.append(KrakenCall(url=url, form=dict(form), headers=dict(headers)))
        if endpoint == "OpenOrders":
            return self._open_orders_reply(form, snapshot=after_balance)
        if endpoint == "ClosedOrders":
            rows = self._filtered(self.closed_rows, form)
            return {"error": [], "result": {"closed": rows, "count": len(rows)}}
        if endpoint == "QueryOrders":
            known = {**self.open_rows, **self.closed_rows}
            asked = [txid for txid in str(form.get("txid", "")).split(",") if txid]
            return {"error": [], "result": {txid: copy.deepcopy(known[txid]) for txid in asked if txid in known}}
        if endpoint == "CancelOrder":
            row = self.open_rows.pop(form["txid"])
            self.closed_rows[form["txid"]] = {**row, "status": "canceled"}
            return {"error": [], "result": {"count": 1}}
        return self._add_order(form)

    def _open_orders_reply(self, form: dict[str, str], *, snapshot: bool) -> object:
        if "cl_ord_id" in form or "userref" in form:
            return {"error": [], "result": {"open": self._filtered(self.open_rows, form)}}
        if snapshot:
            shown = {txid: row for txid, row in self.open_rows.items() if txid != K_ARM_STOP}
            return {"error": [], "result": {"open": copy.deepcopy(shown)}}
        self.stop_reads += 1
        return copy.deepcopy(self.stop_read)

    @staticmethod
    def _filtered(rows: dict[str, dict], form: dict[str, str]) -> dict[str, dict]:
        if "cl_ord_id" in form:
            rows = {txid: row for txid, row in rows.items() if row.get("cl_ord_id") == form["cl_ord_id"]}
        elif "userref" in form:
            rows = {txid: row for txid, row in rows.items() if int(row.get("userref") or 0) == int(form["userref"])}
        return copy.deepcopy(rows)

    def _add_order(self, form: dict[str, str]) -> dict:
        txid = f"OADD{len(self.orders_added()):02d}-AAAAA-BBBBBB"
        volume, market = form["volume"], form.get("ordertype") == "market"
        row = order_info(
            vol=volume,
            vol_exec=volume if market else "0.00000000",
            status="closed" if market else "open",
            pair=form["pair"],
            side=form["type"],
            ordertype=form.get("ordertype", ""),
            cl_ord_id=form.get("cl_ord_id"),
            userref=int(form.get("userref") or 0),
            stopprice="0.00000000" if market else form.get("price", "0.00000000"),
        )
        if market:
            self.closed_rows[txid] = row
            moved = Decimal(volume) if form["type"] == "buy" else -Decimal(volume)
            self.balances[K_BASE] = str(Decimal(self.balances[K_BASE]) + moved)
        else:
            self.open_rows[txid] = row
        return {"error": [], "result": {"descr": {"order": f"{form['type']} {volume}"}, "txid": [txid]}}

    def adapter(self, home: Path) -> KrakenVenue:
        clock = _KrakenClock()
        return KrakenVenue(KRAKEN_KEY, KRAKEN_SECRET, self, now_ms=clock.now, home=home, sleep=clock.sleep)

    def cancels(self) -> list[str]:
        """The txid of each Cancel Order sent."""
        return [call.form["txid"] for call in self.calls if call.url.endswith("/CancelOrder")]

    def orders_added(self) -> list[str]:
        """Each Add Order sent, as ``<type> <ordertype> <volume>``."""
        return [
            f"{call.form['type']} {call.form.get('ordertype')} {call.form['volume']}"
            for call in self.calls
            if call.url.endswith("/AddOrder")
        ]


def _exit_detail(home: Path) -> dict:
    """The detail of the tick record the arm journaled for the exit bar."""
    [record] = [
        record
        for record in _records(home)
        if (record.get("kind"), record.get("pack"), record.get("bar_ts")) == ("tick", PACK, EXIT_BAR)
    ]
    return record["detail"]


@pytest.mark.parametrize("shape", sorted(K_PARTIAL_STOP_READS))
def test_a_kraken_exit_holds_on_a_partial_stop_read_when_the_snapshot_did_not_show_the_stop(live_home, shape):
    """The snapshot does not list the arm's stop, so only the exit's own read of the arm's stops can find it.

    That read is partial and refuses on its own: with no stop the snapshot
    showed, no record of one can hold the exit instead. Nothing is cancelled
    or sold, the stop still rests, and the exit is held.
    """
    book = _KrakenBook(K_PARTIAL_STOP_READS[shape])
    _arm_live(live_home, book)

    run.tick(
        venue="kraken",
        venue_obj=book.adapter(live_home),
        reader=lambda _venue, _pair: _bars(EXIT),
        home=live_home,
        clock=lambda: NOW + 60,
    )

    assert (book.cancels(), book.orders_added()) == ([], []), "nothing is cancelled or sold"
    assert K_ARM_STOP in book.open_rows, "the arm's stop still protects what the arm owns"
    assert book.stop_reads == 1, "the exit read the arm's stops once"
    detail = _exit_detail(live_home)
    assert (detail["reason"], detail["intent_refused"], detail["exit_qty"]) == ("exit", run.STOP_CANCEL_FAILED, "0")
    assert (_owned(live_home, book), book.balances[K_BASE]) == (QTY, "105.00000000")


@pytest.mark.parametrize("shape", sorted(K_PARTIAL_STOP_READS))
def test_a_kraken_close_refuses_on_a_partial_stop_read_when_the_snapshot_did_not_show_the_stop(live_home, shape):
    """As for the exit: the close's own read of the arm's stops is partial, and the close refuses on it."""
    book = _KrakenBook(K_PARTIAL_STOP_READS[shape])
    _arm_live(live_home, book)

    result = _close(live_home, book, book.adapter(live_home))

    assert (result.code, result.ok) == (run.STOP_CANCEL_FAILED, False)
    assert (book.cancels(), book.orders_added()) == ([], []), "nothing is cancelled or sold"
    assert K_ARM_STOP in book.open_rows, "the arm's stop still protects what the arm owns"
    assert book.stop_reads == 1, "the close read the arm's stops once"
    assert (_owned(live_home, book), book.balances[K_BASE]) == (QTY, "105.00000000")


# ---- Kraken: a trigger price that is not a finite number ---------------------------------

# An order row's trigger price is its ``stopprice``; when that is absent or not above zero, a
# stop order gives it as ``descr.price`` and any other order has none. A ``stopprice``, or a
# ``descr.price`` read in its place, that is not a finite number makes the row one Kraken's
# adapter cannot read, wherever it reads an order row: the snapshot, the read of the arm's
# stops and the resend guard refuse it, and a stop send that finds its coid's order returns
# it and sends nothing.
K_PERSON = "OPERSN-AAAAA-BBBBBB"  # an order the person placed on the pair
K_SENT = "OSENT1-AAAAA-BBBBBB"  # an order an earlier run sent under the coid
NOT_FINITE = ("NaN", "sNaN", "Infinity", "-Infinity")
DESCR_PRICE = {"stop-loss": "6.0000", "limit": "14.0000"}  # a stop's trigger, a limit's price


def _kraken_order(ordertype: str, stopprice: str | None, price: str, **fields: object) -> dict:
    """A resting sell on the pair as Get Open Orders documents it, with ``stopprice`` and ``descr.price`` as given.

    ``stopprice=None`` leaves the field out. ``fields`` go to ``order_info``.
    """
    row = order_info(
        vol="2.00000000", vol_exec="0.00000000", status="open", pair=K_PAIR, side="sell", ordertype=ordertype, **fields
    )
    row["descr"]["price"] = price
    if stopprice is None:
        del row["stopprice"]
    else:
        row["stopprice"] = stopprice
    return row


def _beside_the_book(row: dict) -> dict:
    """Get Open Orders listing the arm's stop and the person's stop, and ``row`` for another order of the person's."""
    reply = _kraken_open(_kraken_stop("5.00000000", "6.0000", refid=K_ENTRY_TXID))
    reply["result"]["open"][K_PERSON] = row
    return reply


UNREADABLE_TRIGGERS = pytest.mark.parametrize(
    ("ordertype", "stopprice", "price"),
    [
        *(
            pytest.param(ordertype, value, DESCR_PRICE[ordertype], id=f"{ordertype}-stopprice_{value}")
            for ordertype in ("stop-loss", "limit")
            for value in NOT_FINITE
        ),
        *(
            pytest.param("stop-loss", "0.00000000", value, id=f"stop-loss-stopprice_0-price_{value}")
            for value in ("NaN", "Infinity")
        ),
    ],
)


@UNREADABLE_TRIGGERS
def test_a_kraken_snapshot_refuses_an_order_whose_trigger_price_is_not_a_finite_number(
    home, ordertype, stopprice, price
):
    """The row is neither kept with that trigger nor read as an order without one: the snapshot refuses it."""
    account = _KrakenAccount()
    account.swap("open_orders", _beside_the_book(_kraken_order(ordertype, stopprice, price)))

    with pytest.raises(RuntimeError, match=re.escape(K_ORDER_ROW)):
        account.adapter(home).snapshot()


@UNREADABLE_TRIGGERS
def test_a_kraken_tick_on_an_order_whose_trigger_price_is_not_a_finite_number_holds_and_sends_nothing(
    live_home, ordertype, stopprice, price
):
    account = _KrakenAccount()
    _arm_live(live_home, account)
    adapter = account.adapter(live_home)
    account.swap("open_orders", _beside_the_book(_kraken_order(ordertype, stopprice, price)))
    files, records = _files(live_home), _records(live_home)

    with pytest.raises(RuntimeError, match=re.escape(K_ORDER_ROW)):
        run.tick(
            venue="kraken",
            venue_obj=adapter,
            reader=lambda _venue, _pair: _bars(HOLD),
            home=live_home,
            clock=lambda: NOW + 60,
        )

    assert account.requests() == K_READS, "the snapshot's reads, and nothing sent"
    assert (_records(live_home), _files(live_home), _ledger(live_home)) == (records, files, [])
    assert _lock_is_free(live_home, "kraken")


@UNREADABLE_TRIGGERS
def test_a_kraken_close_on_an_order_whose_trigger_price_is_not_a_finite_number_answers_venue_unavailable(
    live_home, ordertype, stopprice, price
):
    """Close's first read refuses the row, so Close answers as for a read that failed: nothing is cancelled or sold."""
    account = _KrakenAccount()
    _arm_live(live_home, account)
    adapter = account.adapter(live_home)
    account.swap("open_orders", _beside_the_book(_kraken_order(ordertype, stopprice, price)))
    files, records = _files(live_home), _records(live_home)

    result = _close(live_home, account, adapter)

    assert (result.code, result.ok, result.effect) == ("venue_unavailable", False, "refused")
    assert account.requests() == K_READS, "the snapshot's reads, and nothing cancelled or sold"
    assert (_records(live_home), _files(live_home), _ledger(live_home)) == (records, files, [])
    assert _owned(live_home, account) == QTY
    assert _lock_is_free(live_home, "kraken")


@pytest.mark.parametrize(
    ("ordertype", "stopprice", "price", "trigger"),
    [
        pytest.param("stop-loss", "5.5000", "6.0000", Decimal("5.5000"), id="stop-loss-stopprice_above_0"),
        pytest.param("stop-loss", "0.00000000", "6.0000", Decimal("6.0000"), id="stop-loss-stopprice_0-reads_price"),
        pytest.param("stop-loss", None, "6.0000", Decimal("6.0000"), id="stop-loss-no_stopprice-reads_price"),
        pytest.param("limit", "0.00000000", "14.0000", None, id="limit-stopprice_0-no_trigger"),
        pytest.param("limit", None, "14.0000", None, id="limit-no_stopprice-no_trigger"),
    ],
)
def test_a_kraken_snapshot_reads_a_finite_trigger_price_and_a_stopprice_of_zero_or_none_as_before(
    home, ordertype, stopprice, price, trigger
):
    """A ``stopprice`` above zero is the trigger, and one of zero or none says the order has none of its own.

    A stop then reads ``descr.price``, and any other order has no trigger price.
    """
    account = _KrakenAccount()
    account.swap("open_orders", _beside_the_book(_kraken_order(ordertype, stopprice, price)))

    truth = account.adapter(home).snapshot()

    person = OpenOrder(
        id=K_PERSON,
        coid="",
        pair=K_PAIR,
        side="sell",
        qty=Decimal("2.00000000"),
        stop_price=trigger,
        filled_qty=Decimal("0.00000000"),
    )
    healthy = _healthy("kraken")
    assert _as_read("kraken", truth) == _as_read("kraken", replace(healthy, open_orders=[*healthy.open_orders, person]))


K_OWN_STOP_READS = {
    "own_stops": lambda venue: venue.own_stops(K_PAIR, {K_ENTRY}),
    "cancel_stops": lambda venue: venue.cancel_stops(K_PAIR, own={K_ENTRY}),
    "raise_linked_stop": lambda venue: venue.raise_linked_stop(K_PAIR, Decimal(9), order_coids={K_ENTRY}),
}


@UNREADABLE_TRIGGERS
@pytest.mark.parametrize("read", sorted(K_OWN_STOP_READS))
@pytest.mark.usefixtures("live_capable_release")
def test_the_kraken_read_of_the_arms_stops_refuses_an_order_whose_trigger_price_is_not_a_finite_number(
    home, read, ordertype, stopprice, price
):
    """An exit's or a close's cancel, and a raise, refuse the row as the snapshot does, before anything is sent."""
    account = _KrakenAccount()
    account.swap("open_orders", _beside_the_book(_kraken_order(ordertype, stopprice, price)))

    with pytest.raises(RuntimeError, match=re.escape(K_ORDER_ROW)):
        K_OWN_STOP_READS[read](account.adapter(home))

    assert not {"CancelOrder", "AddOrder", "AmendOrder"} & set(account.requests()), "nothing sent"


K_SENDS = {
    "entry": lambda venue, coid: venue.place_entry_with_stop(coid, Decimal(1), Decimal(6), pair=K_PAIR),
    "exit": lambda venue, coid: venue.place_exit(coid, Decimal(1), pair=K_PAIR),
}


@UNREADABLE_TRIGGERS
@pytest.mark.parametrize("send", sorted(K_SENDS))
@pytest.mark.usefixtures("live_capable_release")
def test_a_kraken_send_refuses_and_sends_nothing_when_its_coid_lists_an_order_it_cannot_read_the_trigger_of(
    home, send, ordertype, stopprice, price
):
    """The resend guard reads the orders Kraken lists under the coid's ``userref``, and refuses such a row.

    Passed over, the coid's own order would read as never sent, and the coid would go out a second time.
    """
    coid = _coid("kraken", K_PAIR, send, 5 * H)
    row = _kraken_order(ordertype, stopprice, price, cl_ord_id=coid, userref=coid_userref(coid))
    account = _KrakenAccount()
    account.swap("open_orders", {"error": [], "result": {"open": {K_SENT: row}}})

    with pytest.raises(RuntimeError, match=re.escape(K_ORDER_ROW)):
        K_SENDS[send](account.adapter(home), coid)

    assert "AddOrder" not in account.requests(), "the coid is never sent again"


@UNREADABLE_TRIGGERS
@pytest.mark.usefixtures("live_capable_release")
def test_a_kraken_stop_send_returns_its_coids_order_it_cannot_read_the_trigger_of_and_sends_nothing(
    home, ordertype, stopprice, price
):
    """``place_stop`` returns the order Kraken lists under the coid's ``cl_ord_id``, as it returns any it cannot read.

    It sends nothing, and returns the order without a trigger price. Refusing would tell the tick's
    repair that no stop could rest, and the repair answers that by selling at market while this
    order may still rest (the next test).
    """
    coid = _coid("kraken", K_PAIR, "stop", 5 * H)
    account = _KrakenAccount()
    account.swap(
        "open_orders",
        {"error": [], "result": {"open": {K_SENT: _kraken_order(ordertype, stopprice, price, cl_ord_id=coid)}}},
    )

    ref = account.adapter(home).place_stop(coid, Decimal(5), Decimal(6), pair=K_PAIR)

    assert (ref.id, ref.coid, ref.stop_price) == (K_SENT, coid, None)
    assert "AddOrder" not in account.requests(), "the coid is never sent again"


class _KrakenStopSent(_KrakenBook):
    """A Kraken account on which the tick's stop repair finds its stop's coid already listed.

    Every Get Open Orders without a filter, the snapshot's among them, reads an empty book, so no
    stop rests and the tick repairs one. Filtered by ``cl_ord_id`` it lists ``row`` under that
    stop's coid, as when an earlier run sent it and the record of that send is gone.
    """

    def __init__(self, row: dict) -> None:
        super().__init__({"error": [], "result": {"open": {}}})
        self.open_rows = {K_SENT: row}

    def _open_orders_reply(self, form: dict[str, str], *, snapshot: bool) -> object:
        del snapshot  # the snapshot reads the empty book, as every unfiltered read does
        if "cl_ord_id" in form or "userref" in form:
            return {"error": [], "result": {"open": self._filtered(self.open_rows, form)}}
        return {"error": [], "result": {"open": {}}}

    def lookups(self) -> list[str]:
        """The ``cl_ord_id`` of each Get Open Orders read filtered by one."""
        return [
            call.form["cl_ord_id"]
            for call in self.calls
            if call.url.endswith("/OpenOrders") and "cl_ord_id" in call.form
        ]


@UNREADABLE_TRIGGERS
def test_a_kraken_stop_repair_that_finds_its_stop_with_a_trigger_it_cannot_read_sells_nothing(
    live_home, ordertype, stopprice, price
):
    """The repair's ``place_stop`` returns the order it finds, so the repair never falls back to its exit.

    That exit sells what the arm owns at market, while the order found under the stop's coid may
    still rest and sell the same units again.
    """
    stop_coid = _coid("kraken", K_PAIR, "stop", 3 * H)
    book = _KrakenStopSent(_kraken_order(ordertype, stopprice, price, cl_ord_id=stop_coid))
    _arm_live(live_home, book)

    run.tick(
        venue="kraken",
        venue_obj=book.adapter(live_home),
        reader=lambda _venue, _pair: _bars(HOLD),
        home=live_home,
        clock=lambda: NOW + 60,
    )

    assert book.lookups() == [stop_coid], "the repair looked its stop's coid up once"
    assert (book.cancels(), book.orders_added()) == ([], []), "nothing is cancelled, sold or sent again"
    assert (_owned(live_home, book), book.balances[K_BASE]) == (QTY, "105.00000000")


@pytest.mark.usefixtures("live_capable_release")
@pytest.mark.parametrize("send", sorted(K_SENDS))
@pytest.mark.parametrize("bucket", ["open", "closed"])
@pytest.mark.parametrize("damage", ["missing_bucket", "unreadable_volume"])
def test_kraken_resend_refuses_incomplete_lookup_without_a_readable_match(home, send, bucket, damage):
    coid = _coid("kraken", K_PAIR, send, 5 * H)
    account = _KrakenAccount()
    account.replies["OpenOrders"] = {"error": [], "result": {"open": {}}}
    account.replies["ClosedOrders"] = {"error": [], "result": {"closed": {}}}
    result = {}
    if damage == "unreadable_volume":
        row = _kraken_order("limit", "0", "10", cl_ord_id=coid, userref=coid_userref(coid))
        row["vol"] = "unreadable"
        row["status"] = bucket
        result[bucket] = {K_SENT: row}
    account.replies[bucket.title() + "Orders"] = {"error": [], "result": result}

    with pytest.raises(RuntimeError, match=re.escape(K_ORDER_ROW)):
        K_SENDS[send](account.adapter(home), coid)

    assert account.requests() == ["OpenOrders", "ClosedOrders"]


@pytest.mark.usefixtures("live_capable_release")
@pytest.mark.parametrize("send", sorted(K_SENDS))
def test_kraken_resend_sends_once_when_both_order_lists_are_complete_and_empty(home, send):
    coid = _coid("kraken", K_PAIR, send, 5 * H)
    account = _KrakenAccount()
    account.replies["OpenOrders"] = {"error": [], "result": {"open": {}}}
    account.replies["ClosedOrders"] = {"error": [], "result": {"closed": {}}}
    account.replies["AddOrder"] = {"error": [], "result": {"txid": [K_SENT]}}

    ref = K_SENDS[send](account.adapter(home), coid)

    assert (ref.id, ref.coid) == (K_SENT, coid)
    assert account.requests() == ["OpenOrders", "ClosedOrders", "AddOrder"]


@pytest.mark.parametrize("status", ["FILLED", "CANCELLED", "EXPIRED", "FAILED"])
def test_coinbase_snapshot_skips_a_final_status_before_size_validation(status):
    account = _CoinbaseAccount()
    account.swap(
        "open_orders", _orders_page([_arm_stop(), {**_hand_stop(), "status": status, "order_configuration": {}}])
    )
    assert account.adapter().snapshot().open_orders == _healthy("coinbase").open_orders[:1]


def test_coinbase_snapshot_counts_a_quote_buy_without_base_size_as_unread_rather_than_size_it_by_its_fill():
    account = _CoinbaseAccount()
    account.swap("open_orders", _orders_page([_arm_stop(), _without_base(_sized_by_quote())]))

    truth = account.adapter().snapshot()

    assert (truth.open_orders, truth.unread_orders) == (_healthy("coinbase").open_orders[:1], 1)
    assert account.requests() == [*C_READS, C_LOOKUP]


UNUSABLE_SIZES = pytest.mark.parametrize("size", [None, "NaN", "Infinity", "0", "-1"])


def _arms_stop_of_size(size: str | None) -> dict:
    """The arm's stop giving ``size`` as its ``base_size``; without one (None), it shows 0.1 executed."""
    row = _arm_stop()
    if size is None:
        return _without_base(row)
    row["order_configuration"]["stop_limit_stop_limit_gtc"]["base_size"] = size
    return row


@pytest.mark.parametrize("read", sorted(OWN_STOP_READS))
@pytest.mark.usefixtures("live_capable_release")
@UNUSABLE_SIZES
def test_coinbase_unusable_size_of_the_arms_resting_stop_blocks_every_write_even_with_filled_size(read, size):
    account = _CoinbaseAccount()
    account.swap("open_orders", _orders_page([_arms_stop_of_size(size), _hand_stop()]))
    with pytest.raises(RuntimeError, match="coinbase listed a resting order it cannot read"):
        OWN_STOP_READS[read](account.adapter())
    assert [request.split("?")[0] for request in account.requests()] == [f"GET {C_LIST_ORDERS}"]


@pytest.mark.usefixtures("live_capable_release")
@UNUSABLE_SIZES
def test_coinbase_unusable_size_of_someone_elses_resting_order_blocks_the_raise_even_with_filled_size(size):
    """The raise refuses it; the read of the arm's stops an exit or Close cancels through reads past it."""
    row = _sized_by_quote(product_id=C_PAIR, base_size=size)
    account = _CoinbaseAccount()
    account.swap("open_orders", _orders_page([_arm_stop(), _without_base(row) if size is None else row]))
    with pytest.raises(RuntimeError, match="coinbase listed a resting order it cannot read"):
        OWN_STOP_READS["raise_linked_stop"](account.adapter())
    assert [request.split("?")[0] for request in account.requests()] == [f"GET {C_LIST_ORDERS}"]

    assert [order.coid for order in OWN_STOP_READS["own_stops"](account.adapter())] == [f"{C_ENTRY}_stop"]


@pytest.mark.parametrize("status", C_QUEUED_STATUSES)
@pytest.mark.parametrize("filled", ["0", "2"])
def test_coinbase_snapshot_preserves_queued_stop_and_only_credits_its_remainder(status, filled):
    account = _CoinbaseAccount()
    account.swap("open_orders", _FilteredPage(_orders_page([{**_arm_stop(), "status": status, "filled_size": filled}])))
    venue = account.adapter()
    truth = venue.snapshot()
    (stop,) = truth.open_orders
    assert stop.coid == C_ENTRY + "_stop"
    assert stop.stop_price == Decimal(6)
    assert venue.held_by_own_stops(truth, C_PAIR, base=C_BASE, own={C_ENTRY}) == QTY - Decimal(filled)


def _unclassified_sell_account(hold):
    account = _CoinbaseAccount()
    account.swap("open_orders", _orders_page([_arm_stop(), _without(_hand_stop(), "order_configuration")]))
    base = _coinbase_account(C_BASE, "100", "0")
    if hold == "missing":
        del base["hold"]
    elif hold == "malformed":
        base["hold"] = "0"
    elif hold == "wrong_currency":
        base["hold"]["currency"] = "USD"
    elif hold != "duplicate":
        base["hold"]["value"] = hold
    account.swap("balances", _accounts(base, base) if hold == "duplicate" else _accounts(base))
    return account


@pytest.mark.parametrize(
    "hold",
    ["0", "0.00", "missing", "malformed", "wrong_currency", "duplicate", None, "bad", "NaN", "Infinity", "-1", "5"],
)
def test_coinbase_unclassified_sell_is_counted_as_unread_whatever_the_base_hold(hold):
    """An OPEN sell listed without an ``order_configuration`` has no size: it is counted as unread.

    Not even an explicit zero ``hold`` of the base account makes it a sell of
    nothing. What an exit and Close then do beside such a sell is pinned with
    the book (``UNREADABLE["no_configuration"]``).
    """
    truth = _unclassified_sell_account(hold).adapter().snapshot()

    assert ([order.coid for order in truth.open_orders], truth.unread_orders) == ([f"{C_ENTRY}_stop"], 1)


# ---- Kraken: the resend guard never reads a partial reply as no order --------------------

# Before ``place_entry_with_stop`` or ``place_exit`` sends Add Order, the resend guard reads Get
# Open Orders, then Get Closed Orders, by ``cl_ord_id``. Only an unambiguous exact client ID
# on the expected pair and side can identify a previous order. A shared numeric reference
# cannot prove ownership. A reply without its ``open`` or ``closed`` object, and a row it
# cannot read (not an object, or no ``vol``), whatever else the row shows, are evidence it cannot
# read. When neither list shows a readable order of the coid and either holds such evidence, the
# send refuses: nothing is sent, and the intent the Outbox committed before the send stays an
# obligation that is never sent again. A readable order of the coid, listed after such evidence,
# is returned as before, and replies read in full that list none send it once.
K_OTHER = "OOTHER-AAAAA-BBBBBB"  # an order on the coid's userref that is not the coid's own
K_INTENTS = {
    "entry": {"kind": "entry", "qty": "1", "stop": "6", "pair": K_PAIR},
    "exit": {"kind": "exit", "qty": "1", "pair": K_PAIR},
}
K_NO_LIST = {"error": [], "result": {}}


def _guard_coid(send: str) -> str:
    return _coid("kraken", K_PAIR, send, 5 * H)


def _listed_order(send: str, status: str, **fields: object) -> dict:
    """An order for 1 unit on the side ``send`` takes, as Get Open Orders or Get Closed Orders lists it.

    A closed one executed in full, an open one nothing yet. ``fields`` go to ``order_info``.
    """
    return order_info(
        vol="1.00000000",
        vol_exec="1.00000000" if status == "closed" else "0.00000000",
        status=status,
        pair=K_PAIR,
        side="buy" if send == "entry" else "sell",
        **fields,
    )


def _coids_order(send: str, status: str) -> dict:
    """The order an earlier run sent under ``send``'s coid: it carries the coid's ``cl_ord_id`` and ``userref``."""
    coid = _guard_coid(send)
    return _listed_order(send, status, cl_ord_id=coid, userref=coid_userref(coid))


def _on_the_userref(send: str, status: str, **fields: object) -> dict:
    """An order on ``send``'s coid's ``userref``, without its ``vol``; ``fields`` go to ``order_info``."""
    return _without(_listed_order(send, status, userref=coid_userref(_guard_coid(send)), **fields), "vol")


def _orders(bucket: str, rows: dict) -> dict:
    """Get Open Orders (``open``) or Get Closed Orders (``closed``) listing ``rows``."""
    result = {"open": rows} if bucket == "open" else {"closed": rows, "count": len(rows)}
    return {"error": [], "result": result}


def _guard_account(open_reply: object, closed_reply: object) -> _KrakenAccount:
    """A Kraken account whose Get Open Orders and Get Closed Orders answer ``open_reply`` and ``closed_reply``.

    The guard asks both by client ID. This account can also return unrelated rows.
    """
    account = _KrakenAccount()
    account.replies.update(OpenOrders=open_reply, ClosedOrders=closed_reply)
    return account


def _dispatch(home: Path, account: _KrakenAccount, send: str) -> tuple[str, object]:
    """Send ``send``'s intent under its coid as the tick does: through the Outbox, which commits it first.

    A live exit is marked for reconcile before its send, as the tick marks it; a live entry is not.
    """
    return run._dispatch_place(
        home=home,
        mode="live",
        venue="kraken",
        coid=_guard_coid(send),
        body=json.dumps(K_INTENTS[send], separators=(",", ":"), sort_keys=True),
        venue_obj=account.adapter(home),
        track=send == "exit",
    )


def _replies_the_guard_cannot_read(send: str) -> dict[str, tuple[object, object]]:
    """Replies to ``send``'s guard, by shape, from which it cannot tell that the coid was never sent.

    Kraken lists the reply by the coid's ``userref``, so a row the guard cannot read may be the
    coid's own order, or the conditional close its entry created, which carries the entry's
    ``userref`` and no ``cl_ord_id``, whatever else the row shows: no ``userref``, another coid's
    ``cl_ord_id`` and ``userref``, a ``userref`` that does not read as a number, or nothing at all.
    """
    other = "another-coid"
    no_open, no_closed = _orders("open", {}), _orders("closed", {})
    open_unread = _without(_coids_order(send, "open"), "vol")
    closed_unread = _without(_coids_order(send, "closed"), "vol")
    no_number = {**_without(_listed_order(send, "open"), "vol"), "userref": "not-a-number"}
    others_order = _listed_order(send, "closed", cl_ord_id=other, userref=coid_userref(other))
    return {
        "no_open_list": (K_NO_LIST, no_closed),
        "open_list_not_an_object": ({"error": [], "result": {"open": [K_SENT]}}, no_closed),
        "no_closed_list": (no_open, {"error": [], "result": {"count": 0}}),
        "open_row_of_the_coid_without_vol": (_orders("open", {K_SENT: open_unread}), no_closed),
        "closed_row_of_the_coid_without_vol": (no_open, _orders("closed", {K_SENT: closed_unread})),
        "open_row_on_the_userref_without_cl_ord_id_or_vol": (
            _orders("open", {K_OTHER: _on_the_userref(send, "open")}),
            no_closed,
        ),
        "closed_row_of_another_coid_on_the_userref_without_vol": (
            no_open,
            _orders("closed", {K_OTHER: _on_the_userref(send, "closed", cl_ord_id="another-coid")}),
        ),
        "open_row_without_vol_whose_userref_is_not_a_number": (_orders("open", {K_OTHER: no_number}), no_closed),
        "open_row_not_an_object": (_orders("open", {K_SENT: "open"}), no_closed),
        "open_row_with_nothing_in_it": (_orders("open", {K_SENT: {}}), no_closed),
        "the_persons_order_without_vol_on_no_userref": (
            _orders("open", {K_PERSON: _without(_listed_order(send, "open"), "vol")}),
            no_closed,
        ),
        "an_order_without_vol_of_another_coid_and_userref": (
            no_open,
            _orders("closed", {K_OTHER: _without(others_order, "vol")}),
        ),
    }


K_GUARD_CANNOT_READ = {send: _replies_the_guard_cannot_read(send) for send in K_SENDS}


@pytest.mark.parametrize("shape", sorted(K_GUARD_CANNOT_READ["entry"]))
@pytest.mark.parametrize("send", sorted(K_SENDS))
@pytest.mark.usefixtures("live_capable_release")
def test_a_kraken_send_refuses_and_sends_nothing_when_its_resend_guard_reads_a_partial_reply(home, send, shape):
    """Read as no order, such a reply would send the coid a second time.

    The guard reads both lists first, since a readable order of the coid in either is still
    returned. Then the send refuses. The intent the Outbox committed before it stays an
    obligation, which holds new entries on the venue until it is reconciled, and a second
    dispatch of the coid neither reads nor sends anything.
    """
    account = _guard_account(*K_GUARD_CANNOT_READ[send][shape])

    with pytest.raises(RuntimeError, match=re.escape(K_ORDER_ROW)):
        _dispatch(home, account, send)

    assert account.requests() == ["OpenOrders", "ClosedOrders"], "both lists read, and nothing sent"
    obligations = read_obligations(home)
    assert [o.coid for o in obligations.unresolved] == [_guard_coid(send)], "the intent stays an obligation"
    assert obligations.blocks_entries(venue="kraken", mode="live")
    assert _dispatch(home, account, send) == ("needs_reconcile", None)
    assert account.requests() == ["OpenOrders", "ClosedOrders"], "the coid is never sent again"


def _replies_without_the_coids_order(send: str) -> dict[str, tuple[object, object]]:
    """Replies to ``send``'s guard, read in full, that list no order of the coid, by shape.

    A row the guard can read that shows another order, a ``cl_ord_id`` other than the coid and a
    ``userref`` other than the coid's, or none, is passed over, as before.
    """
    other = "another-coid"
    no_open, no_closed = _orders("open", {}), _orders("closed", {})
    others_order = _listed_order(send, "closed", cl_ord_id=other, userref=coid_userref(other))
    return {
        "both_lists_empty": (no_open, no_closed),
        # The arm's stop and the person's, on no userref, and another coid's order on that coid's userref.
        "orders_it_can_read_of_others": (
            _kraken_replies(trades=False)["OpenOrders"],
            _orders("closed", {K_OTHER: others_order}),
        ),
    }


K_GUARD_READS_NONE = {send: _replies_without_the_coids_order(send) for send in K_SENDS}


@pytest.mark.parametrize("shape", sorted(K_GUARD_READS_NONE["entry"]))
@pytest.mark.parametrize("send", sorted(K_SENDS))
@pytest.mark.usefixtures("live_capable_release")
def test_a_kraken_send_goes_out_once_when_its_resend_guard_reads_no_order_of_the_coid(home, send, shape):
    """Read in full, both lists show the coid was never sent: Add Order goes out once under the coid, as before."""
    account = _guard_account(*K_GUARD_READS_NONE[send][shape])

    state, _ref = _dispatch(home, account, send)

    assert state == "sent"
    assert account.requests() == ["OpenOrders", "ClosedOrders", "AddOrder"]
    [add] = [call.form for call in account.calls if call.url.endswith("/AddOrder")]
    coid = _guard_coid(send)
    assert add["cl_ord_id"] == coid
    assert "userref" not in add
    assert all(call.form["cl_ord_id"] == coid and "userref" not in call.form for call in account.calls)


def _replies_with_the_coids_order_after_a_partial_part(send: str) -> dict[str, tuple[object, object, list[str]]]:
    """Replies to ``send``'s guard that list a readable order of the coid after evidence it cannot read.

    Even after an open match the guard checks closed history for contradictory evidence.
    """
    closed = _orders("closed", {K_SENT: _coids_order(send, "closed")})
    both = ["OpenOrders", "ClosedOrders"]
    return {
        "no_open_list_then_the_order_closed": (K_NO_LIST, closed, both),
        "an_order_it_cannot_read_on_the_userref_then_the_order_closed": (
            _orders("open", {K_OTHER: _on_the_userref(send, "open")}),
            closed,
            both,
        ),
        "an_order_it_cannot_read_then_the_order_in_the_same_list": (
            _orders("open", {K_OTHER: _on_the_userref(send, "open"), K_SENT: _coids_order(send, "open")}),
            _orders("closed", {}),
            both,
        ),
    }


K_GUARD_FINDS = {send: _replies_with_the_coids_order_after_a_partial_part(send) for send in K_SENDS}


@pytest.mark.parametrize("shape", sorted(K_GUARD_FINDS["entry"]))
@pytest.mark.parametrize("send", sorted(K_SENDS))
@pytest.mark.usefixtures("live_capable_release")
def test_a_kraken_send_returns_the_coids_order_its_resend_guard_reads_after_a_partial_part(home, send, shape):
    """A readable order of the coid proves the coid was sent: it is returned, as before, and nothing is sent."""
    open_reply, closed_reply, reads = K_GUARD_FINDS[send][shape]
    account = _guard_account(open_reply, closed_reply)

    ref = K_SENDS[send](account.adapter(home), _guard_coid(send))

    assert (ref.id, ref.coid, ref.qty) == (K_SENT, _guard_coid(send), Decimal("1.00000000"))
    assert account.requests() == reads, "nothing sent"
    assert all(call.form["cl_ord_id"] == _guard_coid(send) and "userref" not in call.form for call in account.calls)
