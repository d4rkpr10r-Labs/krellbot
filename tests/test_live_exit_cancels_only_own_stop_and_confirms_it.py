"""A live exit cancels only the strategy's own stop, and sells only once that stop is gone.

Kraken and Coinbase ``cancel_stops`` take the arm's order coids (``own``):

* only the stops whose client reference belongs to the arm are cancelled.
  On Kraken that is a stop whose ``cl_ord_id`` is an arm coid (a repaired
  stop), or whose ``refid`` leads to an order whose ``cl_ord_id`` is one
  (the entry's conditional close). On Coinbase it is a stop whose
  ``client_order_id`` is an arm coid, or one plus ``_stop`` (the entry's
  stop). Stops the person placed by hand stay, whatever they look like;
* Coinbase sends one Cancel Orders request (``orders/batch_cancel``) and
  reads its ``results``: a cancel that was not submitted is never taken as
  done;
* both then read the open orders again and raise unless the arm's stops are
  gone;
* a stop read that is not complete is never an empty book: a malformed
  Kraken OpenOrders reply, or a Coinbase list that is malformed or still
  says ``has_next`` at its bound, raises before or after the cancel;
* neither is a row of the arm's that cannot be told from a stop or
  cancelled: a Kraken order with no order type and no trigger price, a
  Coinbase stop with no ``order_id``, an unreadable ``stop_price`` or no
  ``order_configuration``. Such a row of someone else's is left alone.

``run.tick``'s exit sells only after that confirmation. Otherwise it holds
the exit, journals ``intent_refused: stop_cancel_failed`` and Operations
raises a warning, as the close already did. Base the venue lost while the
stop was cancelled comes off what is sold, and so does what the arm's stop
sold since the snapshot before the cancel, even when base arrived
meanwhile or the cancel released a hold Coinbase keeps out of
``available_balance``. The close leaves the person's stops too, and no
longer refuses because of them.

Both adapters run over fake transports that answer as the venues document.
The release gate is patched in-process (``live_capable_release``);
``PAPER_ONLY_RELEASE`` stays True.
"""

from __future__ import annotations

import json
import urllib.parse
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
from krellbot.application import alerts, operations
from krellbot.config import ArmedPack, Config, save_config
from krellbot.execution import obligations as kb_obligations
from krellbot.pack.model import Candle
from krellbot.release_policy import PaperOnlyReleaseError
from krellbot.run.reconcile import OwnershipIdentity, project_ownership
from krellbot.storage.database import StoreFull
from krellbot.venues.coinbase import CoinbaseVenue
from krellbot.venues.kraken import KrakenVenue

PACK = "own-stop-exit"
VERSION = "1.0.0"
H = 3_600_000
ENTRY_BAR = 2 * H
NOW = 1_700_000_000
EXTERNAL = Decimal(100)  # base the account holds that is not the strategy's
STOP = "6"

# The pack enters when close crosses above sma2 and exits when it crosses below.
ENTRY = ("10", "10", "12")  # entry signal on bar 2
HOLD = (*ENTRY, "13")  # bar 3 neither enters nor exits
EXIT = (*HOLD, "10")  # exit signal on bar 4
AFTER = (*EXIT, "9")  # bar 5 neither enters nor exits

KRAKEN_KEY = "FAKE_KEY_FOR_KRAKEN_TESTS"
KRAKEN_SECRET = "kQH5HW/8p1uGOVjbgWA7FunAmGO8lsSUXNsu3eow76sz84Q18fWxnyRzBHCd3pd5nE9qa99HAZtuZuj6F1huXg=="
COINBASE_KEY = "organizations/fake-org/apiKeys/fake-coinbase-key-001"
COINBASE_SECRET = "AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQGKiOPddAnxlf1S2y08ul1yymcJvx2UEhvzdIgBtA9vXA=="

COINBASE_CANCEL_PATH = "/api/v3/brokerage/orders/batch_cancel"


def _candle(i: int, close: str) -> Candle:
    c = Decimal(close)
    return Candle(ts_ms=i * H, open=c, high=c + 1, low=c - 1, close=c, volume=Decimal(100))


def _bars(closes: tuple[str, ...]) -> list[Candle]:
    return [_candle(i, close) for i, close in enumerate(closes)]


def _bar_ts(closes: tuple[str, ...]) -> int:
    return (len(closes) - 1) * H


def _coid(venue: str, pair: str, intent: str, bar_ts: int) -> str:
    return run.coid_for(pack_id=PACK, pack_version=VERSION, venue=venue, pair=pair, bar_ts=bar_ts, intent=intent)


def _other_pack_coid(venue: str, pair: str) -> str:
    """The entry coid another pack would use on the same bar: never this arm's."""
    return run.coid_for(
        pack_id="another-pack", pack_version=VERSION, venue=venue, pair=pair, bar_ts=ENTRY_BAR, intent="entry"
    )


def _write_pack(home: Path, *, venue: str, pair: str) -> Path:
    body = {
        "schema_version": 1,
        "id": PACK,
        "version": VERSION,
        "label": "Own stop exit",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 50}},
        "markets": [{"venue": venue, "pair": pair}],
    }
    path = home / "packs" / f"{PACK}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


