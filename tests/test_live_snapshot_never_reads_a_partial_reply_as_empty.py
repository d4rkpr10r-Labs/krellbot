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
  Fills' ``fills``, each a list. The snapshot reads List Orders for
  ``order_status=OPEN`` page by page while ``has_next`` is true, and refuses
  a page that does not say whether the list goes on, one that goes on without
  a ``cursor`` or with a ``cursor`` an earlier page gave, and a list that
  still goes on after five pages. Every List Orders read that pages sends
  the ``cursor`` back percent-encoded, as one query value. The snapshot
  refuses unknown statuses. It retains OPEN, CANCEL_QUEUED and EDIT_QUEUED
  orders. An unclassified sell requires an explicit zero base hold. The
  snapshot can omit an unsized plain market or limit buy with a valid quote
  size. On the arm's own product the read of the arm's stops still refuses
  such a buy, so a close, an exit's cancel or a raise sends nothing while it
  rests. A fill whose ``trade_time`` is in RFC 3339 is still read.

A tick whose first read is refused stops before anything is sent, journaled
or saved, and releases its lock; a close answers ``venue_unavailable`` before
it reads, cancels or sells anything else. An empty list still reads as empty,
and a healthy reply reads exactly as before, with one request per list (per
page, for List Orders). The read of the arm's own stops refuses a repeated
``cursor`` at the page that repeats it, as the snapshot does.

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
from fakes.live_grant import write_grant

