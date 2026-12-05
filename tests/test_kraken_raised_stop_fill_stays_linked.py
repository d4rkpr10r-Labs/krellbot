"""A raised Kraken stop stays linked to the entry it protects.

``KrakenVenue.raise_linked_stop`` moves the arm's resting stop through Amend
Order, which changes the order in place: "The order identifiers assigned by Kraken and/or
client will stay the same"
(https://docs.kraken.com/api-reference/trading/amend-order). The raised stop
keeps its txid, its ``cl_ord_id`` and the ``refid`` naming its entry, so its
fill links to the entry coid and the tick journals it once, with no unlinked
sell hold and no operator resolve.

Edit Order, which ``raise_stop`` used before, cancels the order and creates
one with a new txid, without ``cl_ord_id`` or the old ``userref``
(https://docs.kraken.com/api-reference/trading/edit-order). The fake here
models both endpoints as documented, so a raise through Edit Order leaves
the fill unlinkable.

Only a sell stop linked to one of the arm's journaled orders is moved, by its
own ``cl_ord_id`` or through its ``refid``; a stop the person placed by hand
on the pair stays where it is.

Runs on fake transports with the release gate patched in-process
(``live_capable_release``); ``PAPER_ONLY_RELEASE`` stays True in source.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest
from fakes.fake_kraken import FakeKrakenTransport, order_info
from fakes.fake_kraken import RecordedCall as KrakenCall
from fakes.live_grant import write_grant

from krellbot import journal as kb_journal
from krellbot import run
from krellbot.config import ArmedPack, Config, save_config
from krellbot.execution.obligations import read_obligations
from krellbot.pack.model import Candle
from krellbot.release_policy import PaperOnlyReleaseError
from krellbot.run.reconcile import OwnershipIdentity, project_ownership
from krellbot.venues.kraken import KrakenVenue, coid_userref

KRAKEN_KEY = "FAKE_KEY_FOR_KRAKEN_TESTS"
KRAKEN_SECRET = "kQH5HW/8p1uGOVjbgWA7FunAmGO8lsSUXNsu3eow76sz84Q18fWxnyRzBHCd3pd5nE9qa99HAZtuZuj6F1huXg=="

PAIR = "SUIUSD"
PACK = "kraken-raised-stop"
H = 3_600_000
ENTRY_BAR = 2 * H
EXTERNAL = Decimal(100)
ENTRY_TXID = "OENTRY-AAAAA-BBBBBB"
STOP_TXID = "OSTOP-CCCCC-DDDDDD"
EDITED_TXID = "OEDIT-EEEEE-FFFFFF"
MANUAL_SELL_TXID = "OMANS-GGGGG-HHHHHH"
MANUAL_BUY_TXID = "OMANB-IIIII-JJJJJJ"
OTHER_COID_TXID = "OOTHR-KKKKK-LLLLLL"
OWN = frozenset({"entry-coid"})
AMEND_ID = "TEZA4R-DSDGT-IJBOJK"


class DocumentedBook(FakeKrakenTransport):
    """A Kraken order book that Amend Order and Edit Order change as documented.

    ``open_rows`` and ``closed_rows`` are what OpenOrders and ClosedOrders
    list, by txid; QueryOrders reads either. Amend Order changes the named
    order's trigger price in place and answers an ``amend_id``. Edit Order
    cancels the order and opens a new one under a new txid with neither
    ``cl_ord_id`` nor ``refid``. ``refuse_amend`` makes Amend Order answer a
    documented error.
    """

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.open_rows: dict[str, dict] = {}
        self.closed_rows: dict[str, dict] = {}
        self.trades: dict[str, dict] = {}
        self.refuse_amend = False

    def post(self, url: str, form: dict[str, str], headers: dict[str, str]) -> dict:
        endpoint = url.rsplit("/", 1)[-1]
        if endpoint in ("OpenOrders", "ClosedOrders", "QueryOrders", "TradesHistory", "AmendOrder", "EditOrder"):
            self.calls.append(KrakenCall(url=url, form=dict(form), headers=dict(headers)))
        if endpoint == "OpenOrders":
            return {"error": [], "result": {"open": dict(self.open_rows)}}
        if endpoint == "ClosedOrders":
            return {"error": [], "result": {"closed": dict(self.closed_rows), "count": len(self.closed_rows)}}
        if endpoint == "QueryOrders":
            rows = {**self.closed_rows, **self.open_rows}
            asked = [txid for txid in str(form.get("txid", "")).split(",") if txid]
            return {"error": [], "result": {txid: rows[txid] for txid in asked if txid in rows}}
        if endpoint == "TradesHistory":
            return {"error": [], "result": {"trades": dict(self.trades), "count": len(self.trades)}}
        if endpoint == "AmendOrder":
            return self._amend(form)
        if endpoint == "EditOrder":
            return self._edit(form)
        return super().post(url, form, headers)

    def _amend(self, form: dict[str, str]) -> dict:
        if self.refuse_amend:
            return {"error": ["EOrder:Unknown order"]}
        txid = form.get("txid") or next(
            (t for t, row in self.open_rows.items() if row.get("cl_ord_id") == form.get("cl_ord_id")), None
        )
        if txid not in self.open_rows:
            return {"error": ["EOrder:Unknown order"]}
        row = self.open_rows[txid]
        price = form["trigger_price"]
        row["descr"]["price"] = price
        row["stopprice"] = price
        return {"error": [], "result": {"amend_id": AMEND_ID}}

    def _edit(self, form: dict[str, str]) -> dict:
        old = self.open_rows.pop(str(form.get("txid")), None)
        if old is None:
            return {"error": ["EOrder:Unknown order"]}
        price = form.get("price", old["stopprice"])
        new = order_info(
            vol=old["vol"],
            vol_exec="0",
            status="open",
            pair=old["descr"]["pair"],
            side=old["descr"]["type"],
            ordertype=old["descr"]["ordertype"],
            stopprice=price,
        )
        self.open_rows[EDITED_TXID] = new
        self.closed_rows[str(form.get("txid"))] = {**old, "status": "canceled"}
        return {"error": [], "result": {"status": "ok", "txid": EDITED_TXID, "originaltxid": form.get("txid")}}


def _trade(ordertxid: str, vol: Decimal) -> dict:
    """One documented TradesHistory row for a stop-loss sell."""
    return {
        "ordertxid": ordertxid,
        "postxid": "TKH2SE-M7IF5-CFI7LT",
        "pair": PAIR,
        "time": 1_700_000_100.25,
        "type": "sell",
        "ordertype": "stop-loss",
        "price": "7.0000",
        "cost": str(vol * 7),
        "fee": "0.01",
        "vol": str(vol),
        "margin": "0.00000",
        "misc": "",
        "trade_id": 4_242,
        "maker": False,
    }


def _venue(transport, home: Path | None = None) -> KrakenVenue:
    return KrakenVenue(
        KRAKEN_KEY,
        KRAKEN_SECRET,
        transport,
        now_ms=lambda: 1_700_000_000_000,
        min_interval_ms=0,
        home=home,
    )


def _book_with_resting_stop(*, stop_coid: str | None = None) -> DocumentedBook:
    """An entry ``ENTRY_TXID`` executed 4 SUI; its stop-loss rests at 6 as ``STOP_TXID``."""
    book = DocumentedBook(
        asset_pairs={PAIR: {"ordermin": "0.01", "costmin": "0.5", "lot_decimals": 5, "pair_decimals": 4}},
        balances={"USD": "100", "SUI": "4"},
    )
    book.closed_rows[ENTRY_TXID] = order_info(
        vol="4", vol_exec="4", status="closed", pair=PAIR, cl_ord_id="entry-coid", userref=coid_userref("entry-coid")
    )
    book.open_rows[STOP_TXID] = order_info(
        vol="4",
        vol_exec="0",
        status="open",
        pair=PAIR,
        side="sell",
        ordertype="stop-loss",
        refid=None if stop_coid else ENTRY_TXID,
        cl_ord_id=stop_coid,
        stopprice="6.0000",
    )
    return book


def _calls(book: DocumentedBook, *endpoints: str) -> list[KrakenCall]:
    return [c for c in book.calls if c.url.rsplit("/", 1)[-1] in endpoints]


# ---- the adapter --------------------------------------------------------------------


@pytest.mark.usefixtures("live_capable_release")
def test_raising_a_stop_amends_its_trigger_price_in_place():
    book = _book_with_resting_stop()

    _venue(book).raise_linked_stop(PAIR, Decimal("7.000049"), order_coids=OWN)

    [amend] = _calls(book, "AmendOrder")
    assert amend.form["txid"] == STOP_TXID
    assert amend.form["trigger_price"] == "7.0000"  # quantized to the pair's price decimals
    assert set(amend.form) == {"txid", "trigger_price", "nonce"}
    assert _calls(book, "EditOrder", "AddOrder", "CancelOrder") == []


@pytest.mark.usefixtures("live_capable_release")
def test_a_raised_stop_keeps_its_txid_and_rests_at_the_new_price():
    book = _book_with_resting_stop()
    venue = _venue(book)

    venue.raise_linked_stop(PAIR, Decimal(7), order_coids=OWN)

    [stop] = [o for o in _venue(book).snapshot().open_orders if o.stop_price is not None]
    assert stop.id == STOP_TXID
    assert stop.stop_price == Decimal("7.0000")


@pytest.mark.usefixtures("live_capable_release")
def test_a_raised_conditional_close_stop_fill_links_to_its_entry():
    book = _book_with_resting_stop()
    _venue(book).raise_linked_stop(PAIR, Decimal(7), order_coids=OWN)

    executed = {**book.open_rows.pop(STOP_TXID), "status": "closed", "vol_exec": "4"}
    book.closed_rows[STOP_TXID] = executed
    book.trades["TSTOP0-AAAAA-BBBBBB"] = _trade(STOP_TXID, Decimal(4))

    [fill] = _venue(book).snapshot().recent_fills
    assert fill.order_coid == "entry-coid"
    assert fill.order_unknown is False


@pytest.mark.usefixtures("live_capable_release")
def test_a_raised_repaired_stop_fill_links_by_its_own_client_order_id():
    book = _book_with_resting_stop(stop_coid="repaired-stop-coid")
    _venue(book).raise_linked_stop(PAIR, Decimal(7), order_coids={"repaired-stop-coid"})

    executed = {**book.open_rows.pop(STOP_TXID), "status": "closed", "vol_exec": "4"}
    book.closed_rows[STOP_TXID] = executed
    book.trades["TSTOP0-AAAAA-BBBBBB"] = _trade(STOP_TXID, Decimal(4))

    [fill] = _venue(book).snapshot().recent_fills
    assert fill.order_coid == "repaired-stop-coid"
    assert fill.order_unknown is False


@pytest.mark.usefixtures("live_capable_release")
def test_a_refused_amend_raises_and_places_or_cancels_nothing():
    book = _book_with_resting_stop()
    book.refuse_amend = True

    with pytest.raises(RuntimeError):
        _venue(book).raise_linked_stop(PAIR, Decimal(7), order_coids=OWN)

    assert len(_calls(book, "AmendOrder")) == 1
    assert _calls(book, "EditOrder", "AddOrder", "CancelOrder") == []
    assert book.open_rows[STOP_TXID]["stopprice"] == "6.0000"


def test_the_paper_only_release_refuses_a_raise_before_any_call():
    book = _book_with_resting_stop()

    with pytest.raises(PaperOnlyReleaseError):
        _venue(book).raise_stop(PAIR, Decimal(7))

    assert book.calls == []


def _manual_stop(*, side: str, stopprice: str, cl_ord_id: str | None = None) -> dict:
    """A stop the person placed on the pair: no ``refid``, and no ``cl_ord_id`` unless given."""
    return order_info(
        vol="1",
        vol_exec="0",
        status="open",
        pair=PAIR,
        side=side,
        ordertype="stop-loss",
        cl_ord_id=cl_ord_id,
        stopprice=stopprice,
    )


@pytest.mark.usefixtures("live_capable_release")
def test_only_the_arms_linked_sell_stop_is_amended():
    book = _book_with_resting_stop()  # the entry's conditional close, linked through its refid
    book.open_rows[MANUAL_SELL_TXID] = _manual_stop(side="sell", stopprice="5.0000")
    book.open_rows[MANUAL_BUY_TXID] = _manual_stop(side="buy", stopprice="20.0000")
    book.open_rows[OTHER_COID_TXID] = _manual_stop(side="sell", stopprice="5.5000", cl_ord_id="not-this-arms")

    _venue(book).raise_linked_stop(PAIR, Decimal(7), order_coids=OWN)

    [amend] = _calls(book, "AmendOrder")
    assert amend.form["txid"] == STOP_TXID
    assert book.open_rows[STOP_TXID]["stopprice"] == "7.0000"
    assert book.open_rows[MANUAL_SELL_TXID]["stopprice"] == "5.0000"
    assert book.open_rows[MANUAL_BUY_TXID]["stopprice"] == "20.0000"
    assert book.open_rows[OTHER_COID_TXID]["stopprice"] == "5.5000"
    assert _calls(book, "EditOrder", "AddOrder", "CancelOrder") == []


@pytest.mark.usefixtures("live_capable_release")
def test_a_stop_whose_origin_kraken_does_not_show_is_left_as_it_is():
    book = _book_with_resting_stop()
    del book.closed_rows[ENTRY_TXID]  # Query Orders no longer shows the entry its refid names

    _venue(book).raise_linked_stop(PAIR, Decimal(7), order_coids=OWN)

    assert _calls(book, "AmendOrder") == []
    assert book.open_rows[STOP_TXID]["stopprice"] == "6.0000"


@pytest.mark.usefixtures("live_capable_release")
def test_a_linked_stop_already_at_or_above_the_new_trigger_is_never_lowered():
    book = _book_with_resting_stop()  # rests at 6

    _venue(book).raise_linked_stop(PAIR, Decimal(5), order_coids=OWN)
    _venue(book).raise_linked_stop(PAIR, Decimal(6), order_coids=OWN)

    assert _calls(book, "AmendOrder") == []
    assert book.open_rows[STOP_TXID]["stopprice"] == "6.0000"


@pytest.mark.usefixtures("live_capable_release")
def test_a_raise_that_does_not_name_the_arms_orders_amends_nothing():
    book = _book_with_resting_stop()

    _venue(book).raise_stop(PAIR, Decimal(7))

    assert _calls(book, "AmendOrder", "EditOrder", "AddOrder", "CancelOrder") == []
    assert book.open_rows[STOP_TXID]["stopprice"] == "6.0000"


# ---- a live arm through the tick ------------------------------------------------------


def _candle(ts_ms: int, close: str) -> Candle:
    c = Decimal(close)
    return Candle(ts_ms=ts_ms, open=c, high=c + 1, low=c - 1, close=c, volume=Decimal(100))


# The pack enters when close crosses above sma2 and exits when it crosses below.
# A second cross above while holding (the "14" bar) raises the stop to 7.
ENTRY_BARS = [_candle(0, "10"), _candle(H, "10"), _candle(ENTRY_BAR, "12")]


def _bars(*closes: str) -> list[Candle]:
    return [*ENTRY_BARS, *(_candle((3 + i) * H, close) for i, close in enumerate(closes))]


def _arm(home: Path) -> None:
    pack = {
        "schema_version": 1,
        "id": PACK,
        "version": "1.0.0",
        "label": "Kraken raised stop",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 50}},
        "markets": [{"venue": "kraken", "pair": PAIR}],
    }
    pack_path = home / f"{PACK}.json"
    pack_path.write_text(json.dumps(pack), encoding="utf-8")
    armed = ArmedPack(
        pack_path=str(pack_path),
        pack_sha256="0" * 64,
        pack_id=PACK,
        pack_version="1.0.0",
        venue="kraken",
        pair=PAIR,
        cap=Decimal(100),
        stop=Decimal(5),
        mode="live",
        starting_cash=Decimal(100),
        requires_license=False,
        armed_at_ts=1,
    )
    save_config(home, Config(armed=[armed]))


IDENTITY = OwnershipIdentity(pack_id=PACK, venue="kraken", pair=PAIR, mode="live")


class _Arm:
    """A live SUIUSD arm whose entry executed and whose conditional-close stop rests at 6."""

    def __init__(self, home: Path) -> None:
        self.home = home
        self.entry_coid = run.coid_for(
            pack_id=PACK, pack_version="1.0.0", venue="kraken", pair=PAIR, bar_ts=ENTRY_BAR, intent="entry"
        )
        self.book = DocumentedBook(
            responses=[{"error": [], "result": {"descr": {"order": "buy SUIUSD @ market"}, "txid": [ENTRY_TXID]}}],
            asset_pairs={PAIR: {"ordermin": "0.01", "costmin": "0.5", "lot_decimals": 5, "pair_decimals": 4}},
            balances={"USD": "100"},
        )
        self.qty = Decimal(0)

    def tick(self, bars: list[Candle]) -> None:
        rc = run.tick(
            venue="kraken",
            venue_obj=_venue(self.book, self.home),
            reader=lambda *_: bars,
            home=self.home,
            clock=lambda: 1_700_000_000,
        )
        assert rc == 0

    def enter(self) -> Decimal:
        self.tick(ENTRY_BARS)
        [add] = _calls(self.book, "AddOrder")
        self.qty = Decimal(add.form["volume"])
        self.book.closed_rows[ENTRY_TXID] = order_info(
            vol=str(self.qty),
            vol_exec=str(self.qty),
            status="closed",
            pair=PAIR,
            cl_ord_id=self.entry_coid,
            userref=coid_userref(self.entry_coid),
        )
        self.book.open_rows[STOP_TXID] = order_info(
            vol=str(self.qty),
            vol_exec="0",
            status="open",
            pair=PAIR,
            side="sell",
            ordertype="stop-loss",
            refid=ENTRY_TXID,
            stopprice="6.0000",
        )
        self.book.balances["SUI"] = str(self.qty + EXTERNAL)
        self.tick(ENTRY_BARS)
        return self.qty

    def resting_stop(self) -> tuple[str, Decimal]:
        [(txid, row)] = list(self.book.open_rows.items())
        return txid, Decimal(row["stopprice"])

    def raised_stop_fills(self) -> None:
        """Whatever order now rests as the stop executes in full; external units stay."""
        txid, row = next(iter(self.book.open_rows.items()))
        self.book.open_rows.pop(txid)
        self.book.closed_rows[txid] = {**row, "status": "closed", "vol_exec": str(self.qty)}
        self.book.trades["TSTOP0-AAAAA-BBBBBB"] = _trade(txid, self.qty)
        self.book.balances["SUI"] = str(EXTERNAL)

    def sells(self) -> list[KrakenCall]:
        return [c for c in _calls(self.book, "AddOrder") if c.form.get("type") == "sell"]


@pytest.fixture
def arm(home, monkeypatch, live_capable_release):
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    write_grant(home, venue="kraken", pair=PAIR)
    _arm(home)
    return _Arm(home)


def _tick_record(home: Path, bar_ts: int) -> dict:
    [record] = [
        r["detail"]
        for r in kb_journal.read_records_lenient(home)
        if r.get("kind") == "tick"
        and r.get("pack") == PACK
        and r.get("bar_ts") == bar_ts
        and (r.get("detail") or {}).get("reason") != run.RECONCILED_REASON
    ]
    return record


def _holds(home: Path) -> list:
    return [o for o in read_obligations(home).unresolved if o.kind == run.UNLINKED_SELL_KIND]


def test_the_tick_raises_a_live_stop_through_amend_order(arm):
    arm.enter()

    arm.tick(_bars("12", "14"))

    [amend] = _calls(arm.book, "AmendOrder")
    assert amend.form == {"txid": STOP_TXID, "trigger_price": "7.0000", "nonce": amend.form["nonce"]}
    assert arm.resting_stop() == (STOP_TXID, Decimal("7.0000"))
    assert _calls(arm.book, "EditOrder", "CancelOrder") == []
    assert arm.sells() == []


def test_a_raised_stops_fill_is_journaled_once_and_releases_the_arms_exits(arm):
    qty = arm.enter()
    arm.tick(_bars("12", "14"))
    assert arm.resting_stop() == (STOP_TXID, Decimal("7.0000"))

    arm.raised_stop_fills()
    arm.tick(_bars("12", "14", "15"))
    arm.tick(_bars("12", "14", "15", "10"))  # the pack's exit bar

    record = _tick_record(arm.home, 5 * H)
    assert Decimal(record["stop_qty"]) == qty
    assert record["stop_fill_ids"] == ["TSTOP0-AAAAA-BBBBBB"]
    assert "exits_held_by" not in record
    assert _holds(arm.home) == []  # nothing waits for an operator resolve
    assert project_ownership(arm.home, IDENTITY).attributable_qty == 0
    assert Decimal(_tick_record(arm.home, 6 * H)["owned_qty_after"]) == 0
    assert arm.sells() == []  # the exit bar sells no external units


def test_a_refused_amend_leaves_the_stop_where_it_was_and_the_tick_carries_on(arm):
    qty = arm.enter()
    arm.book.refuse_amend = True

    arm.tick(_bars("12", "14"))

    assert arm.resting_stop() == (STOP_TXID, Decimal("6.0000"))
    assert _calls(arm.book, "EditOrder", "CancelOrder") == []
    assert arm.sells() == []
    assert project_ownership(arm.home, IDENTITY).attributable_qty == qty


def test_the_tick_raises_only_the_arms_stop_when_the_person_has_stops_on_the_pair(arm):
    arm.enter()
    arm.book.open_rows[MANUAL_SELL_TXID] = _manual_stop(side="sell", stopprice="5.0000")
    arm.book.open_rows[MANUAL_BUY_TXID] = _manual_stop(side="buy", stopprice="20.0000")

    arm.tick(_bars("12", "14"))

    [amend] = _calls(arm.book, "AmendOrder")
    assert amend.form["txid"] == STOP_TXID
    assert arm.book.open_rows[STOP_TXID]["stopprice"] == "7.0000"
    assert arm.book.open_rows[MANUAL_SELL_TXID]["stopprice"] == "5.0000"
    assert arm.book.open_rows[MANUAL_BUY_TXID]["stopprice"] == "20.0000"
    assert _calls(arm.book, "EditOrder", "CancelOrder") == []
    assert arm.sells() == []


def _manual_stop_first(arm: _Arm, *, stopprice: str) -> None:
    """The person's sell stop on the pair, listed by OpenOrders before the arm's own."""
    arm.book.open_rows = {MANUAL_SELL_TXID: _manual_stop(side="sell", stopprice=stopprice), **arm.book.open_rows}


def test_a_lower_manual_stop_listed_first_does_not_lower_the_arms_stop(arm):
    arm.enter()
    arm.book.open_rows[STOP_TXID]["stopprice"] = "8.0000"  # the arm's stop already rests above the target
    _manual_stop_first(arm, stopprice="5.0000")

    arm.tick(_bars("12", "14"))  # the pack's stop for this bar is 7

    assert _calls(arm.book, "AmendOrder") == []
    assert arm.book.open_rows[STOP_TXID]["stopprice"] == "8.0000"
    assert arm.book.open_rows[MANUAL_SELL_TXID]["stopprice"] == "5.0000"


def test_a_higher_manual_stop_listed_first_does_not_hold_back_the_arms_raise(arm):
    arm.enter()  # the arm's stop rests at 6
    _manual_stop_first(arm, stopprice="9.0000")

    arm.tick(_bars("12", "14"))  # the pack's stop for this bar is 7

    [amend] = _calls(arm.book, "AmendOrder")
    assert amend.form["txid"] == STOP_TXID
    assert arm.book.open_rows[STOP_TXID]["stopprice"] == "7.0000"
    assert arm.book.open_rows[MANUAL_SELL_TXID]["stopprice"] == "9.0000"