def _arm(home: Path, *, venue: str, pair: str) -> None:
    armed = ArmedPack(
        pack_path=str(_write_pack(home, venue=venue, pair=pair)),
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


def _journal_tick(home: Path, *, venue: str, pair: str, bar_ts: int, reason: str, coid: str, qty: str) -> None:
    """A tick record as the engine writes it: an entry (``qty`` bought) or a stop repair."""
    kb_journal.append(
        {
            "ts": 2,
            "kind": "tick",
            "venue": venue,
            "pack": PACK,
            "bar_ts": bar_ts,
            "detail": {
                "pair": pair,
                "mode": "live",
                "reason": reason,
                "entry_qty": qty,
                "exit_qty": "0",
                "stop_qty": "0",
                "entry_coid": coid,
            },
        }
    )


def _records(home: Path) -> list[dict]:
    return [r for r in kb_journal.read_records_lenient(home) if r.get("kind") == "tick" and r.get("pack") == PACK]


def _record_at(home: Path, bar_ts: int) -> dict:
    [record] = [r for r in _records(home) if r.get("bar_ts") == bar_ts and "resolved_coid" not in r["detail"]]
    return record


# ---- Kraken, as documented ---------------------------------------------------------------

K_PAIR, K_BASE = "SUIUSD", "SUI"
K_ENTRY_TXID = "OENTRY-AAAAA-BBBBBB"
K_ARM_STOP = "OSTOPA-AAAAA-BBBBBB"  # the entry's conditional close
K_REPAIRED = "OSTOPR-AAAAA-BBBBBB"  # a stop the tick repaired, under its own cl_ord_id
K_HAND = "OHAND1-AAAAA-BBBBBB"  # the person's stop: no client reference at all
K_HAND_TAGGED = "OHAND2-AAAAA-BBBBBB"  # the person's stop under their own cl_ord_id
K_HAND_BUY = "OPBUY1-AAAAA-BBBBBB"  # the person's own buy, no cl_ord_id
K_HAND_CLOSE = "OHAND3-AAAAA-BBBBBB"  # the conditional close of the person's buy
K_OTHER_PAIR = "OETH01-AAAAA-BBBBBB"  # a stop of the arm's entry coid on another pair


class _KrakenBook(FakeKrakenTransport):
    """A Kraken account as documented.

    Get Open Orders and Get Closed Orders apply the ``cl_ord_id`` and
    ``userref`` filters and show each order's ``cl_ord_id`` and ``refid``.
    Query Orders Info shows any order by txid. Cancel Order moves one resting
    order to the closed book (``cancel``: ``accept``), answers an error body
    (``refuse``), or answers that the cancel is pending and leaves the order
    open (``pending``). With ``fills_on_cancel`` the stop first executes that
    much, as a stop can between the tick's read and its cancel; with
    ``unlinked_fill`` that trade names an order Query Orders does not show.
    A market sell executes in full, moves the balance and adds a trade; a
    stop-loss sell (a repaired stop) rests unexecuted. With
    ``arrives_on_cancel`` that much base lands in the account as the cancel
    is applied (a deposit, or another order settling), so the balance does
    not show what the stop sold. ``incomplete`` makes Get Open Orders answer
    ``incomplete_reply`` instead of the book: on every read (``always``) or
    once a cancel has been applied (``after_cancel``), except a snapshot's
    read, which still shows the book. ``ambiguous`` makes
    the unfiltered Get Open Orders show the arm's stop (``arm_txid``) open
    and rewritten by ``ambiguous_shape``, at the same two moments.
    ``fills_before_cancel`` executes the arm's stop in full just before the
    first unfiltered Get Open Orders that is not part of a snapshot (a
    snapshot reads the balance first): the cancel's own read of the book, as
    a stop can between the tick's read and its cancel. With ``hide_new_fills`` the
    first Get Trades History after a stop executes lists no trades.
    With ``hide_records`` Query Orders no longer shows the arm's stop once a
    cancel has been applied. A snapshot's Get Open Orders (the one that
    follows a balance read) leaves out the txids in ``off_snapshot``, as a
    stop that comes onto the book after the snapshot. A ``pending`` cancel is
    remembered, and ``apply_pending_cancels`` applies it later.
    """

    def __init__(self, *, base: Decimal, open_rows: dict[str, dict], closed_rows: dict[str, dict]) -> None:
        super().__init__(
            asset_pairs={K_PAIR: {"ordermin": "0.01", "costmin": "0.5", "lot_decimals": 5, "pair_decimals": 4}},
            balances={"USD": "1000", K_BASE: str(base)},
            ticker_last="13",
        )
        self.open_rows = dict(open_rows)
        self.closed_rows = dict(closed_rows)
        self.trades: dict[str, dict] = {}
        self.cancel = "accept"
        self.fills_on_cancel = Decimal(0)
        self.incomplete: str | None = None
        self.incomplete_reply: dict = {}
        self.arrives_on_cancel = Decimal(0)
        self.unlinked_fill = False
        self.ambiguous: str | None = None
        self.ambiguous_shape = "no_ordertype"
        self.arm_txid = ""
        self.fills_before_cancel = False
        self.hide_new_fills = False
        self.hide_records = False
        self.off_snapshot: set[str] = set()
        self.pending_cancels: list[str] = []
        self._hide_trades = False
        self._after_balance = False
        self._cancel_applied = False
        self._txids = 0

    def post(self, url: str, form: dict[str, str], headers: dict[str, str]) -> dict:
        endpoint = url.rsplit("/", 1)[-1]
        after_balance, self._after_balance = self._after_balance, endpoint == "Balance"
        if endpoint not in {"OpenOrders", "ClosedOrders", "TradesHistory", "QueryOrders", "AddOrder", "CancelOrder"}:
            return super().post(url, form, headers)
        self.calls.append(KrakenCall(url=url, form=dict(form), headers=dict(headers)))
        if endpoint == "OpenOrders":
            unfiltered = "cl_ord_id" not in form and "userref" not in form
            if self.fills_before_cancel and unfiltered and not after_balance:
                self.fills_before_cancel = False
                self._fill_the_arms_stop()
            if self._now(self.incomplete) and not (unfiltered and after_balance):
                return json.loads(json.dumps(self.incomplete_reply))
            rows = self._filtered(self.open_rows, form)
            if unfiltered and after_balance:
                rows = {txid: row for txid, row in rows.items() if txid not in self.off_snapshot}
            if self._now(self.ambiguous) and "cl_ord_id" not in form and "userref" not in form:
                arm = self.open_rows.get(self.arm_txid) or self.closed_rows[self.arm_txid]
                rows[self.arm_txid] = KRAKEN_AMBIGUOUS[self.ambiguous_shape]({**arm, "status": "open"})
            return {"error": [], "result": {"open": rows}}
        if endpoint == "ClosedOrders":
            rows = self._filtered(self.closed_rows, form)
            return {"error": [], "result": {"closed": rows, "count": len(rows)}}
        if endpoint == "TradesHistory":
            if self._hide_trades:
                self._hide_trades = False
                return {"error": [], "result": {"trades": {}, "count": 0}}
            return {"error": [], "result": {"trades": dict(self.trades), "count": len(self.trades)}}
        if endpoint == "QueryOrders":
            known = {**self.open_rows, **self.closed_rows}
            if self.hide_records and self._cancel_applied:
                known.pop(self.arm_txid, None)
            asked = [txid for txid in str(form.get("txid", "")).split(",") if txid]
            return {"error": [], "result": {txid: dict(known[txid]) for txid in asked if txid in known}}
        if endpoint == "CancelOrder":
            return self._cancel(form["txid"])
        return self._add_order(form)

    def _now(self, when: str | None) -> bool:
        return when == "always" or (when == "after_cancel" and self._cancel_applied)

    def _fill_the_arms_stop(self) -> None:
        row = self.open_rows.pop(self.arm_txid)
        self._execute(self.arm_txid, Decimal(row["vol"]), ordertype="stop-loss")
        self.balances[K_BASE] = str(Decimal(self.balances[K_BASE]) + self.arrives_on_cancel)
        self.closed_rows[self.arm_txid] = {**row, "status": "closed", "vol_exec": row["vol"]}

    def cancels(self) -> list[str]:
        return [c.form["txid"] for c in self.calls if c.url.endswith("/CancelOrder")]

    def market_sells(self) -> list[Decimal]:
        return [
            Decimal(c.form["volume"])
            for c in self.calls
            if c.url.endswith("/AddOrder") and c.form.get("ordertype") == "market" and c.form.get("type") == "sell"
        ]

    def _cancel(self, txid: str) -> dict:
        if self.cancel == "refuse":
            return {"error": ["EService:Unavailable"]}
        if self.cancel == "pending":
            self.pending_cancels.append(txid)
            return {"error": [], "result": {"count": 1, "pending": True}}
        row = self.open_rows.pop(txid, None)
        if row is None:
            return {"error": ["EOrder:Unknown order"]}
        if self.fills_on_cancel > 0:
            self._execute(
                "OUNSEEN-AAAAA-BBBBBB" if self.unlinked_fill else txid, self.fills_on_cancel, ordertype="stop-loss"
            )
        self.balances[K_BASE] = str(Decimal(self.balances[K_BASE]) + self.arrives_on_cancel)
        executed = Decimal(row.get("vol_exec") or "0") + self.fills_on_cancel
        self.closed_rows[txid] = {**row, "status": "canceled", "vol_exec": str(executed)}
        self._cancel_applied = True
        return {"error": [], "result": {"count": 1}}

    def apply_pending_cancels(self) -> None:
        """Kraken applies each cancel it answered as pending: the order closes as cancelled."""
        for txid in self.pending_cancels:
            row = self.open_rows.pop(txid)
            self.closed_rows[txid] = {**row, "status": "canceled"}
        self.pending_cancels = []
        self._cancel_applied = True

    def _execute(self, txid: str, qty: Decimal, *, ordertype: str) -> None:
        self._hide_trades = self.hide_new_fills and ordertype != "market"
        self.list_trade(txid, qty, ordertype=ordertype)
        self.balances[K_BASE] = str(Decimal(self.balances[K_BASE]) - qty)

    def list_trade(self, txid: str, qty: Decimal, *, ordertype: str) -> None:
        """Trades History lists a trade of ``txid``; the balance is left as it is."""
        self.trades[f"T{txid}"] = {
            "ordertxid": txid,
            "pair": K_PAIR,
            "time": 1_700_000_100.25,
            "type": "sell",
            "ordertype": ordertype,
            "price": "13.0000",
            "cost": str(qty * 13),
            "fee": "0.01",
            "vol": str(qty),
            "margin": "0.00000",
            "misc": "",
        }

    @staticmethod
    def _filtered(rows: dict[str, dict], form: dict[str, str]) -> dict[str, dict]:
        if "cl_ord_id" in form:
            return {t: dict(r) for t, r in rows.items() if r.get("cl_ord_id") == form["cl_ord_id"]}
        if "userref" in form:
            return {t: dict(r) for t, r in rows.items() if int(r.get("userref") or 0) == int(form["userref"])}
        return {t: dict(r) for t, r in rows.items()}

    def stop_placements(self) -> list[Decimal]:
        return [
            Decimal(c.form["volume"])
            for c in self.calls
            if c.url.endswith("/AddOrder") and c.form.get("ordertype") == "stop-loss"
        ]

    def _add_order(self, form: dict[str, str]) -> dict:
        self._txids += 1
        txid = f"OADD{self._txids:02d}-AAAAA-BBBBBB"
        if form.get("ordertype") == "stop-loss":
            # A repaired stop rests, unexecuted, under its cl_ord_id.
            assert form.get("type") == "sell"
            self.open_rows[txid] = {
                **_kraken_stop(Decimal(form["volume"]), cl_ord_id=form.get("cl_ord_id")),
                "stopprice": form["price"],
            }
            return {"error": [], "result": {"descr": {"order": f"sell {form['volume']}"}, "txid": [txid]}}
        assert form.get("ordertype") == "market", "this suite only exits and re-protects"
        qty = Decimal(form["volume"])
        self.closed_rows[txid] = order_info(
            vol=form["volume"],
            vol_exec=form["volume"],
            status="closed",
            pair=form["pair"],
            side=form["type"],
            ordertype="market",
            cl_ord_id=form.get("cl_ord_id"),
            userref=int(form.get("userref") or 0),
        )
        self._execute(txid, qty, ordertype="market")
        return {"error": [], "result": {"descr": {"order": f"{form['type']} {form['volume']}"}, "txid": [txid]}}


def _kraken_stop(qty: Decimal, *, cl_ord_id: str | None = None, refid: str | None = None, pair: str = K_PAIR) -> dict:
    return order_info(
        vol=str(qty),
        vol_exec="0.00000000",
        status="open",
        pair=pair,
        side="sell",
        ordertype="stop-loss",
        stopprice=STOP,
        cl_ord_id=cl_ord_id,
        refid=refid,
    )


def _kraken_book(qty: Decimal, *, arm_stop: str = "entry") -> _KrakenBook:
    """The arm owns ``qty`` with its stop resting, beside three stops the person placed by hand."""
    entry_coid = _coid("kraken", K_PAIR, "entry", ENTRY_BAR)
    open_rows = {
        K_HAND: _kraken_stop(Decimal(40)),
        K_HAND_TAGGED: _kraken_stop(Decimal(30), cl_ord_id="my-own-stop"),
        K_HAND_CLOSE: _kraken_stop(Decimal(20), refid=K_HAND_BUY),
        K_OTHER_PAIR: _kraken_stop(Decimal(1), cl_ord_id=entry_coid, pair="ETHUSD"),
    }
    if arm_stop == "entry":
        open_rows[K_ARM_STOP] = _kraken_stop(qty, refid=K_ENTRY_TXID)
    else:
        open_rows[K_REPAIRED] = _kraken_stop(qty, cl_ord_id=_coid("kraken", K_PAIR, "stop", 3 * H))
    closed_rows = {
        K_ENTRY_TXID: order_info(
            vol=str(qty), vol_exec=str(qty), status="closed", pair=K_PAIR, side="buy", cl_ord_id=entry_coid
        ),
        K_HAND_BUY: order_info(vol="20", vol_exec="20", status="closed", pair=K_PAIR, side="buy"),
    }
    return _KrakenBook(base=qty + EXTERNAL, open_rows=open_rows, closed_rows=closed_rows)


class _KrakenClock:
    """Epoch-microsecond clock that only moves on ``sleep``: Kraken's call spacing never waits."""

    def __init__(self) -> None:
        self.us = 1_700_000_000_000_000

    def now(self) -> int:
        return self.us

    def sleep(self, seconds: float) -> None:
        self.us += round(seconds * 1_000_000)


def _kraken_venue(book: _KrakenBook, home: Path, clock: _KrakenClock | None = None) -> KrakenVenue:
    clock = clock or _KrakenClock()
    return KrakenVenue(KRAKEN_KEY, KRAKEN_SECRET, book, now_ms=clock.now, home=home, sleep=clock.sleep)


# ---- Coinbase, as documented -------------------------------------------------------------

C_PAIR, C_BASE = "BTC-USD", "BTC"


class _CoinbaseBook(FakeCoinbaseTransport):
    """A Coinbase account as documented.

    List Orders applies the ``product_ids``, ``order_status`` and ``order_ids``
    filters. Cancel Orders (``orders/batch_cancel``) answers one ``results``
    entry per order. ``cancel`` picks the answer: ``accept`` marks the order
    ``CANCELLED``; ``queued`` submits the cancel but leaves the order
    ``CANCEL_QUEUED``; ``omit`` answers no result for it; ``bare`` answers
    ``{"success": true}`` with no ``results``; any other value is a documented
    ``failure_reason`` (``ORDER_IS_FULLY_FILLED`` also executes the stop). With
    ``fills_on_cancel`` the stop first executes that much; with
    ``unlinked_fill`` that fill names an order List Orders does not show. A market IOC sell
    executes in full, moves the balance and adds a fill; a stop-limit GTC sell
    (a repaired stop) rests unexecuted. A request to the
    undocumented ``orders/cancel`` is recorded and answered as the generic
    fake answers any post, and changes nothing. ``incomplete`` makes List
    Orders filtered by product and status answer an incomplete page
    (``incomplete_page``: ``more_pages`` says ``has_next`` with a cursor on
    every page, ``no_cursor`` says ``has_next`` without one, ``malformed``
    has no order list): on every such read (``always``) or once a cancel has
    been applied (``after_cancel``). ``ambiguous`` makes those reads show the
    arm's stop (``arm_client``) as ``OPEN`` and rewritten by
    ``ambiguous_shape``, at the same two moments. ``arrives_on_cancel`` lands
    that much base as an accepted cancel is applied. With ``holds`` the
    accounts answer the documented ``available_balance``: base held by a
    resting sell order is not available. ``fills_before_cancel`` executes
    the arm's stop in full just before the first List Orders read by product
    and status (the one before the cancel). With ``hide_new_fills`` the
    first List Fills after a stop executes lists no fills. With
    ``hide_records`` List Orders' ``order_ids`` filter no longer shows the
    arm's stop once a cancel has been applied. The snapshot's List Orders
    (``OPEN``, no product) leaves out the stops whose ``client_order_id`` is
    in ``off_snapshot``, as a stop that comes onto the book after the
    snapshot.
    ``accepted_open`` submits a cancel but leaves the order ``OPEN``, as one
    Coinbase has not applied yet; ``apply_pending_cancels`` applies it.
    """

    def __init__(self, *, base: Decimal, rows: list[dict]) -> None:
        super().__init__(
            product={
                "product_id": C_PAIR,
                "base_increment": "0.00000001",
                "quote_increment": "0.01",
                "base_min_size": "0.00000001",
                "quote_min_size": "1",
                "price": "13",
            }
        )
        self.order_rows = [dict(row) for row in rows]
        self.fill_rows: list[dict] = []
        self.balances = {"USD": Decimal(1000), C_BASE: base}
        self.cancel = "accept"
        self.fills_on_cancel = Decimal(0)
        self.incomplete: str | None = None
        self.incomplete_page = "more_pages"
        self.ambiguous: str | None = None
        self.ambiguous_shape = "no_order_id"
        self.arm_client = ""
        self.arrives_on_cancel = Decimal(0)
        self.unlinked_fill = False
        self.holds = False
        self.fills_before_cancel = False
        self.hide_new_fills = False
        self.hide_records = False
        self.off_snapshot: set[str] = set()
        self.pending_cancels: list[str] = []
        self._hide_fills = False
        self._cancel_applied = False

    def get(self, url: str, headers: dict[str, str]) -> dict:
        if "orders/historical/batch" in url:
            self.calls.append(CoinbaseCall(method="GET", url=url, headers=dict(headers)))
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
            if self.fills_before_cancel and "product_ids" in query and "order_status" in query:
                self.fills_before_cancel = False
                self._fill_the_arms_stop()
            rows = [
                dict(row)
                for row in self.order_rows
                if all(
                    row[field] in query[name]
                    for name, field in (
                        ("product_ids", "product_id"),
                        ("order_status", "status"),
                        ("order_ids", "order_id"),
                    )
                    if name in query
                )
            ]
            if "order_ids" in query and self.hide_records and self._cancel_applied:
                rows = [r for r in rows if r["client_order_id"] != self.arm_client]
            if "product_ids" in query and "order_status" in query and self._now(self.ambiguous):
                arm = next(dict(r) for r in self.order_rows if r["client_order_id"] == self.arm_client)
                rows = [r for r in rows if r["client_order_id"] != self.arm_client]
                rows.append(COINBASE_AMBIGUOUS[self.ambiguous_shape](json.loads(json.dumps(arm | {"status": "OPEN"}))))
            if "order_status" in query and "product_ids" not in query and "order_ids" not in query:
                rows = [r for r in rows if r["client_order_id"] not in self.off_snapshot]
            if "product_ids" in query and "order_status" in query and self._now(self.incomplete):
                return {
                    "more_pages": {"orders": rows, "has_next": True, "cursor": "next-page"},
                    "no_cursor": {"orders": rows, "has_next": True},
                    "malformed": {"orders": {"rows": rows}, "has_next": False},
                }[self.incomplete_page]
            return {"orders": rows, "has_next": False}
        if "orders/historical/fills" in url:
            self.calls.append(CoinbaseCall(method="GET", url=url, headers=dict(headers)))
            if self._hide_fills:
                self._hide_fills = False
                return {"fills": [], "cursor": ""}
            return {"fills": [dict(row) for row in self.fill_rows], "cursor": ""}
        if "/brokerage/accounts" in url:
            self.calls.append(CoinbaseCall(method="GET", url=url, headers=dict(headers)))
            return {
                "accounts": [
                    {
                        "currency": asset,
                        "available_balance": {"value": str(self._available(asset)), "currency": asset},
                        **({} if self.holds else {"hold": {"value": "0", "currency": asset}}),
                    }
                    for asset in self.balances
                ]
            }
        return super().get(url, headers)

    def post(self, url: str, body: dict, headers: dict[str, str]) -> dict:
        if url.endswith(COINBASE_CANCEL_PATH):
            self.calls.append(CoinbaseCall(method="POST", url=url, headers=dict(headers), body=dict(body)))
            return self._cancel(list(body["order_ids"]))
        if not url.endswith("/api/v3/brokerage/orders"):
            return super().post(url, body, headers)
        self.calls.append(
            CoinbaseCall(method="POST", url=url, headers=dict(headers), body=json.loads(json.dumps(body)))
        )
        coid = body["client_order_id"]
        stop = body["order_configuration"].get("stop_limit_stop_limit_gtc")
        if stop is not None:
            # A repaired stop rests, unexecuted, under its client_order_id.
            row = order_record(
                client_order_id=coid,
                status="OPEN",
                filled_size="0",
                base_size=stop["base_size"],
                product_id=C_PAIR,
                side="SELL",
                stop_price=stop["stop_price"],
            )
            self.order_rows.append(row)
            return {
                "success": True,
                "success_response": {"order_id": row["order_id"], "product_id": C_PAIR, "side": "SELL"},
            }
        size = Decimal(body["order_configuration"]["market_market_ioc"]["base_size"])
        row = order_record(
            client_order_id=coid,
            status="FILLED",
            filled_size=str(size),
            base_size=str(size),
            product_id=C_PAIR,
            side=body["side"],
        )
        self.order_rows.append(row)
        self._execute(row, size)
        return {
            "success": True,
            "success_response": {
                "order_id": row["order_id"],
                "product_id": C_PAIR,
                "side": body["side"],
                "client_order_id": coid,
            },
        }

    def _now(self, when: str | None) -> bool:
        return when == "always" or (when == "after_cancel" and self._cancel_applied)

    def _fill_the_arms_stop(self) -> None:
        row = next(r for r in self.order_rows if r["client_order_id"] == self.arm_client)
        size = Decimal(row["order_configuration"]["stop_limit_stop_limit_gtc"]["base_size"])
        row["status"], row["filled_size"] = "FILLED", str(size)
        self._execute(row, size)
        self.balances[C_BASE] += self.arrives_on_cancel

    def _available(self, asset: str) -> Decimal:
        """The balance, less (with ``holds``) what resting sells on the pair hold of it."""
        if not self.holds or asset != C_BASE:
            return self.balances[asset]
        held = sum(
            (
                Decimal(r["order_configuration"]["stop_limit_stop_limit_gtc"]["base_size"])
                - Decimal(r.get("filled_size") or "0")
                for r in self.order_rows
                if r["product_id"] == C_PAIR
                and r["side"] == "SELL"
                and r["status"] not in {"FILLED", "CANCELLED", "EXPIRED", "FAILED"}
                and "stop_limit_stop_limit_gtc" in r["order_configuration"]
            ),
            Decimal(0),
        )
        return self.balances[asset] - held

    def cancels(self) -> list[list[str]]:
        return [list(c.body["order_ids"]) for c in self.calls if c.method == "POST" and "cancel" in c.url]

    def cancel_urls(self) -> list[str]:
        return [c.url for c in self.calls if c.method == "POST" and "cancel" in c.url]

    def market_sells(self) -> list[Decimal]:
        return [
            Decimal(c.body["order_configuration"]["market_market_ioc"]["base_size"])
            for c in self.calls
            if c.method == "POST"
            and c.url.endswith("/orders")
            and c.body.get("side") == "SELL"
            and "market_market_ioc" in c.body.get("order_configuration", {})
        ]

    def stop_placements(self) -> list[Decimal]:
        return [
            Decimal(c.body["order_configuration"]["stop_limit_stop_limit_gtc"]["base_size"])
            for c in self.calls
            if c.method == "POST"
            and c.url.endswith("/orders")
            and "stop_limit_stop_limit_gtc" in c.body.get("order_configuration", {})
        ]

    def status_of(self, client_order_id: str) -> str:
        return next(r["status"] for r in self.order_rows if r["client_order_id"] == client_order_id)

    def _cancel(self, order_ids: list[str]) -> dict:
        if self.cancel == "bare":
            return {"success": True}
        results = []
        for order_id in order_ids:
            row = next((r for r in self.order_rows if r["order_id"] == order_id), None)
            if row is None or self.cancel == "omit":
                continue
            if self.cancel == "accepted_open":
                self.pending_cancels.append(order_id)
                results.append(
                    {"success": True, "failure_reason": "UNKNOWN_CANCEL_FAILURE_REASON", "order_id": order_id}
                )
                continue
            if self.cancel in {"accept", "queued"}:
                if self.fills_on_cancel > 0:
                    row["filled_size"] = str(Decimal(row.get("filled_size") or "0") + self.fills_on_cancel)
                    self._execute(
                        row | {"order_id": "order-not-listed"} if self.unlinked_fill else row, self.fills_on_cancel
                    )
                if self.cancel == "accept":
                    self.balances[C_BASE] += self.arrives_on_cancel
                row["status"] = "CANCELLED" if self.cancel == "accept" else "CANCEL_QUEUED"
                self._cancel_applied = self._cancel_applied or self.cancel == "accept"
                results.append(
                    {"success": True, "failure_reason": "UNKNOWN_CANCEL_FAILURE_REASON", "order_id": order_id}
                )
                continue
            if self.cancel == "ORDER_IS_FULLY_FILLED":
                size = Decimal(row["order_configuration"]["stop_limit_stop_limit_gtc"]["base_size"])
                row["status"], row["filled_size"] = "FILLED", str(size)
                self._execute(row, size)
            results.append({"success": False, "failure_reason": self.cancel, "order_id": order_id})
        return {"results": results}

    def apply_pending_cancels(self) -> None:
        """Coinbase applies each cancel it submitted but left open: the order is cancelled."""
        for order_id in self.pending_cancels:
            next(r for r in self.order_rows if r["order_id"] == order_id)["status"] = "CANCELLED"
        self.pending_cancels = []
        self._cancel_applied = True

    def _execute(self, row: dict, qty: Decimal) -> None:
        self._hide_fills = (
            self.hide_new_fills
            and row.get("side") == "SELL"
            and "stop_limit_stop_limit_gtc" in row.get("order_configuration", {})
        )
        self.list_fill(row, qty)
        self.balances[C_BASE] -= qty

    def list_fill(self, row: dict, qty: Decimal) -> None:
        """List Fills shows a fill of ``row``'s order; the balance is left as it is."""
        self.fill_rows.append(
            {
                "entry_id": f"fill-{row['order_id']}-{len(self.fill_rows)}",
                "trade_id": f"trade-{row['order_id']}",
                "order_id": row["order_id"],
                "trade_time": "2026-11-26T10:00:00Z",
                "trade_type": "FILL",
                "price": "13",
                "size": str(qty),
                "commission": "0.01",
                "product_id": C_PAIR,
                "side": "SELL",
            }
        )


def _coinbase_stop(client_order_id: str, qty: Decimal, *, product_id: str = C_PAIR, status: str = "OPEN") -> dict:
    return order_record(
        client_order_id=client_order_id,
        status=status,
        filled_size="0",
        base_size=str(qty),
        product_id=product_id,
        side="SELL",
        stop_price=STOP,
    )


def _coinbase_book(qty: Decimal, *, arm_stop: str = "entry") -> _CoinbaseBook:
    """The arm owns ``qty`` with its stop resting, beside stops the person placed by hand."""
    entry_coid = _coid("coinbase", C_PAIR, "entry", ENTRY_BAR)
    arm = (
        _coinbase_stop(entry_coid + "_stop", qty)
        if arm_stop == "entry"
        else _coinbase_stop(_coid("coinbase", C_PAIR, "stop", 3 * H), qty)
    )
    rows = [
        order_record(
            client_order_id=entry_coid,
            status="FILLED",
            filled_size=str(qty),
            base_size=str(qty),
            product_id=C_PAIR,
            side="BUY",
        ),
        arm,
        _coinbase_stop("my-own-stop", Decimal(40)),
        _coinbase_stop("", Decimal(30)) | {"order_id": "order-hand-untagged"},
        _coinbase_stop("someone_stop", Decimal(20)),
        _coinbase_stop(entry_coid + "_stop", Decimal(1), product_id="ETH-USD") | {"order_id": "order-eth-stop"},
    ]
    return _CoinbaseBook(base=qty + EXTERNAL, rows=rows)


def _coinbase_venue(book: _CoinbaseBook) -> CoinbaseVenue:
    return CoinbaseVenue(
        COINBASE_KEY, COINBASE_SECRET, book, product_id=C_PAIR, now_fn=lambda: NOW, nonce_fn=lambda: "aa" * 16
    )


# ---- one live arm on either venue ---------------------------------------------------------


class _Live:
    """A live arm that owns ``qty`` on an account that also holds EXTERNAL and the person's stops."""

    venue: str
    pair: str
    qty: Decimal
    arm_stop_coid: str

    def __init__(self, home: Path, *, arm_stop: str) -> None:
        self.home = home
        self.arm_stop = arm_stop
        _arm(home, venue=self.venue, pair=self.pair)
        entry_coid = _coid(self.venue, self.pair, "entry", ENTRY_BAR)
        _journal_tick(
            home, venue=self.venue, pair=self.pair, bar_ts=ENTRY_BAR, reason="entry", coid=entry_coid, qty=str(self.qty)
        )
        if arm_stop == "repaired":
            # The tick on bar 3 repaired the stop under its own coid.
            _journal_tick(
                home,
                venue=self.venue,
                pair=self.pair,
                bar_ts=3 * H,
                reason="flat",
                coid=_coid(self.venue, self.pair, "stop", 3 * H),
                qty="0",
            )

    def tick(self, closes: tuple[str, ...]) -> int:
        return run.tick(
            venue=self.venue,
            venue_obj=self.make_venue(),
            reader=lambda _venue, _pair: _bars(closes),
            home=self.home,
            clock=lambda: NOW + 60,
        )

    def close(self, closes: tuple[str, ...] = HOLD) -> run.ClosePositionResult:
        return run.close_position(
            venue=self.venue,
            pair=self.pair,
            confirmation=self.pair,
            open_venue=lambda _armed: (self.make_venue(), lambda _venue, _pair: _bars(closes)),
            home=self.home,
            clock=lambda: NOW,
        )

    def owned(self) -> Decimal:
        identity = OwnershipIdentity(pack_id=PACK, venue=self.venue, pair=self.pair, mode="live")
        return project_ownership(self.home, identity).attributable_qty

    def journal_the_entry_stops_sale(self, qty: Decimal) -> None:
        """The entry's stop sold ``qty``; an earlier tick listed the fill and debited it by id."""
        kb_journal.append(
            {
                "ts": 3,
                "kind": "tick",
                "venue": self.venue,
                "pack": PACK,
                "bar_ts": 3 * H,
                "detail": {
                    "pair": self.pair,
                    "mode": "live",
                    "reason": "flat",
                    "entry_qty": "0",
                    "exit_qty": "0",
                    "stop_qty": str(qty),
                    "stop_fill_ids": ["T-ENTRY-STOP-SALE"],
                },
            }
        )
        self.take_base(qty)

    def take_base(self, qty: Decimal) -> None:
        raise NotImplementedError

    def stops_placed(self) -> list[Decimal]:
        """What every stop the run sent (a repair) was for."""
        return self.book.stop_placements()


class _KrakenLive(_Live):
    venue, pair, qty = "kraken", K_PAIR, Decimal(5)

    def __init__(self, home: Path, *, arm_stop: str = "entry") -> None:
        super().__init__(home, arm_stop=arm_stop)
        self.book = _kraken_book(self.qty, arm_stop=arm_stop)
        self.arm_txid = K_ARM_STOP if arm_stop == "entry" else K_REPAIRED
        self.book.arm_txid = self.arm_txid
        self.clock = _KrakenClock()

    def make_venue(self) -> KrakenVenue:
        return _kraken_venue(self.book, self.home, self.clock)

    def sells(self) -> list[Decimal]:
        return self.book.market_sells()

    def arm_stop_resting(self) -> bool:
        return self.arm_txid in self.book.open_rows

    def hand_stops_resting(self) -> set[str]:
        return {t for t in (K_HAND, K_HAND_TAGGED, K_HAND_CLOSE, K_OTHER_PAIR) if t in self.book.open_rows}

    def all_hand_stops(self) -> set[str]:
        return {K_HAND, K_HAND_TAGGED, K_HAND_CLOSE, K_OTHER_PAIR}

    def cancelled(self) -> list[str]:
        return self.book.cancels()

    def arm_cancel_ids(self) -> list[str]:
        return [self.arm_txid]

    def fail_cancel(self, how: str) -> None:
        self.book.cancel = how

    def fill_on_cancel(self, qty: Decimal) -> None:
        self.book.fills_on_cancel = qty

    def only_the_arms_stop_rests(self) -> None:
        for txid in (K_HAND, K_HAND_TAGGED, K_HAND_CLOSE, K_OTHER_PAIR):
            del self.book.open_rows[txid]

    def no_stop_rests(self) -> None:
        self.book.open_rows.clear()

    def read_stops_incompletely(self, when: str, shape: str) -> None:
        self.book.incomplete = when
        self.book.incomplete_reply = KRAKEN_INCOMPLETE[shape]

    def show_the_arms_stop_ambiguously(self, when: str, shape: str) -> None:
        self.book.ambiguous = when
        self.book.ambiguous_shape = shape

    def arrive_on_cancel(self, qty: Decimal) -> None:
        self.book.arrives_on_cancel = qty

    def report_the_stop_fill_unlinked(self) -> None:
        self.book.unlinked_fill = True

    def fill_the_stop_before_the_cancel(self) -> None:
        self.book.fills_before_cancel = True

    def leave_the_next_stop_fill_out_of_the_first_fills_read(self) -> None:
        self.book.hide_new_fills = True

    def hide_the_stops_record_after_the_cancel(self) -> None:
        self.book.hide_records = True

    def mask_the_base_a_stop_fill_takes(self, qty: Decimal) -> None:
        """As much base arrives as the stop takes, so the balance does not drop."""
        self.book.arrives_on_cancel = qty

    def base_after_the_stop_and_the_mask(self, filled: Decimal) -> Decimal:
        return EXTERNAL + filled

    def rest_someone_elses_unclassifiable_order(self) -> None:
        row = KRAKEN_AMBIGUOUS["no_ordertype"](_kraken_stop(Decimal(7)))
        self.book.open_rows["OHAND4-AAAAA-BBBBBB"] = row

    def sell_part_of_the_stop_before_the_tick(self, qty: Decimal) -> None:
        """The stop sold ``qty`` and still rests for the rest; Trades History does not list it yet."""
        self.book.open_rows[self.arm_txid]["vol_exec"] = str(qty)
        self.book.balances[K_BASE] = str(Decimal(self.book.balances[K_BASE]) - qty)

    def list_the_stops_earlier_fill(self, qty: Decimal) -> None:
        self.book.list_trade(self.arm_txid, qty, ordertype="stop-loss")

    def size_the_arms_stop(self, qty: Decimal) -> None:
        self.book.open_rows[self.arm_txid]["vol"] = str(qty)

    def leave_the_arms_stop_off_the_snapshot(self) -> None:
        """The snapshot does not show the arm's stop; the cancel's own complete read does."""
        self.book.off_snapshot.add(self.arm_txid)

    def accept_the_cancel_but_leave_the_stop_open(self) -> None:
        self.book.cancel = "pending"

    def apply_the_accepted_cancel(self) -> None:
        self.book.apply_pending_cancels()
        self.book.cancel = "accept"

    def take_base(self, qty: Decimal) -> None:
        self.book.balances[K_BASE] = str(Decimal(self.book.balances[K_BASE]) - qty)

    def base(self) -> Decimal:
        return Decimal(self.book.balances[K_BASE])


class _CoinbaseLive(_Live):
    venue, pair, qty = "coinbase", C_PAIR, Decimal("0.5")

    def __init__(self, home: Path, *, arm_stop: str = "entry") -> None:
        super().__init__(home, arm_stop=arm_stop)
        self.book = _coinbase_book(self.qty, arm_stop=arm_stop)
        entry_coid = _coid("coinbase", C_PAIR, "entry", ENTRY_BAR)
        self.arm_client = entry_coid + "_stop" if arm_stop == "entry" else _coid("coinbase", C_PAIR, "stop", 3 * H)
        self.book.arm_client = self.arm_client

    def make_venue(self) -> CoinbaseVenue:
        return _coinbase_venue(self.book)

    def sells(self) -> list[Decimal]:
        return self.book.market_sells()

    def _row(self, client: str, product: str = C_PAIR) -> dict:
        return next(r for r in self.book.order_rows if r["client_order_id"] == client and r["product_id"] == product)

    def arm_stop_resting(self) -> bool:
        return self._row(self.arm_client)["status"] != "CANCELLED"

    def hand_stops_resting(self) -> set[str]:
        return {r["order_id"] for r in self._hand_rows() if r["status"] == "OPEN"}

    def all_hand_stops(self) -> set[str]:
        return {r["order_id"] for r in self._hand_rows()}

    def _hand_rows(self) -> list[dict]:
        arm_id = self._row(self.arm_client)["order_id"]
        return [
            r
            for r in self.book.order_rows
            if "stop_limit_stop_limit_gtc" in r["order_configuration"] and r["order_id"] != arm_id
        ]

    def cancelled(self) -> list[str]:
        return [order_id for batch in self.book.cancels() for order_id in batch]

    def arm_cancel_ids(self) -> list[str]:
        return [self._row(self.arm_client)["order_id"]]

    def fail_cancel(self, how: str) -> None:
        self.book.cancel = how

    def fill_on_cancel(self, qty: Decimal) -> None:
        self.book.fills_on_cancel = qty

    def only_the_arms_stop_rests(self) -> None:
        arm_id = self._row(self.arm_client)["order_id"]
        self.book.order_rows = [
            r for r in self.book.order_rows if r["order_id"] not in self.all_hand_stops() - {arm_id}
        ]

    def no_stop_rests(self) -> None:
        self.book.order_rows = [
            r for r in self.book.order_rows if "stop_limit_stop_limit_gtc" not in r["order_configuration"]
        ]

    def read_stops_incompletely(self, when: str, shape: str) -> None:
        self.book.incomplete = when
        self.book.incomplete_page = shape

    def show_the_arms_stop_ambiguously(self, when: str, shape: str) -> None:
        self.book.ambiguous = when
        self.book.ambiguous_shape = shape

    def arrive_on_cancel(self, qty: Decimal) -> None:
        self.book.arrives_on_cancel = qty

    def report_the_stop_fill_unlinked(self) -> None:
        self.book.unlinked_fill = True

    def fill_the_stop_before_the_cancel(self) -> None:
        self.book.fills_before_cancel = True

    def leave_the_next_stop_fill_out_of_the_first_fills_read(self) -> None:
        self.book.hide_new_fills = True

    def hide_the_stops_record_after_the_cancel(self) -> None:
        self.book.hide_records = True

    def mask_the_base_a_stop_fill_takes(self, qty: Decimal) -> None:
        """Coinbase holds the stop's base out of ``available_balance``; the cancel releases the rest."""
        self.book.holds = True

    def base_after_the_stop_and_the_mask(self, filled: Decimal) -> Decimal:
        return EXTERNAL

    def rest_someone_elses_unclassifiable_order(self) -> None:
        row = COINBASE_AMBIGUOUS["no_configuration"](_coinbase_stop("their-own-order", Decimal(7)))
        self.book.order_rows.append(row)

    def hold_resting_base(self) -> None:
        self.book.holds = True

    def sell_part_of_the_stop_before_the_tick(self, qty: Decimal) -> None:
        """The stop sold ``qty`` and still rests, holding the rest; List Fills does not list it yet."""
        self._row(self.arm_client)["filled_size"] = str(qty)
        self.book.balances[C_BASE] -= qty
        self.book.holds = True

    def list_the_stops_earlier_fill(self, qty: Decimal) -> None:
        self.book.list_fill(self._row(self.arm_client), qty)

    def size_the_arms_stop(self, qty: Decimal) -> None:
        self._row(self.arm_client)["order_configuration"]["stop_limit_stop_limit_gtc"]["base_size"] = str(qty)

    def leave_the_arms_stop_off_the_snapshot(self) -> None:
        """The arm's stop comes onto the book after the snapshot's read of ``OPEN`` orders."""
        self.book.off_snapshot.add(self.arm_client)

    def accept_the_cancel_but_leave_the_stop_open(self) -> None:
        self.book.cancel = "accepted_open"

    def apply_the_accepted_cancel(self) -> None:
        self.book.apply_pending_cancels()
        self.book.cancel = "accept"

    def take_base(self, qty: Decimal) -> None:
        self.book.balances[C_BASE] -= qty

    def base(self) -> Decimal:
        return self.book.balances[C_BASE]


LIVE = {"kraken": _KrakenLive, "coinbase": _CoinbaseLive}

# Stop reads that are not complete. Kraken: a Get Open Orders reply without an
# ``open`` object, with a list in its place, or with a row it cannot read.
# Coinbase: a List Orders page that still says ``has_next`` at the five-page
# bound, says it without a cursor, or carries no order list.
KRAKEN_INCOMPLETE = {
    "no_open": {"error": [], "result": {}},
    "open_list": {"error": [], "result": {"open": []}},
    "unreadable_row": {"error": [], "result": {"open": {"OBROKE-AAAAA-BBBBBB": {"descr": {"pair": K_PAIR}}}}},
}
INCOMPLETE_READS = [
    *(pytest.param("kraken", shape, id=f"kraken-{shape}") for shape in KRAKEN_INCOMPLETE),
    *(pytest.param("coinbase", shape, id=f"coinbase-{shape}") for shape in ("more_pages", "no_cursor", "malformed")),
]


def _kraken_without_ordertype(row: dict) -> dict:
    row = json.loads(json.dumps(row))
    del row["descr"]["ordertype"]
    row["stopprice"] = row["descr"]["price"] = "0.00000000"
    return row


def _kraken_blank_ordertype(row: dict) -> dict:
    row = json.loads(json.dumps(row))
    row["descr"]["ordertype"] = ""
    del row["stopprice"], row["descr"]["price"]
    return row


def _coinbase_without_order_id(row: dict) -> dict:
    return {**row, "order_id": ""}


def _coinbase_unreadable_trigger(row: dict) -> dict:
    row = json.loads(json.dumps(row))
    row["order_configuration"]["stop_limit_stop_limit_gtc"]["stop_price"] = ""
    return row


def _coinbase_without_configuration(row: dict) -> dict:
    row = {key: value for key, value in row.items() if key != "order_configuration"}
    return {**row, "filled_size": row.get("filled_size") or "0"}


# A row that may be the arm's stop but cannot be told from one, or cancelled.
# Kraken: an order of the arm's on the pair, with a readable volume, but no
# order type (left out, or blank) and no trigger price. Coinbase: the arm's
# stop without an ``order_id``, with a stop configuration whose ``stop_price``
# cannot be read, or with no ``order_configuration`` at all.
KRAKEN_AMBIGUOUS = {"no_ordertype": _kraken_without_ordertype, "blank_ordertype": _kraken_blank_ordertype}
COINBASE_AMBIGUOUS = {
    "no_order_id": _coinbase_without_order_id,
    "unreadable_trigger": _coinbase_unreadable_trigger,
    "no_configuration": _coinbase_without_configuration,
}
AMBIGUOUS_ROWS = [
    *(pytest.param("kraken", shape, id=f"kraken-{shape}") for shape in KRAKEN_AMBIGUOUS),
    *(pytest.param("coinbase", shape, id=f"coinbase-{shape}") for shape in COINBASE_AMBIGUOUS),
]


@pytest.fixture
def live_env(home, monkeypatch, live_capable_release):
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    return home


def _live(home: Path, venue: str, *, arm_stop: str = "entry") -> _Live:
    cls = LIVE[venue]
    write_grant(home, venue=cls.venue, pair=cls.pair)
    return cls(home, arm_stop=arm_stop)


VENUES = pytest.mark.parametrize("venue", sorted(LIVE))
ARM_STOPS = pytest.mark.parametrize("arm_stop", ["entry", "repaired"])


# ---- the adapters: only the arm's stops are cancelled -------------------------------------


@ARM_STOPS
@pytest.mark.usefixtures("live_capable_release")
def test_kraken_cancels_only_the_arms_stop_by_txid(home, arm_stop):
    book = _kraken_book(Decimal(5), arm_stop=arm_stop)
    own = {_coid("kraken", K_PAIR, "entry", ENTRY_BAR), _coid("kraken", K_PAIR, "stop", 3 * H)}
    arm_txid = K_ARM_STOP if arm_stop == "entry" else K_REPAIRED

    _kraken_venue(book, home).cancel_stops(K_PAIR, own=own)

    assert book.cancels() == [arm_txid], "one Cancel Order, by the arm's stop txid"
    assert arm_txid in book.closed_rows
    assert {K_HAND, K_HAND_TAGGED, K_HAND_CLOSE, K_OTHER_PAIR} <= set(book.open_rows), "the person's stops stay"


@pytest.mark.usefixtures("live_capable_release")
def test_kraken_reads_who_created_a_stop_before_it_cancels(home):
    book = _kraken_book(Decimal(5))
    own = {_coid("kraken", K_PAIR, "entry", ENTRY_BAR)}

    venue = _kraken_venue(book, home)
    assert {o.id for o in venue.own_stops(K_PAIR, own)} == {K_ARM_STOP}
    queried = {txid for c in book.calls if c.url.endswith("/QueryOrders") for txid in c.form["txid"].split(",") if txid}
    assert queried == {K_ENTRY_TXID, K_HAND_BUY}, "only the creators named by refid are read"


@pytest.mark.usefixtures("live_capable_release")
def test_kraken_cancels_nothing_without_the_arms_coids(home):
    book = _kraken_book(Decimal(5))

    _kraken_venue(book, home).cancel_stops(K_PAIR)
    _kraken_venue(book, home).cancel_stops(K_PAIR, own={_other_pack_coid("kraken", K_PAIR)})

    assert book.cancels() == []
    assert K_ARM_STOP in book.open_rows


@pytest.mark.parametrize("how", ["refuse", "pending"])
@pytest.mark.usefixtures("live_capable_release")
def test_kraken_raises_unless_the_arms_stop_is_gone(home, how):
    book = _kraken_book(Decimal(5))
    book.cancel = how

    with pytest.raises(RuntimeError):
        _kraken_venue(book, home).cancel_stops(K_PAIR, own={_coid("kraken", K_PAIR, "entry", ENTRY_BAR)})

    assert K_ARM_STOP in book.open_rows


@pytest.mark.usefixtures("live_capable_release")
def test_kraken_never_guesses_whose_stop_an_unreadable_creator_made(home):
    book = _kraken_book(Decimal(5))
    del book.closed_rows[K_HAND_BUY]  # Query Orders no longer shows the creator of K_HAND_CLOSE

    with pytest.raises(RuntimeError):
        _kraken_venue(book, home).cancel_stops(K_PAIR, own={_coid("kraken", K_PAIR, "entry", ENTRY_BAR)})

    assert book.cancels() == [], "nothing is cancelled while one stop cannot be told apart"


@ARM_STOPS
@pytest.mark.usefixtures("live_capable_release")
def test_coinbase_cancels_only_the_arms_stop_through_cancel_orders(arm_stop):
    book = _coinbase_book(Decimal("0.5"), arm_stop=arm_stop)
    entry_coid = _coid("coinbase", C_PAIR, "entry", ENTRY_BAR)
    repair_coid = _coid("coinbase", C_PAIR, "stop", 3 * H)
    arm_client = entry_coid + "_stop" if arm_stop == "entry" else repair_coid

    _coinbase_venue(book).cancel_stops(C_PAIR, own={entry_coid, repair_coid})

    assert book.cancel_urls() == [f"https://api.coinbase.com{COINBASE_CANCEL_PATH}"]
    assert book.cancels() == [[f"order-{arm_client}"]], "one request, naming only the arm's stop"
    assert book.status_of(arm_client) == "CANCELLED"
    stops = [r for r in book.order_rows if "stop_limit_stop_limit_gtc" in r["order_configuration"]]
    others = [r["status"] for r in stops if r["order_id"] != f"order-{arm_client}"]
    assert others == ["OPEN"] * 4, "the person's stops and the other product's stop stay"


@pytest.mark.usefixtures("live_capable_release")
def test_coinbase_asks_list_orders_for_every_resting_status_of_the_product():
    book = _coinbase_book(Decimal("0.5"))

    _coinbase_venue(book).own_stops(C_PAIR, {_coid("coinbase", C_PAIR, "entry", ENTRY_BAR)})

    [call] = [c for c in book.calls if "orders/historical/batch" in c.url]
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(call.url).query)
    assert query["product_ids"] == [C_PAIR]
    assert sorted(query["order_status"]) == sorted(["PENDING", "OPEN", "QUEUED", "CANCEL_QUEUED", "EDIT_QUEUED"])