from krellbot import journal as kb_journal
from krellbot import run
from krellbot.config import ArmedPack, Config, save_config
from krellbot.pack.model import Candle
from krellbot.run.lock import TickLock
from krellbot.run.reconcile import OwnershipIdentity, project_ownership
from krellbot.storage.database import OperationalStore
from krellbot.venues.base import Balance, Fill, OpenOrder, Truth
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
C_OPEN = f"{C_LIST_ORDERS}?order_status=OPEN"
C_FILLS_PATH = "/api/v3/brokerage/orders/historical/fills"
C_FILLS = f"{C_FILLS_PATH}?limit=50"
C_REPLIES = {"balances": "accounts", "open_orders": "orders", "recent_fills": "fills"}
C_READS = [f"GET {C_ACCOUNTS}", f"GET {C_OPEN}", f"GET {C_FILLS}"]  # the snapshot's reads, in this order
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

    List Accounts, List Fills and the snapshot's List Orders read
    (``order_status=OPEN``) answer ``replies``: the healthy account, unless a
    test swaps one for the shape under test. With ``open_pages`` that List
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
                return self._page("stops", self.stop_pages)
            return _on_products(self.replies["orders"], query["product_ids"])
        if kind == "orders" and self.open_pages is not None:
            return self._page("open", self.open_pages)
        return self.replies[kind]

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
        return [request for request in self.requests() if request.startswith(f"GET {C_OPEN}")]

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
C_ORDER_ROW = "coinbase listed an open order it cannot read"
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
        *(
            _shape(
                "coinbase",
                "open_orders",
                f"{status}_{name}",
                _orders_page([_arm_stop(), {**row, "status": status}]),
                C_ORDER_ROW,
            )
            for status in ("CANCEL_QUEUED", "EDIT_QUEUED")
            for name, row in [
                ("empty_configuration", {**_hand_stop(), "order_configuration": {}}),
                ("missing_configuration", _without(_arm_stop(), "order_configuration")),
                ("bad_size", _arm_stop("lots")),
                ("missing_client", _without(_arm_stop(), "client_order_id")),
                ("bad_fill", {**_arm_stop(), "filled_size": "NaN"}),
                ("overfilled", {**_arm_stop(), "filled_size": "6"}),
                ("invalid_product", {**_arm_stop(), "product_id": "BTC"}),
                ("missing_side", _without(_arm_stop(), "side")),
                ("bad_trigger", _coinbase_stop(C_ENTRY + "_stop", "5", "NaN")),
            ]
        ),
        _shape("coinbase", "open_orders", "unreadable_row", _orders_page([_arm_stop("lots"), stops[1]]), C_ORDER_ROW),
        _shape("coinbase", "open_orders", "non_finite", _orders_page([_arm_stop("Infinity"), stops[1]]), C_ORDER_ROW),
        # An OPEN row without a size that could be a stop or a sell: only a buy that names no stop is left out.
        *(
            _shape("coinbase", "open_orders", name, _orders_page([*stops, row]), C_ORDER_ROW)
            for name, row in [
                ("missing_status", _without(_arm_stop(), "status")),
                ("null_status", {**_arm_stop(), "status": None}),
                ("empty_status", {**_arm_stop(), "status": ""}),
                ("numeric_status", {**_arm_stop(), "status": 1}),
                ("unknown_status", {**_arm_stop(), "status": "UNKNOWN_ORDER_STATUS"}),
                ("future_status", {**_arm_stop(), "status": "NEW_STATE"}),
                ("unclassified_sell_with_hold", _without(_arm_stop(), "order_configuration")),
                ("missing_base_partial_fill", _without_base(_arm_stop())),
                ("zero_base", _arm_stop("0")),
                ("negative_base", _arm_stop("-1")),
                (
                    "mixed_configuration",
                    {
                        **_sized_by_quote(),
                        "order_configuration": {"limit_limit_gtc": {"quote_size": "10"}, "trigger_bracket_gtc": {}},
                    },
                ),
                (
                    "nested_trigger",
                    {
                        **_sized_by_quote(),
                        "order_configuration": {"limit_limit_gtc": {"quote_size": "10", "stop_price": "5"}},
                    },
                ),
                ("unknown_box", {**_sized_by_quote(), "order_configuration": {"unknown": {"quote_size": "10"}}}),
                ("broken_box", {**_sized_by_quote(), "order_configuration": {"limit_limit_gtc": None}}),
                ("contradictory_type", {**_sized_by_quote(), "order_type": "STOP_LIMIT"}),
                ("missing_quote", {**_sized_by_quote(), "order_configuration": {"limit_limit_gtc": {}}}),
                ("bad_quote", {**_sized_by_quote(), "order_configuration": {"limit_limit_gtc": {"quote_size": "NaN"}}}),
                ("attached_stop", {**_sized_by_quote(), "attached_order_configuration": {"trigger_bracket_gtc": {}}}),
                ("sell_sized_by_quote", _sized_by_quote(side="SELL")),
                (
                    "sell_of_null_size_on_the_arms_product",
                    _sized_by_quote(product_id=C_PAIR, side="SELL", base_size=None),
                ),
                ("stop_buy_sized_by_quote", _sized_by_quote(box="stop_limit_stop_limit_gtc")),
                ("trigger_buy_sized_by_quote", _sized_by_quote(box="trigger_bracket_gtc")),
                ("buy_without_a_configuration", _without(_sized_by_quote(), "order_configuration", "filled_size")),
                (
                    "buy_of_an_empty_configuration",
                    {**_without(_sized_by_quote(), "filled_size"), "order_configuration": {}},
                ),
                ("no_side_sized_by_quote", _without(_sized_by_quote(), "side")),
                ("null_side_sized_by_quote", _sized_by_quote(side=None)),
                ("unknown_side_sized_by_quote", _sized_by_quote(side="UNKNOWN_ORDER_SIDE")),
            ]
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


# ---- a live arm in an isolated home ------------------------------------------------------


@pytest.fixture
def live_home(home, monkeypatch, fresh_keyring, live_capable_release):
    """An isolated ``KRELLBOT_HOME`` for a live tick: the fake keyring, live enabled, the release gate patched."""
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    return home


def _arm_live(home: Path, account: _KrakenAccount | _CoinbaseAccount) -> None:
    """A live arm on the account's venue and pair, under the operator's grant, that bought QTY at ENTRY_BAR."""
    venue, pair = account.venue, account.pair
    write_grant(home, venue=venue, pair=pair)
    pack = {
        "schema_version": 1,
        "id": PACK,
        "version": VERSION,
        "label": "Partial snapshot",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 50}},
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


def _close(home: Path, account: _KrakenAccount | _CoinbaseAccount, adapter: object) -> run.ClosePositionResult:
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
def test_coinbase_snapshot_leaves_out_an_open_buy_it_cannot_size_that_names_no_stop(row):
    """Such a buy is not the arm's stop, and no reader of the snapshot's open orders counts it.

    The tick, Close and ``held_by_own_stops`` count only a row with a stop
    price or a sell, and a stop price is read only from a stop configuration.
    So the snapshot leaves the buy out, as it did before it refused rows,
    and reads the rest as it always has.
    """
    account = _CoinbaseAccount()
    account.swap("open_orders", _orders_page([_arm_stop(), row, _hand_stop()]))

    truth = account.adapter().snapshot()

    assert _as_read("coinbase", truth) == _as_read("coinbase", _healthy("coinbase"))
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