@pytest.mark.usefixtures("live_capable_release")
def test_coinbase_counts_a_stop_whose_cancel_is_only_queued_as_resting():
    book = _coinbase_book(Decimal("0.5"))
    entry_coid = _coid("coinbase", C_PAIR, "entry", ENTRY_BAR)
    next(r for r in book.order_rows if r["client_order_id"] == entry_coid + "_stop")["status"] = "CANCEL_QUEUED"

    assert [o.coid for o in _coinbase_venue(book).own_stops(C_PAIR, {entry_coid})] == [entry_coid + "_stop"]


@pytest.mark.usefixtures("live_capable_release")
def test_coinbase_cancels_nothing_without_the_arms_coids():
    book = _coinbase_book(Decimal("0.5"))

    _coinbase_venue(book).cancel_stops(C_PAIR)
    _coinbase_venue(book).cancel_stops(C_PAIR, own={_other_pack_coid("coinbase", C_PAIR)})

    assert book.cancels() == []


@pytest.mark.parametrize(
    "how",
    [
        "ORDER_IS_FULLY_FILLED",
        "DUPLICATE_CANCEL_REQUEST",
        "UNKNOWN_CANCEL_ORDER",
        "NOT_ALLOWED_TO_CANCEL",
        "omit",
        "bare",
        "queued",
    ],
)
@pytest.mark.usefixtures("live_capable_release")
def test_coinbase_raises_unless_every_cancel_was_submitted_and_the_stop_is_gone(how):
    book = _coinbase_book(Decimal("0.5"))
    book.cancel = how
    entry_coid = _coid("coinbase", C_PAIR, "entry", ENTRY_BAR)

    with pytest.raises(RuntimeError):
        _coinbase_venue(book).cancel_stops(C_PAIR, own={entry_coid})

    assert len(book.cancels()) == 1, "the cancel is sent once and never repeated"