def test_coinbase_snapshot_keeps_only_the_open_rows_of_its_order_list():
    """A row of another status is no open order, and is left out before it is read."""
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
    assert account.open_reads() == [f"GET {C_OPEN}"] + [f"GET {C_OPEN}&cursor=page-{n}" for n in range(2, pages + 1)]


def test_coinbase_reads_150_open_orders_listed_100_a_page_in_two_requests():
    rows = _person_stops(150)
    account = _CoinbaseAccount()
    account.open_pages = [_orders_page(rows[:100], cursor="page-2"), _orders_page(rows[100:])]

    truth = account.adapter().snapshot()

    assert len(truth.open_orders) == 150
    assert account.requests() == [*C_READS[:2], f"GET {C_OPEN}&cursor=page-2", C_READS[2], C_LOOKUP]


@pytest.mark.parametrize("after", ["the_list_goes_on", "the_list_then_ends"])
def test_coinbase_refuses_an_open_order_page_that_gives_a_cursor_again(after):
    """Reading on would list the same orders again, or read to the five-page bound for nothing."""
    account = _CoinbaseAccount()
    again = _orders_page(_person_stops(1), cursor="c-1")
    rest = [again] * 4 if after == "the_list_goes_on" else [_orders_page(_person_stops(1))]
    account.open_pages = [_orders_page([_arm_stop()], cursor="c-1"), again, *rest]

    with pytest.raises(RuntimeError, match="coinbase gave an order-list cursor it gave before"):
        account.adapter().snapshot()

    assert account.open_reads() == [f"GET {C_OPEN}", f"GET {C_OPEN}&cursor=c-1"]


def test_coinbase_refuses_an_open_order_cursor_that_comes_back_after_another():
    """A cursor is checked against every cursor an earlier page gave, not only the last one."""
    account = _CoinbaseAccount()
    account.open_pages = [_orders_page(_person_stops(1), cursor=cursor) for cursor in ("c-a", "c-b", "c-a", "c-b")]
    account.open_pages.append(_orders_page([]))

    with pytest.raises(RuntimeError, match="coinbase gave an order-list cursor it gave before"):
        account.adapter().snapshot()

    assert account.open_reads() == [f"GET {C_OPEN}", f"GET {C_OPEN}&cursor=c-a", f"GET {C_OPEN}&cursor=c-b"]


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

    assert account.open_reads() == [f"GET {C_OPEN}"] + [f"GET {C_OPEN}&cursor=c-{n}" for n in range(1, 5)]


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

    assert account.open_reads() == [f"GET {C_OPEN}", f"GET {C_OPEN}&cursor=page-2"]


@pytest.mark.parametrize(("second_page", "raised"), LATER_PAGE_FAILURES)
def test_a_close_answers_venue_unavailable_when_a_later_open_order_page_fails(live_home, second_page, raised):
    del raised  # the close answers the same code whatever the page raised
    account = _CoinbaseAccount()
    _arm_live(live_home, account)
    account.open_pages = [_orders_page([_arm_stop(), _hand_stop()], cursor="page-2"), second_page]
    files, records = _files(live_home), _records(live_home)

    result = _close(live_home, account, account.adapter())

    assert (result.code, result.ok, result.effect) == ("venue_unavailable", False, "refused")
    assert account.requests() == [*C_READS[:2], f"GET {C_OPEN}&cursor=page-2"], "nothing cancelled or sold"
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


@pytest.mark.parametrize("read", sorted(OWN_STOP_READS))
@pytest.mark.usefixtures("live_capable_release")
def test_the_arms_stop_read_refuses_the_persons_buy_it_cannot_size_on_the_arms_product(read):
    """The snapshot leaves such a buy out, but the read of the arm's own stops still refuses it.

    ``own_stops``, ``cancel_stops`` and ``raise_linked_stop`` read every
    resting order on the product and refuse one they cannot size, before
    anything is sent, as they did before the snapshot paged.
    """
    account = _CoinbaseAccount()
    account.swap("open_orders", _orders_page([_arm_stop(), _sized_by_quote(product_id=C_PAIR), _hand_stop()]))

    with pytest.raises(RuntimeError, match="coinbase listed a resting order it cannot read"):
        OWN_STOP_READS[read](account.adapter())

    assert [request.split("?")[0] for request in account.requests()] == [f"GET {C_LIST_ORDERS}"], (
        "one read, nothing sent"
    )


def test_a_close_beside_the_persons_buy_it_cannot_size_on_the_arms_product_cancels_and_sells_nothing(live_home):
    """The close reads its snapshot, then its cancel's own read of the arm's stops refuses the buy."""
    account = _CoinbaseAccount()
    _arm_live(live_home, account)
    account.swap("open_orders", _orders_page([_arm_stop(), _sized_by_quote(product_id=C_PAIR), _hand_stop()]))

    result = _close(live_home, account, account.adapter())

    assert (result.code, result.ok, result.effect) == ("stop_cancel_failed", False, "refused")
    reads = account.requests()
    assert reads[: len(C_READS)] == C_READS, "the snapshot reads first"
    assert reads[-1].startswith(f"GET {C_LIST_ORDERS}?product_ids="), "the arm's stop read refuses last"
    assert [request for request in reads if not request.startswith("GET ")] == [], "nothing cancelled or sold"
    assert _owned(live_home, account) == QTY
    assert _lock_is_free(live_home, "coinbase")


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

    with pytest.raises(RuntimeError, match="incomplete Kraken resend lookup"):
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


@pytest.mark.parametrize("status", ["PENDING", "QUEUED", "EXPIRED", "FAILED"])
def test_coinbase_snapshot_skips_known_non_open_status_before_size_validation(status):
    account = _CoinbaseAccount()
    account.swap(
        "open_orders", _orders_page([_arm_stop(), {**_hand_stop(), "status": status, "order_configuration": {}}])
    )
    assert account.adapter().snapshot().open_orders == _healthy("coinbase").open_orders[:1]


def test_coinbase_quote_buy_without_base_size_does_not_use_filled_quantity_as_order_size():
    account = _CoinbaseAccount()
    account.swap("open_orders", _orders_page([_arm_stop(), _without_base(_sized_by_quote())]))
    assert account.adapter().snapshot().open_orders == _healthy("coinbase").open_orders[:1]


@pytest.mark.parametrize("read", sorted(OWN_STOP_READS))
@pytest.mark.usefixtures("live_capable_release")
@pytest.mark.parametrize("size", [None, "NaN", "Infinity", "0", "-1"])
def test_coinbase_unusable_resting_order_size_blocks_writes_even_with_filled_size(read, size):
    account = _CoinbaseAccount()
    row = _sized_by_quote(product_id=C_PAIR, base_size=size)
    account.swap("open_orders", _orders_page([_arm_stop(), _without_base(row) if size is None else row]))
    with pytest.raises(RuntimeError, match="coinbase listed a resting order it cannot read"):
        OWN_STOP_READS[read](account.adapter())
    assert [request.split("?")[0] for request in account.requests()] == [f"GET {C_LIST_ORDERS}"]


@pytest.mark.parametrize("status", ["CANCEL_QUEUED", "EDIT_QUEUED"])
@pytest.mark.parametrize("filled", ["0", "2"])
def test_coinbase_snapshot_preserves_queued_stop_and_only_credits_its_remainder(status, filled):
    account = _CoinbaseAccount()
    account.swap("open_orders", _orders_page([{**_arm_stop(), "status": status, "filled_size": filled}]))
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
    "hold", ["missing", "malformed", "wrong_currency", "duplicate", None, "bad", "NaN", "Infinity", "-1", "5"]
)
@pytest.mark.parametrize("action", ["snapshot", "tick", "close"])
def test_coinbase_unclassified_sell_requires_one_explicit_zero_hold_before_writes(live_home, hold, action):
    account = _unclassified_sell_account(hold)
    _arm_live(live_home, account)
    adapter = account.adapter(live_home)
    files, records = _files(live_home), _records(live_home)
    if action == "close":
        result = _close(live_home, account, adapter)
        assert (result.code, result.ok, result.effect) == ("venue_unavailable", False, "refused")
    else:
        with pytest.raises(RuntimeError, match=re.escape(C_ORDER_ROW)):
            if action == "snapshot":
                adapter.snapshot()
            else:
                run.tick(
                    venue="coinbase",
                    venue_obj=adapter,
                    reader=lambda _venue, _pair: _bars(HOLD),
                    home=live_home,
                    clock=lambda: NOW + 60,
                )
    assert account.requests() == account.snapshot_reads(3)
    assert (_records(live_home), _files(live_home), _ledger(live_home)) == (records, files, [])
    assert _owned(live_home, account) == QTY
    assert _lock_is_free(live_home, "coinbase")


def test_coinbase_explicit_zero_hold_preserves_unclassified_sell_identity_without_credit():
    truth = _unclassified_sell_account("0.00").adapter().snapshot()
    arm, external = truth.open_orders
    assert arm.coid == C_ENTRY + "_stop"
    assert (external.coid, external.qty) == ("my-own-stop", Decimal(0))