@VENUES
def test_the_paper_only_release_refuses_a_cancel_before_any_call(home, venue):
    if venue == "kraken":
        book = _kraken_book(Decimal(5))
        adapter = _kraken_venue(book, home)
    else:
        book = _coinbase_book(Decimal("0.5"))
        adapter = _coinbase_venue(book)

    with pytest.raises(PaperOnlyReleaseError):
        adapter.cancel_stops(K_PAIR if venue == "kraken" else C_PAIR, own={"any"})

    assert book.calls == []


# ---- the tick's exit: cancel the arm's stop, confirm it, then sell ------------------------


@VENUES
@ARM_STOPS
def test_exit_cancels_only_the_arms_stop_then_sells_exactly_what_it_owns(live_env, venue, arm_stop):
    live = _live(live_env, venue, arm_stop=arm_stop)

    assert live.tick(EXIT) == 0

    assert live.cancelled() == live.arm_cancel_ids()
    assert not live.arm_stop_resting()
    assert live.hand_stops_resting() == live.all_hand_stops(), "the person's stops stay"
    assert live.sells() == [live.qty]
    assert live.base() == EXTERNAL, "the external units are untouched"
    detail = _record_at(live_env, _bar_ts(EXIT))["detail"]
    assert detail["reason"] == "exit"
    assert detail["intent_refused"] is None


FAILURES = {
    "kraken": ["refuse", "pending"],
    "coinbase": ["ORDER_IS_FULLY_FILLED", "DUPLICATE_CANCEL_REQUEST", "omit", "bare", "queued"],
}


@pytest.mark.parametrize(("venue", "how"), [(v, h) for v, hows in sorted(FAILURES.items()) for h in hows])
def test_an_unconfirmed_cancel_holds_the_exit_journals_why_and_alerts(live_env, venue, how):
    live = _live(live_env, venue)
    live.fail_cancel(how)

    assert live.tick(EXIT) == 0

    assert live.sells() == [], "nothing is sold under a stop that may still be resting"
    assert live.hand_stops_resting() == live.all_hand_stops()
    detail = _record_at(live_env, _bar_ts(EXIT))["detail"]
    assert detail["reason"] == "exit"
    assert detail["intent_refused"] == run.STOP_CANCEL_FAILED
    assert detail["exit_qty"] == "0"
    assert Decimal(detail["owned_qty_after"]) == live.qty
    [alert] = [a for a in alerts.collect(live_env, now=NOW + 120) if a.code == run.STOP_CANCEL_FAILED]
    assert (alert.kind, alert.severity, alert.venue, alert.pair) == (
        alerts.INTENT_REFUSED_KEY,
        alerts.SEVERITY_WARNING,
        venue,
        live.pair,
    )


@VENUES
def test_a_held_exit_leaves_the_arms_stop_protecting_the_position(live_env, venue):
    live = _live(live_env, venue)
    live.fail_cancel("refuse" if venue == "kraken" else "DUPLICATE_CANCEL_REQUEST")

    assert live.tick(EXIT) == 0
    assert live.tick(AFTER) == 0  # the next bar neither enters nor exits

    assert live.sells() == []
    assert live.arm_stop_resting(), "the stop still protects what the arm owns"
    assert live.owned() == live.qty
    assert live.base() == live.qty + EXTERNAL
    assert _record_at(live_env, _bar_ts(AFTER))["detail"]["ensure_stop_failed"] is False, "no stop is re-placed"


@VENUES
def test_base_lost_while_the_stop_was_cancelled_comes_off_the_exit(live_env, venue):
    live = _live(live_env, venue)
    filled = live.qty * Decimal("0.4")  # the stop executed this much before its cancel landed
    live.fill_on_cancel(filled)

    assert live.tick(EXIT) == 0

    assert live.sells() == [live.qty - filled]
    assert live.base() == EXTERNAL, "the external units are untouched"

    assert live.tick(AFTER) == 0  # the stop's fill and the exit settle from the venue's records

    assert live.owned() == 0
    assert live.sells() == [live.qty - filled], "nothing more is sold"
    assert live.base() == EXTERNAL


@VENUES
def test_a_stop_that_filled_in_full_while_it_was_cancelled_leaves_the_exit_nothing_to_sell(live_env, venue):
    live = _live(live_env, venue)
    live.fill_on_cancel(live.qty)  # the cancel is accepted, but the stop had already executed all of it

    assert live.tick(EXIT) == 0

    # No additional sell: the stop's units are never sold twice, so the external units stay.
    assert (live.sells(), live.base()) == ([], EXTERNAL)

    assert live.tick(AFTER) == 0  # the stop's fill settles from the venue's records

    assert live.owned() == 0
    assert (live.sells(), live.base()) == ([], EXTERNAL)


@VENUES
def test_a_stop_that_fills_in_full_while_the_exit_cancels_it_sends_no_second_sell(live_env, venue):
    """Only the arm's stop rests, and it executes in full as the exit cancels it.

    Nothing of the arm is left to sell: a market sell of the arm's quantity now would sell
    the account's external units.
    """
    live = _live(live_env, venue)
    live.only_the_arms_stop_rests()
    live.fill_on_cancel(live.qty)

    assert live.tick(EXIT) == 0

    assert (live.sells(), live.base()) == ([], EXTERNAL)

    assert live.tick(AFTER) == 0  # the stop's fill settles from the venue's records

    assert (live.owned(), live.sells(), live.base()) == (0, [], EXTERNAL)


# ---- the close: the person's stops stay and do not refuse it ------------------------------


@VENUES
def test_close_cancels_only_the_arms_stop_and_ignores_the_persons(live_env, venue):
    live = _live(live_env, venue)

    result = live.close()

    assert (result.code, result.ok) == ("close_pending", True)
    assert live.cancelled() == live.arm_cancel_ids()
    assert live.hand_stops_resting() == live.all_hand_stops()
    assert live.sells() == [live.qty]
    assert live.base() == EXTERNAL


@VENUES
def test_close_refuses_while_the_arms_stop_is_not_confirmed_gone(live_env, venue):
    live = _live(live_env, venue)
    live.fail_cancel("pending" if venue == "kraken" else "queued")

    result = live.close()

    assert result.code == run.STOP_CANCEL_FAILED
    assert live.sells() == []


# ---- an incomplete stop read is never "no stop" -------------------------------------------


def _held_for_an_unconfirmed_stop(live: _Live, home: Path) -> None:
    assert live.sells() == [], "nothing is sold on a stop read that is not complete"
    detail = _record_at(home, _bar_ts(EXIT))["detail"]
    assert (detail["reason"], detail["intent_refused"], detail["exit_qty"]) == ("exit", run.STOP_CANCEL_FAILED, "0")
    assert Decimal(detail["owned_qty_after"]) == live.qty
    assert live.base() == live.qty + EXTERNAL


@pytest.mark.parametrize(("venue", "shape"), INCOMPLETE_READS)
def test_an_incomplete_stop_read_before_the_cancel_holds_the_exit_and_cancels_nothing(live_env, venue, shape):
    live = _live(live_env, venue)
    live.read_stops_incompletely("always", shape)

    assert live.tick(EXIT) == 0

    assert live.cancelled() == []
    assert live.arm_stop_resting(), "the stop still protects what the arm owns"
    _held_for_an_unconfirmed_stop(live, live_env)


@pytest.mark.parametrize(("venue", "shape"), INCOMPLETE_READS)
def test_an_incomplete_stop_read_after_the_cancel_holds_the_exit(live_env, venue, shape):
    live = _live(live_env, venue)
    live.read_stops_incompletely("after_cancel", shape)

    assert live.tick(EXIT) == 0

    assert live.cancelled() == live.arm_cancel_ids(), "the cancel was applied, but the read after it is not complete"
    _held_for_an_unconfirmed_stop(live, live_env)


@pytest.mark.parametrize("when", ["always", "after_cancel"])
@pytest.mark.parametrize(("venue", "shape"), INCOMPLETE_READS)
def test_an_incomplete_stop_read_refuses_the_close_and_sells_nothing(live_env, venue, shape, when):
    live = _live(live_env, venue)
    live.read_stops_incompletely(when, shape)

    result = live.close()

    assert (result.code, result.ok) == (run.STOP_CANCEL_FAILED, False)
    assert live.cancelled() == ([] if when == "always" else live.arm_cancel_ids())
    assert (live.sells(), live.base()) == ([], live.qty + EXTERNAL)
    assert live.owned() == live.qty


@VENUES
def test_a_complete_stop_read_with_no_stop_lets_the_exit_sell_what_the_arm_owns(live_env, venue):
    live = _live(live_env, venue)
    live.no_stop_rests()

    assert live.tick(EXIT) == 0

    assert live.cancelled() == []
    assert (live.sells(), live.base()) == ([live.qty], EXTERNAL)
    detail = _record_at(live_env, _bar_ts(EXIT))["detail"]
    assert (detail["reason"], detail["intent_refused"]) == ("exit", None)


@VENUES
def test_a_complete_stop_read_with_no_stop_lets_the_close_sell_what_the_arm_owns(live_env, venue):
    live = _live(live_env, venue)
    live.no_stop_rests()

    result = live.close()

    assert (result.code, result.ok) == ("close_pending", True)
    assert live.cancelled() == []
    assert (live.sells(), live.base()) == ([live.qty], EXTERNAL)


# ---- a row that could be the arm's stop is never "no stop" --------------------------------


@pytest.mark.parametrize(("venue", "shape"), AMBIGUOUS_ROWS)
def test_an_unclassifiable_row_of_the_arm_before_the_cancel_holds_the_exit_and_cancels_nothing(live_env, venue, shape):
    live = _live(live_env, venue)
    live.show_the_arms_stop_ambiguously("always", shape)

    assert live.tick(EXIT) == 0

    assert live.cancelled() == []
    assert live.arm_stop_resting(), "the stop still protects what the arm owns"
    _held_for_an_unconfirmed_stop(live, live_env)


@pytest.mark.parametrize(("venue", "shape"), AMBIGUOUS_ROWS)
def test_an_unclassifiable_row_of_the_arm_after_the_cancel_holds_the_exit(live_env, venue, shape):
    live = _live(live_env, venue)
    live.show_the_arms_stop_ambiguously("after_cancel", shape)

    assert live.tick(EXIT) == 0

    assert live.cancelled() == live.arm_cancel_ids(), "the cancel was applied, but the read after it is ambiguous"
    _held_for_an_unconfirmed_stop(live, live_env)


@pytest.mark.parametrize("when", ["always", "after_cancel"])
@pytest.mark.parametrize(("venue", "shape"), AMBIGUOUS_ROWS)
def test_an_unclassifiable_row_of_the_arm_refuses_the_close_and_sells_nothing(live_env, venue, shape, when):
    live = _live(live_env, venue)
    live.show_the_arms_stop_ambiguously(when, shape)

    result = live.close()

    assert (result.code, result.ok) == (run.STOP_CANCEL_FAILED, False)
    assert live.cancelled() == ([] if when == "always" else live.arm_cancel_ids())
    assert (live.sells(), live.base()) == ([], live.qty + EXTERNAL)
    assert live.owned() == live.qty


@VENUES
def test_an_unclassifiable_order_of_someone_else_leaves_the_exit_selling_what_the_arm_owns(live_env, venue):
    live = _live(live_env, venue)
    live.rest_someone_elses_unclassifiable_order()

    assert live.tick(EXIT) == 0

    assert live.cancelled() == live.arm_cancel_ids()
    assert (live.sells(), live.base()) == ([live.qty], EXTERNAL)
    detail = _record_at(live_env, _bar_ts(EXIT))["detail"]
    assert (detail["reason"], detail["intent_refused"]) == ("exit", None)


@VENUES
def test_an_unclassifiable_order_of_someone_else_leaves_the_close_selling_what_the_arm_owns(live_env, venue):
    live = _live(live_env, venue)
    live.rest_someone_elses_unclassifiable_order()

    result = live.close()

    assert (result.code, result.ok) == ("close_pending", True)
    assert live.cancelled() == live.arm_cancel_ids()
    assert (live.sells(), live.base()) == ([live.qty], EXTERNAL)


# ---- a stop fill since the cancel comes off the sale, whatever the balance shows ----------


@pytest.fixture
def held_coinbase(live_env) -> _CoinbaseLive:
    """Coinbase holds the base of a resting sell out of ``available_balance``.

    The external units are free and all the arm owns is held by its stop. When the stop
    executes part of it as it is cancelled, the cancel releases the rest: the available
    balance rises, so only the stop's fill says how much is left to sell.
    """
    live = _live(live_env, "coinbase")
    live.only_the_arms_stop_rests()
    live.hold_resting_base()
    return live


def test_the_exit_sells_only_what_a_partial_stop_fill_left_when_the_cancel_releases_a_hold(held_coinbase):
    live = held_coinbase
    filled = live.qty * Decimal("0.4")
    live.fill_on_cancel(filled)

    assert live.tick(EXIT) == 0

    assert live.sells() == [live.qty - filled]
    assert live.base() == EXTERNAL, "the external units are untouched"

    assert live.tick(AFTER) == 0  # the stop's fill and the exit settle from the venue's records

    assert (live.owned(), live.sells(), live.base()) == (0, [live.qty - filled], EXTERNAL)


def test_the_close_sells_only_what_a_partial_stop_fill_left_when_the_cancel_releases_a_hold(held_coinbase):
    live = held_coinbase
    filled = live.qty * Decimal("0.4")
    live.fill_on_cancel(filled)

    result = live.close()

    assert (result.code, result.ok) == ("close_pending", True)
    assert (live.sells(), live.base()) == ([live.qty - filled], EXTERNAL)


@VENUES
def test_a_full_stop_fill_masked_by_arriving_base_leaves_the_exit_nothing_to_sell(live_env, venue):
    live = _live(live_env, venue)
    live.only_the_arms_stop_rests()
    live.fill_on_cancel(live.qty)  # the stop executed all of it before its cancel landed
    live.arrive_on_cancel(live.qty)  # and as much base arrived meanwhile: the balance did not drop

    assert live.tick(EXIT) == 0

    assert (live.sells(), live.base()) == ([], EXTERNAL + live.qty), "no second sell of the stop's units"

    assert live.tick(AFTER) == 0  # the stop's fill settles from the venue's records

    assert (live.owned(), live.sells(), live.base()) == (0, [], EXTERNAL + live.qty)


@VENUES
def test_a_full_stop_fill_masked_by_arriving_base_leaves_the_close_nothing_to_sell(live_env, venue):
    live = _live(live_env, venue)
    live.only_the_arms_stop_rests()
    live.fill_on_cancel(live.qty)
    live.arrive_on_cancel(live.qty)

    result = live.close()

    assert (result.code, result.ok) == (run.CLOSED_BY_STOP, True)
    assert (live.sells(), live.base()) == ([], EXTERNAL + live.qty)


@VENUES
def test_a_sell_since_the_cancel_that_names_no_known_order_holds_the_exit(live_env, venue):
    """The stop executed all of it as it was cancelled, base arrived meanwhile, and the
    venue cannot say which order the sell executed: nothing tells how much the arm sold."""
    live = _live(live_env, venue)
    live.only_the_arms_stop_rests()
    live.fill_on_cancel(live.qty)
    live.arrive_on_cancel(live.qty)
    live.report_the_stop_fill_unlinked()

    assert live.tick(EXIT) == 0

    assert (live.sells(), live.base()) == ([], EXTERNAL + live.qty), "nothing is sold on a sell it cannot place"
    detail = _record_at(live_env, _bar_ts(EXIT))["detail"]
    assert (detail["reason"], detail["intent_refused"], detail["exit_qty"]) == ("exit", run.OWNERSHIP_AMBIGUOUS, "0")

    assert live.tick(AFTER) == 0  # the next tick holds the sell for an operator; still nothing is sold

    assert (live.sells(), live.base()) == ([], EXTERNAL + live.qty)


@VENUES
def test_a_sell_since_the_cancel_that_names_no_known_order_holds_the_close(live_env, venue):
    live = _live(live_env, venue)
    live.only_the_arms_stop_rests()
    live.fill_on_cancel(live.qty)
    live.arrive_on_cancel(live.qty)
    live.report_the_stop_fill_unlinked()

    result = live.close()

    assert (result.code, result.ok) == (run.CLOSE_HELD, False)
    assert (live.sells(), live.base()) == ([], EXTERNAL + live.qty)


# ---- a missing execution read is never "the stop sold nothing" ----------------------------


def _stop_holds(home: Path) -> list[kb_obligations.Obligation]:
    return [o for o in kb_obligations.read_obligations(home).unresolved if o.kind == run.UNLISTED_STOP_KIND]


def _held_for(home: Path, qty: Decimal) -> str:
    """One stop hold (``run.UNLISTED_STOP_KIND``) is open, for ``qty``; its coid."""
    [hold] = _stop_holds(home)
    assert hold.qty == qty
    return hold.coid


def _settled_by_its_listed_fill(live: _Live, home: Path, hold: str, qty: Decimal) -> None:
    """The fill was debited by id: the next tick settles the hold on it."""
    assert live.tick((*AFTER, "9")) == 0
    assert _stop_holds(home) == []
    resolution = kb_obligations.read_resolution(home, hold)
    assert (Decimal(resolution["filled_qty"]), resolution["evidence"]) == (qty, "stop_fill_listed")


@VENUES
def test_a_stop_fill_missing_from_the_first_fills_read_after_the_cancel_still_comes_off_the_exit(live_env, venue):
    """The stop executes part of the position as it is cancelled, the balance does not show it
    (Coinbase released the rest of its hold; on Kraken as much base arrived), and the first fills
    read after the cancel does not list its fill yet. The stop's own record says what it executed."""
    live = _live(live_env, venue)
    live.only_the_arms_stop_rests()
    filled = live.qty * Decimal("0.4")
    live.fill_on_cancel(filled)
    live.mask_the_base_a_stop_fill_takes(filled)
    live.leave_the_next_stop_fill_out_of_the_first_fills_read()

    assert live.tick(EXIT) == 0

    assert live.sells() == [live.qty - filled], "only what the stop left is sold"
    assert live.base() == live.base_after_the_stop_and_the_mask(filled), "the external units are untouched"
    hold = _held_for(live_env, filled)

    assert live.tick(AFTER) == 0  # the fill is listed now: the stop's fill and the exit settle once

    assert (live.owned(), live.sells()) == (0, [live.qty - filled])
    assert live.base() == live.base_after_the_stop_and_the_mask(filled)
    _settled_by_its_listed_fill(live, live_env, hold, filled)


@VENUES
def test_a_stop_fill_missing_from_the_first_fills_read_after_the_cancel_still_comes_off_the_close(live_env, venue):
    live = _live(live_env, venue)
    live.only_the_arms_stop_rests()
    filled = live.qty * Decimal("0.4")
    live.fill_on_cancel(filled)
    live.mask_the_base_a_stop_fill_takes(filled)
    live.leave_the_next_stop_fill_out_of_the_first_fills_read()

    result = live.close()

    assert (result.code, result.ok) == ("close_pending", True)
    assert live.sells() == [live.qty - filled]
    assert live.base() == live.base_after_the_stop_and_the_mask(filled)
    hold = _held_for(live_env, filled)

    assert live.tick(AFTER) == 0  # the fill is listed now: the stop's fill and the close settle once

    assert (live.owned(), live.sells()) == (0, [live.qty - filled])
    _settled_by_its_listed_fill(live, live_env, hold, filled)


@VENUES
def test_a_stop_that_filled_before_the_cancel_with_its_fill_not_listed_leaves_the_exit_nothing_to_sell(live_env, venue):
    """The stop executes in full between the tick's read and the cancel, as much base arrives, and
    the fills read after does not list its fill yet. The stop is gone, so nothing is cancelled; its record
    says it sold the position."""
    live = _live(live_env, venue)
    live.only_the_arms_stop_rests()
    live.arrive_on_cancel(live.qty)
    live.fill_the_stop_before_the_cancel()
    live.leave_the_next_stop_fill_out_of_the_first_fills_read()

    assert live.tick(EXIT) == 0

    assert (live.cancelled(), live.sells(), live.base()) == ([], [], EXTERNAL + live.qty)
    hold = _held_for(live_env, live.qty)

    assert live.tick(AFTER) == 0  # the stop's fill is listed now and settles once

    assert (live.owned(), live.sells(), live.base()) == (0, [], EXTERNAL + live.qty)
    _settled_by_its_listed_fill(live, live_env, hold, live.qty)


@VENUES
def test_a_stop_that_filled_before_the_cancel_with_its_fill_not_listed_leaves_the_close_nothing_to_sell(
    live_env, venue
):
    live = _live(live_env, venue)
    live.only_the_arms_stop_rests()
    live.arrive_on_cancel(live.qty)
    live.fill_the_stop_before_the_cancel()
    live.leave_the_next_stop_fill_out_of_the_first_fills_read()

    result = live.close()

    assert (result.code, result.ok) == (run.CLOSED_BY_STOP, True)
    assert (live.cancelled(), live.sells(), live.base()) == ([], [], EXTERNAL + live.qty)
    _held_for(live_env, live.qty)


@VENUES
def test_a_stop_that_sold_part_before_the_tick_with_no_fill_listed_leaves_the_exit_only_the_rest(live_env, venue):
    """The stop sold 40% before the tick's first read and still rests for the rest (Coinbase holds
    that rest out of the available balance). Neither fills read lists the sale, and the journal has
    not debited it. Both of the stop's records show it executed: only the rest is sold."""
    live = _live(live_env, venue)
    live.only_the_arms_stop_rests()
    sold = live.qty * Decimal("0.4")
    live.sell_part_of_the_stop_before_the_tick(sold)

    assert live.tick(EXIT) == 0

    assert live.sells() == [live.qty - sold], "only what the stop left is sold"
    assert live.base() == EXTERNAL, "the external units are untouched"
    hold = _held_for(live_env, sold)

    live.list_the_stops_earlier_fill(sold)
    assert live.tick(AFTER) == 0  # the stop's fill is listed now: the stop and the exit settle once

    assert (live.owned(), live.sells(), live.base()) == (0, [live.qty - sold], EXTERNAL)
    _settled_by_its_listed_fill(live, live_env, hold, sold)


@VENUES
def test_a_stop_that_sold_part_before_the_tick_with_no_fill_listed_leaves_the_close_only_the_rest(live_env, venue):
    live = _live(live_env, venue)
    live.only_the_arms_stop_rests()
    sold = live.qty * Decimal("0.4")
    live.sell_part_of_the_stop_before_the_tick(sold)

    result = live.close()

    assert (result.code, result.ok) == ("close_pending", True)
    assert live.sells() == [live.qty - sold]
    assert live.base() == EXTERNAL
    hold = _held_for(live_env, sold)

    live.list_the_stops_earlier_fill(sold)
    assert live.tick(AFTER) == 0

    assert (live.owned(), live.sells(), live.base()) == (0, [live.qty - sold], EXTERNAL)
    _settled_by_its_listed_fill(live, live_env, hold, sold)


@VENUES
def test_a_stop_sale_an_earlier_tick_journaled_is_not_taken_off_the_exit_again(live_env, venue):
    """The same sale, listed and debited by the tick before: the exit takes it off once."""
    live = _live(live_env, venue)
    live.only_the_arms_stop_rests()
    sold = live.qty * Decimal("0.4")
    live.sell_part_of_the_stop_before_the_tick(sold)
    live.list_the_stops_earlier_fill(sold)
    assert live.tick(HOLD) == 0
    assert live.owned() == live.qty - sold

    assert live.tick(EXIT) == 0

    assert live.sells() == [live.qty - sold]
    assert live.base() == EXTERNAL
    assert _stop_holds(live_env) == [], "the debited sale is not held"
    assert "stops_unlisted" not in _record_at(live_env, _bar_ts(EXIT))["detail"]


@VENUES
def test_a_stop_sale_an_earlier_tick_journaled_is_not_taken_off_the_close_again(live_env, venue):
    live = _live(live_env, venue)
    live.only_the_arms_stop_rests()
    sold = live.qty * Decimal("0.4")
    live.sell_part_of_the_stop_before_the_tick(sold)
    live.list_the_stops_earlier_fill(sold)
    assert live.tick(HOLD) == 0

    result = live.close()

    assert (result.code, result.ok) == ("close_pending", True)
    assert live.sells() == [live.qty - sold]
    assert live.base() == EXTERNAL
    assert _stop_holds(live_env) == []


def test_the_stop_quantity_debited_for_the_position_restarts_when_the_strategy_is_flat(home):
    """``position_stop_qty`` counts only what the journal debited for the position held now, and
    only from records whose identity is established."""

    def record(detail: dict) -> None:
        kb_journal.append(
            {"ts": 1, "kind": "tick", "venue": "kraken", "pack": PACK, "bar_ts": ENTRY_BAR, "detail": detail}
        )

    def established(**fields: str) -> dict:
        return {"pair": K_PAIR, "mode": "live", "entry_qty": "0", "exit_qty": "0", "stop_qty": "0", **fields}

    record(established(entry_qty="5"))
    record(established(stop_qty="2"))
    record(established(stop_qty="3"))  # the stop sold the rest: flat
    record(established(entry_qty="4"))
    record(established(stop_qty="1"))
    record({"pair": K_PAIR, "entry_qty": "0", "exit_qty": "0", "stop_qty": "1"})  # no mode: not established

    projection = project_ownership(home, OwnershipIdentity(pack_id=PACK, venue="kraken", pair=K_PAIR, mode="live"))

    assert (projection.attributable_qty, projection.position_stop_qty) == (2, 1)


@VENUES
def test_a_cancelled_stop_whose_record_cannot_be_read_holds_the_exit(live_env, venue):
    live = _live(live_env, venue)
    live.hide_the_stops_record_after_the_cancel()

    assert live.tick(EXIT) == 0

    assert live.cancelled() == live.arm_cancel_ids()
    _held_for_an_unconfirmed_stop(live, live_env)


@VENUES
def test_a_cancelled_stop_whose_record_cannot_be_read_refuses_the_close(live_env, venue):
    live = _live(live_env, venue)
    live.hide_the_stops_record_after_the_cancel()

    result = live.close()

    assert (result.code, result.ok) == (run.STOP_CANCEL_FAILED, False)
    assert (live.sells(), live.base()) == ([], live.qty + EXTERNAL)


# ---- execution only a stop's record shows is held until its fill is listed ---------------

# The journal debits a stop's execution only by listed fill id. What a cancelled stop's
# order record shows it executed beyond every fill listed for it, and beyond what the
# journal debited for it, comes off the exit, but the journal still counts it as owned.
# The run holds it (``run.UNLISTED_STOP_KIND``): nothing is sold, re-protected or raised
# for the arm, and nothing enters, until fills naming the stop are debited for all of it
# or an operator resolves it in Operations.

LATER = (*AFTER, "9")  # neither enters nor exits
LATER_STILL = (*LATER, "9")


def _held_stop_coid(home: Path, hold: kb_obligations.Obligation) -> str:
    return run._hold_body(home, hold.coid)["order_coid"]


def _sell_part_of_the_stop_and_exit(live: _Live, home: Path) -> tuple[Decimal, kb_obligations.Obligation]:
    """The stop sold 40% unlisted before the tick; the exit sells the rest and holds that 40%."""
    live.only_the_arms_stop_rests()
    sold = live.qty * Decimal("0.4")
    live.sell_part_of_the_stop_before_the_tick(sold)
    assert live.tick(EXIT) == 0
    assert (live.sells(), live.base()) == ([live.qty - sold], EXTERNAL)
    [hold] = _stop_holds(home)
    assert (hold.qty, hold.pair, hold.venue, hold.mode) == (sold, live.pair, live.venue, "live")
    return sold, hold


@VENUES
def test_a_stop_sale_no_fill_lists_holds_the_arm_until_an_operator_resolves_it(live_env, venue):
    live = _live(live_env, venue)
    sold, hold = _sell_part_of_the_stop_and_exit(live, live_env)

    for closes in (AFTER, LATER):
        assert live.tick(closes) == 0
        detail = _record_at(live_env, _bar_ts(closes))["detail"]
        assert detail["stops_unlisted"] == [hold.coid]
    assert live.owned() == sold, "the journal still counts the stop's unlisted sale as owned"
    assert live.stops_placed() == [], "no stop is placed for units the stop already sold"
    assert (live.sells(), live.base()) == ([live.qty - sold], EXTERNAL), "nothing is sold twice"
    assert [h.coid for h in _stop_holds(live_env)] == [hold.coid]
    assert kb_obligations.read_obligations(live_env).blocks_entries(venue=venue, mode="live")

    resolved = run.resolve_order_by_operator(
        coid=hold.coid, outcome=run.OPERATOR_EXECUTED, executed_qty=str(sold), confirmation=hold.coid, home=live_env
    )

    assert resolved.code == "order_resolved"
    assert live.owned() == 0
    assert _stop_holds(live_env) == []
    assert live.tick(LATER_STILL) == 0
    assert "stops_unlisted" not in _record_at(live_env, _bar_ts(LATER_STILL))["detail"]
    assert (live.sells(), live.stops_placed(), live.base()) == ([live.qty - sold], [], EXTERNAL)


@VENUES
def test_an_operator_may_not_assert_a_held_stop_sold_more_than_its_record_showed(live_env, venue):
    live = _live(live_env, venue)
    sold, hold = _sell_part_of_the_stop_and_exit(live, live_env)

    resolved = run.resolve_order_by_operator(
        coid=hold.coid,
        outcome=run.OPERATOR_EXECUTED,
        executed_qty=str(sold * 2),
        confirmation=hold.coid,
        home=live_env,
    )

    assert resolved.code == "executed_qty_above_requested"
    assert [h.coid for h in _stop_holds(live_env)] == [hold.coid]


@VENUES
def test_a_held_stop_sale_settles_once_a_tick_debits_its_listed_fill(live_env, venue):
    live = _live(live_env, venue)
    sold, hold = _sell_part_of_the_stop_and_exit(live, live_env)
    live.list_the_stops_earlier_fill(sold)

    assert live.tick(AFTER) == 0  # the fill is listed: the tick debits it by id
    assert live.owned() == 0
    assert live.tick(LATER) == 0

    assert _stop_holds(live_env) == []
    resolution = kb_obligations.read_resolution(live_env, hold.coid)
    assert (resolution["outcome"], Decimal(resolution["filled_qty"]), resolution["evidence"]) == (
        "filled",
        sold,
        "stop_fill_listed",
    )
    assert (live.sells(), live.stops_placed(), live.base()) == ([live.qty - sold], [], EXTERNAL)


@VENUES
def test_a_fill_listed_after_an_operator_resolved_a_held_stop_sale_is_held_not_debited_again(live_env, venue):
    live = _live(live_env, venue)
    sold, hold = _sell_part_of_the_stop_and_exit(live, live_env)
    stop_coid = _held_stop_coid(live_env, hold)
    assert live.tick(AFTER) == 0
    resolved = run.resolve_order_by_operator(
        coid=hold.coid, outcome=run.OPERATOR_EXECUTED, executed_qty=str(sold), confirmation=hold.coid, home=live_env
    )
    assert resolved.code == "order_resolved"
    live.list_the_stops_earlier_fill(sold)

    assert live.tick(LATER) == 0

    detail = _record_at(live_env, _bar_ts(LATER))["detail"]
    assert [(row["coid"], Decimal(row["qty"])) for row in detail["stop_fills_held"]] == [(stop_coid, sold)]
    assert not detail.get("stop_fill_ids"), "the fill the operator already counted is not debited again"
    assert detail["exits_held_by"] == [row["hold"] for row in detail["stop_fills_held"]]
    assert (live.sells(), live.stops_placed(), live.base()) == ([live.qty - sold], [], EXTERNAL)


@VENUES
def test_close_is_refused_while_a_stop_sale_is_held(live_env, venue):
    live = _live(live_env, venue)
    sold, _hold = _sell_part_of_the_stop_and_exit(live, live_env)
    assert live.tick(AFTER) == 0  # the exit settles; the stop's sale stays held

    result = live.close(AFTER)

    assert (result.code, result.ok) == ("obligation_open", False)
    assert (live.sells(), live.stops_placed(), live.base()) == ([live.qty - sold], [], EXTERNAL)


@VENUES
def test_an_earlier_stops_debit_never_covers_what_a_repaired_stop_sold_unlisted(live_env, venue):
    """The entry's stop sold 40% of the position, listed and debited by an earlier tick. The stop
    repaired after it rested for the 60% left and sold another 40% that no fill lists. The earlier
    debit was for the entry's stop: the exit sells only the 20% left, and holds the repaired stop's."""
    live = _live(live_env, venue, arm_stop="repaired")
    live.only_the_arms_stop_rests()
    part = live.qty * Decimal("0.4")
    live.journal_the_entry_stops_sale(part)
    live.size_the_arms_stop(live.qty - part)
    live.sell_part_of_the_stop_before_the_tick(part)
    assert live.owned() == live.qty - part

    assert live.tick(EXIT) == 0

    assert live.sells() == [live.qty - 2 * part]
    assert live.base() == EXTERNAL, "the external units are untouched"
    [hold] = _stop_holds(live_env)
    assert (hold.qty, _held_stop_coid(live_env, hold)) == (part, _coid(venue, live.pair, "stop", 3 * H))


# ---- an operator confirms only what a held stop's record showed --------------------------

# A stop hold keeps back what the stop's own order record showed it executed. Resolving it
# as not executed, or as less, would count units the stop already sold as owned again: the
# next tick would place a stop for them and Close would sell them out of the external units.


@VENUES
@pytest.mark.parametrize("answer", ["not_executed", "less"])
def test_an_operator_may_not_retire_a_held_stop_sale_as_not_executed_or_below_its_record(live_env, venue, answer):
    live = _live(live_env, venue)
    sold, hold = _sell_part_of_the_stop_and_exit(live, live_env)

    if answer == "not_executed":
        resolved = run.resolve_order_by_operator(
            coid=hold.coid, outcome=run.OPERATOR_NOT_EXECUTED, confirmation=hold.coid, home=live_env
        )
    else:
        resolved = run.resolve_order_by_operator(
            coid=hold.coid,
            outcome=run.OPERATOR_EXECUTED,
            executed_qty=str(sold / 2),
            confirmation=hold.coid,
            home=live_env,
        )

    assert resolved.code == "executed_below_stop_record"
    assert [h.coid for h in _stop_holds(live_env)] == [hold.coid], "the hold stays"
    for closes in (AFTER, LATER):
        assert live.tick(closes) == 0
    assert live.owned() == sold, "the journal still counts the held sale as owned, and the hold stays"
    assert [h.coid for h in _stop_holds(live_env)] == [hold.coid]
    assert live.stops_placed() == [], "no stop is placed for units the stop already sold"
    assert (live.sells(), live.base()) == ([live.qty - sold], EXTERNAL)
    result = live.close(LATER)
    assert (result.code, result.ok) == ("obligation_open", False)
    assert (live.sells(), live.base()) == ([live.qty - sold], EXTERNAL), "Close sells none of the external units"


@VENUES
def test_operations_shows_a_held_stop_sale_with_its_stop_orders_and_the_quantity_its_record_showed(live_env, venue):
    live = _live(live_env, venue)
    sold, hold = _sell_part_of_the_stop_and_exit(live, live_env)

    rows = {row["client_order_id"]: row for row in operations.list_unresolved_orders(live_env, now=NOW)}

    assert rows[hold.coid]["held_stop"] == {
        "stop_order_id": _held_stop_coid(live_env, hold),
        "order_ids": live.arm_cancel_ids(),
        "qty": format(sold, "f"),
    }
    assert "held_fill" not in rows[hold.coid]
    assert [coid for coid, row in rows.items() if "held_stop" in row] == [hold.coid]


# ---- the stops a cancel takes off the book are recorded before it --------------------------

# Before an exit or Close cancels the arm's stops it records them, one file per identity
# under ``run.STOP_CANCEL_DIR``, and removes the record once what they executed is held.
# A run that stops in between, or a hold that cannot be written, leaves the record: the
# next tick (or Close) reads each recorded stop's own order record and holds what it
# executed before anything is sold, re-protected or raised for the arm.


class _Stopped(BaseException):
    """The process stops here: none of the run's handlers catches it."""


def _stop_here(*_args, **_kwargs):
    raise _Stopped


def _no_store(*_args, **_kwargs):
    raise StoreFull("disk full")


def _cancel_records(home: Path) -> list[Path]:
    folder = home / run.STOP_CANCEL_DIR
    return sorted(folder.iterdir()) if folder.is_dir() else []


def _sell_part_of_the_stop(live: _Live) -> Decimal:
    """The stop sold 40% before the tick and still rests for the rest; no fill lists the sale."""
    live.only_the_arms_stop_rests()
    sold = live.qty * Decimal("0.4")
    live.sell_part_of_the_stop_before_the_tick(sold)
    return sold


@VENUES
def test_a_run_that_stops_after_the_exit_cancels_the_stop_holds_what_it_sold_on_restart(live_env, venue, monkeypatch):
    live = _live(live_env, venue)
    sold = _sell_part_of_the_stop(live)
    with monkeypatch.context() as stopped:
        stopped.setattr(run, "_commit_unlisted_stop_holds", _stop_here)
        with pytest.raises(_Stopped):
            live.tick(EXIT)
    assert live.cancelled() == live.arm_cancel_ids()
    assert not live.arm_stop_resting(), "the stop is off the book and its sale is not held"
    assert (live.sells(), _stop_holds(live_env)) == ([], [])
    assert len(_cancel_records(live_env)) == 1

    assert live.tick(EXIT) == 0  # the run starts again on the same bar

    hold = _held_for(live_env, sold)
    assert run._hold_body(live_env, hold)["order_coid"] == _coid(venue, live.pair, "entry", ENTRY_BAR)
    assert _cancel_records(live_env) == []
    assert (live.sells(), live.stops_placed()) == ([], []), "nothing is sold or re-protected while it is held"
    assert live.base() == live.qty - sold + EXTERNAL
    assert _record_at(live_env, _bar_ts(EXIT))["detail"]["stops_unlisted"] == [hold]

    resolved = run.resolve_order_by_operator(
        coid=hold, outcome=run.OPERATOR_EXECUTED, executed_qty=str(sold), confirmation=hold, home=live_env
    )
    assert resolved.code == "order_resolved"
    assert live.tick(AFTER) == 0
    assert live.owned() == live.qty - sold
    assert live.stops_placed() == [live.qty - sold], "only what the arm still owns is re-protected"
    assert (live.sells(), live.base()) == ([], live.qty - sold + EXTERNAL)


@VENUES
def test_a_close_that_stops_after_it_cancels_the_stop_holds_what_it_sold_when_retried(live_env, venue, monkeypatch):
    live = _live(live_env, venue)
    sold = _sell_part_of_the_stop(live)
    with monkeypatch.context() as stopped:
        stopped.setattr(run, "_commit_unlisted_stop_holds", _stop_here)
        with pytest.raises(_Stopped):
            live.close()
    assert live.cancelled() == live.arm_cancel_ids()
    assert (live.sells(), _stop_holds(live_env)) == ([], [])

    result = live.close()

    assert (result.code, result.ok) == ("obligation_open", False)
    _held_for(live_env, sold)
    assert _cancel_records(live_env) == []
    assert (live.sells(), live.base()) == ([], live.qty - sold + EXTERNAL)


@VENUES
def test_a_stop_sale_whose_hold_cannot_be_written_is_held_by_the_next_tick(live_env, venue, monkeypatch):
    live = _live(live_env, venue)
    sold = _sell_part_of_the_stop(live)
    with monkeypatch.context() as broken:
        broken.setattr(run, "_commit_unlisted_stop_holds", _no_store)
        assert live.tick(EXIT) == 1
    detail = _record_at(live_env, _bar_ts(EXIT))["detail"]
    assert (detail["intent_refused"], detail["stop_cancel_pending"], detail["exit_qty"]) == ("store_full", True, "0")
    assert (live.sells(), _stop_holds(live_env)) == ([], [])
    assert len(_cancel_records(live_env)) == 1

    assert live.tick(AFTER) == 0

    hold = _held_for(live_env, sold)
    assert _cancel_records(live_env) == []
    assert live.stops_placed() == [], "no stop is placed for the units the cancelled stop sold"
    assert (live.sells(), live.base()) == ([], live.qty - sold + EXTERNAL)
    assert _record_at(live_env, _bar_ts(AFTER))["detail"]["stops_unlisted"] == [hold]


@VENUES
def test_a_cancelled_stop_whose_record_still_cannot_be_read_keeps_the_arm_held(live_env, venue):
    live = _live(live_env, venue)
    live.hide_the_stops_record_after_the_cancel()
    assert live.tick(EXIT) == 0
    assert len(_cancel_records(live_env)) == 1

    assert live.tick(AFTER) == 0

    detail = _record_at(live_env, _bar_ts(AFTER))["detail"]
    assert (detail["intent_refused"], detail["stop_cancel_pending"]) == (run.STOP_CANCEL_UNRECONCILED, True)
    assert len(_cancel_records(live_env)) == 1
    assert (live.sells(), live.stops_placed(), _stop_holds(live_env)) == ([], [], [])
    result = live.close(AFTER)
    assert (result.code, result.ok) == (run.STOP_CANCEL_UNRECONCILED, False)
    assert (live.sells(), live.base()) == ([], live.qty + EXTERNAL)


def _recorded_ids(home: Path) -> list[str]:
    """The stop order ids the identity's stop cancel record names (none when there is none)."""
    records = _cancel_records(home)
    return json.loads(records[0].read_text())["order_ids"] if records else []


def _record_ids_at_each_cancel(live: _Live, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """What the record named each time the venue was asked to cancel."""
    seen: list[list[str]] = []
    cancel = live.book._cancel

    def recorded_then_cancel(*args, **kwargs):
        seen.append(_recorded_ids(live.home))
        return cancel(*args, **kwargs)

    monkeypatch.setattr(live.book, "_cancel", recorded_then_cancel)
    return seen


@VENUES
def test_a_stop_only_the_cancels_own_read_finds_is_recorded_before_its_cancel_and_held_on_restart(
    live_env, venue, monkeypatch
):
    live = _live(live_env, venue)
    sold = _sell_part_of_the_stop(live)
    live.leave_the_arms_stop_off_the_snapshot()
    at_cancel = _record_ids_at_each_cancel(live, monkeypatch)
    with monkeypatch.context() as stopped:
        stopped.setattr(run, "_commit_unlisted_stop_holds", _stop_here)
        with pytest.raises(_Stopped):
            live.tick(EXIT)
    assert live.cancelled() == live.arm_cancel_ids()
    assert at_cancel == [live.arm_cancel_ids()], "the stop is recorded before its cancel is sent"
    assert (live.sells(), _stop_holds(live_env)) == ([], [])

    assert live.tick(EXIT) == 0  # the run starts again on the same bar

    hold = _held_for(live_env, sold)
    assert _cancel_records(live_env) == []
    assert (live.sells(), live.stops_placed()) == ([], []), "nothing is sold or re-protected while it is held"
    assert live.base() == live.qty - sold + EXTERNAL
    resolved = run.resolve_order_by_operator(
        coid=hold, outcome=run.OPERATOR_EXECUTED, executed_qty=str(sold), confirmation=hold, home=live_env
    )
    assert resolved.code == "order_resolved"
    assert live.tick(AFTER) == 0
    assert live.stops_placed() == [live.qty - sold], "only what the arm still owns is re-protected"
    assert (live.sells(), live.base()) == ([], live.qty - sold + EXTERNAL)


@VENUES
def test_a_close_that_stops_after_cancelling_a_stop_only_its_own_read_found_holds_it_when_retried(
    live_env, venue, monkeypatch
):
    live = _live(live_env, venue)
    sold = _sell_part_of_the_stop(live)
    live.leave_the_arms_stop_off_the_snapshot()
    at_cancel = _record_ids_at_each_cancel(live, monkeypatch)
    with monkeypatch.context() as stopped:
        stopped.setattr(run, "_commit_unlisted_stop_holds", _stop_here)
        with pytest.raises(_Stopped):
            live.close()
    assert at_cancel == [live.arm_cancel_ids()]
    assert (live.sells(), _stop_holds(live_env)) == ([], [])

    result = live.close()

    assert (result.code, result.ok) == ("obligation_open", False)
    _held_for(live_env, sold)
    assert _cancel_records(live_env) == []
    assert (live.sells(), live.base()) == ([], live.qty - sold + EXTERNAL)


@VENUES
def test_the_record_never_names_a_stop_the_person_placed(live_env, venue, monkeypatch):
    live = _live(live_env, venue)
    live.fail_cancel("refuse" if venue == "kraken" else "DUPLICATE_CANCEL_REQUEST")
    at_cancel = _record_ids_at_each_cancel(live, monkeypatch)

    assert live.tick(EXIT) == 0

    assert at_cancel == [live.arm_cancel_ids()]
    assert _recorded_ids(live_env) == live.arm_cancel_ids()
    assert live.hand_stops_resting() == live.all_hand_stops()


@VENUES
def test_a_stop_whose_accepted_cancel_still_shows_it_resting_stays_recorded_until_it_leaves_the_book(live_env, venue):
    live = _live(live_env, venue)
    sold = _sell_part_of_the_stop(live)
    live.accept_the_cancel_but_leave_the_stop_open()
    assert live.tick(EXIT) == 0  # the cancel is accepted, but the stop still shows resting: the exit is held
    assert live.arm_stop_resting()
    assert (live.sells(), _recorded_ids(live_env)) == ([], live.arm_cancel_ids())

    assert live.tick(AFTER) == 0  # the first read after it still shows the stop resting

    detail = _record_at(live_env, _bar_ts(AFTER))["detail"]
    assert (detail["intent_refused"], detail["stop_cancel_pending"]) == (run.STOP_CANCEL_UNRECONCILED, True)
    assert _recorded_ids(live_env) == live.arm_cancel_ids(), "a stop shown resting is no proof it was not cancelled"
    assert (live.sells(), live.stops_placed(), _stop_holds(live_env)) == ([], [], [])

    live.apply_the_accepted_cancel()  # the venue applies the cancel; the stop leaves the book having sold `sold`
    assert live.tick(LATER) == 0

    hold = _held_for(live_env, sold)
    assert _cancel_records(live_env) == []
    assert (live.sells(), live.stops_placed()) == ([], []), "nothing is sold or re-protected for what it sold"
    assert live.base() == live.qty - sold + EXTERNAL
    resolved = run.resolve_order_by_operator(
        coid=hold, outcome=run.OPERATOR_EXECUTED, executed_qty=str(sold), confirmation=hold, home=live_env
    )
    assert resolved.code == "order_resolved"
    assert live.tick(LATER_STILL) == 0
    assert live.stops_placed() == [live.qty - sold], "only what the arm still owns is re-protected"
    assert (live.sells(), live.base()) == ([], live.qty - sold + EXTERNAL)


@VENUES
def test_a_stop_whose_cancel_was_refused_stays_recorded_while_it_rests_until_close_cancels_it(live_env, venue):
    live = _live(live_env, venue)
    live.fail_cancel("refuse" if venue == "kraken" else "DUPLICATE_CANCEL_REQUEST")
    assert live.tick(EXIT) == 0
    assert _recorded_ids(live_env) == live.arm_cancel_ids()

    assert live.tick(AFTER) == 0

    detail = _record_at(live_env, _bar_ts(AFTER))["detail"]
    assert (detail["intent_refused"], detail["stop_cancel_pending"]) == (run.STOP_CANCEL_UNRECONCILED, True)
    assert _recorded_ids(live_env) == live.arm_cancel_ids()
    assert _stop_holds(live_env) == []
    assert live.arm_stop_resting(), "the stop still protects the position"
    assert (live.sells(), live.stops_placed(), live.base()) == ([], [], live.qty + EXTERNAL)

    live.fail_cancel("accept")
    result = live.close(AFTER)

    assert (result.code, result.ok) == ("close_pending", True)
    assert _cancel_records(live_env) == []
    assert not live.arm_stop_resting()
    assert live.hand_stops_resting() == live.all_hand_stops()
    assert (live.sells(), live.base()) == ([live.qty], EXTERNAL)


NEXT_EXIT = (*AFTER, "13", "10")  # the exit signal again, on bar 7


@VENUES
def test_the_next_exit_cancels_again_a_recorded_stop_that_still_rests_and_sells_only_what_it_left(live_env, venue):
    live = _live(live_env, venue)
    sold = _sell_part_of_the_stop(live)
    live.accept_the_cancel_but_leave_the_stop_open()
    assert live.tick(EXIT) == 0
    assert live.tick(AFTER) == 0
    assert _recorded_ids(live_env) == live.arm_cancel_ids()

    live.fail_cancel("accept")  # the stop still rests; the venue now applies a cancel at once
    assert live.tick(NEXT_EXIT) == 0

    _held_for(live_env, sold)
    assert _cancel_records(live_env) == []
    assert live.sells() == [live.qty - sold], "the exit sells only what the stop left"
    assert live.base() == EXTERNAL


@VENUES
def test_an_exit_that_cannot_record_the_stops_it_would_cancel_cancels_and_sells_nothing(live_env, venue):
    live = _live(live_env, venue)
    (live_env / run.STOP_CANCEL_DIR).write_text("")  # a file where the record's folder goes

    assert live.tick(EXIT) == 1

    assert _record_at(live_env, _bar_ts(EXIT))["detail"]["intent_refused"] == run.StopCancelUnwritable.code
    assert live.cancelled() == []
    assert live.arm_stop_resting(), "the stop still protects the position"
    assert (live.sells(), live.base()) == ([], live.qty + EXTERNAL)


@VENUES
def test_a_close_that_cannot_record_the_stops_it_would_cancel_cancels_and_sells_nothing(live_env, venue):
    live = _live(live_env, venue)
    (live_env / run.STOP_CANCEL_DIR).write_text("")

    result = live.close()

    assert (result.code, result.ok) == (run.StopCancelUnwritable.code, False)
    assert live.cancelled() == []
    assert live.arm_stop_resting()
    assert (live.sells(), live.base()) == ([], live.qty + EXTERNAL)
