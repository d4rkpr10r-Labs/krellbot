"""Live buy fills name their entry, so the daily-loss gate prices a live entry.

Kraken's trade history names a buy's order by ``ordertxid``, whose Query
Orders Info record carries the entry's ``cl_ord_id``
(https://docs.kraken.com/api-reference/account-data/get-trades-history,
https://docs.kraken.com/api-reference/account-data/query-orders-info).
Coinbase's List Fills names a buy's order by ``order_id``, whose List Orders
record carries the entry's ``client_order_id``
(https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/orders/list-fills).
Both adapters now follow that link for buys as they do for sells, so the
entry's fills name its coid (``Fill.order_coid``). The daily-loss gate
(M28.31) then prices a live entry from those fills: a live arm's equity is
computable while it holds a position, and a limit holds entries on a real
loss rather than on ``loss_limit_unavailable``.

A buy the venue cannot tie to an order (a person's own buy, an order the
venue does not show) names nothing and is never a protective stop
(``order_unknown`` stays False). A live entry with no fill that names it
still fails closed.

Runs on fake transports with the release gate patched in-process
(``live_capable_release``); ``PAPER_ONLY_RELEASE`` stays True in source.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest
from fakes.fake_coinbase import FakeCoinbaseTransport, order_record
from fakes.fake_coinbase import RecordedCall as CoinbaseCall
from fakes.fake_kraken import FakeKrakenTransport, order_info
from fakes.fake_kraken import RecordedCall as KrakenCall
from fakes.live_grant import write_grant

from krellbot import run
from krellbot.config import ArmedPack, Config, save_config
from krellbot.pack.model import Candle
from krellbot.run import daily_loss
from krellbot.run.reconcile import OwnershipIdentity, project_ownership
from krellbot.venues.coinbase import CoinbaseVenue
from krellbot.venues.kraken import KrakenVenue, coid_userref

pytestmark = pytest.mark.usefixtures("live_capable_release")

KRAKEN_KEY = "FAKE_KEY_FOR_KRAKEN_TESTS"
KRAKEN_SECRET = "kQH5HW/8p1uGOVjbgWA7FunAmGO8lsSUXNsu3eow76sz84Q18fWxnyRzBHCd3pd5nE9qa99HAZtuZuj6F1huXg=="
COINBASE_KEY = "organizations/fake-org/apiKeys/fake-coinbase-key-001"
COINBASE_SECRET = "AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQGKiOPddAnxlf1S2y08ul1yymcJvx2UEhvzdIgBtA9vXA=="

PACK = "live-buy-link"
H = 3_600_000
ENTRY_BAR = 2 * H
DAY0 = 1_700_006_400  # 00:00 UTC
T0 = DAY0 + 3_600
STARTING_CASH = Decimal(100)
LIMIT_PCT = Decimal(1)
EXTERNAL = Decimal(100)
FILL_PRICE = Decimal("12.5")
ENTRY_TXID = "OENTRY-AAAAA-BBBBBB"
STOP_TXID = "OSTOP-CCCCC-DDDDDD"


def _candle(ts_ms: int, close: str) -> Candle:
    c = Decimal(close)
    return Candle(ts_ms=ts_ms, open=c, high=c + 1, low=c - 1, close=c, volume=Decimal(100))


# The pack enters on the third bar (close crosses above sma2); "13" holds.
ENTRY_BARS = [_candle(0, "10"), _candle(H, "10"), _candle(ENTRY_BAR, "12")]


def _bars(*closes: str) -> list[Candle]:
    return [*ENTRY_BARS, *(_candle((3 + i) * H, close) for i, close in enumerate(closes))]


def _arm(home: Path, *, venue: str, pair: str) -> None:
    pack = {
        "schema_version": 1,
        "id": PACK,
        "version": "1.0.0",
        "label": "Live buy link",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 50}},
        "markets": [{"venue": venue, "pair": pair}],
    }
    pack_path = home / f"{PACK}.json"
    pack_path.write_text(json.dumps(pack), encoding="utf-8")
    armed = ArmedPack(
        pack_path=str(pack_path),
        pack_sha256="0" * 64,
        pack_id=PACK,
        pack_version="1.0.0",
        venue=venue,
        pair=pair,
        cap=Decimal(100),
        stop=Decimal(5),
        mode="live",
        starting_cash=STARTING_CASH,
        requires_license=False,
        armed_at_ts=1,
        daily_loss_limit_pct=LIMIT_PCT,
    )
    save_config(home, Config(armed=[armed]))


def _coid(venue: str, pair: str) -> str:
    return run.coid_for(pack_id=PACK, pack_version="1.0.0", venue=venue, pair=pair, bar_ts=ENTRY_BAR, intent="entry")


# ---- Kraken ----------------------------------------------------------------------------


class _KrakenBook(FakeKrakenTransport):
    """Kraken whose order lists, Query Orders and trade history come from state."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.open_rows: dict[str, dict] = {}
        self.closed_rows: dict[str, dict] = {}
        self.trades: dict[str, dict] = {}

    def post(self, url: str, form: dict[str, str], headers: dict[str, str]) -> dict:
        endpoint = url.rsplit("/", 1)[-1]
        if endpoint in ("OpenOrders", "ClosedOrders", "QueryOrders", "TradesHistory"):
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
        return super().post(url, form, headers)


def _kraken_trade(ordertxid: str, vol: Decimal, *, side: str, price: Decimal = FILL_PRICE) -> dict:
    """One documented TradesHistory row."""
    return {
        "ordertxid": ordertxid,
        "postxid": "TKH2SE-M7IF5-CFI7LT",
        "pair": "SUIUSD",
        "time": 1_700_000_100.25,
        "type": side,
        "ordertype": "market",
        "price": str(price),
        "cost": str(vol * price),
        "fee": "0.01",
        "vol": str(vol),
        "margin": "0.00000",
        "misc": "",
        "trade_id": 4_242,
        "maker": False,
    }


class _KrakenLive:
    venue = "kraken"
    pair = "SUIUSD"
    base = "SUI"

    def __init__(self, home: Path) -> None:
        self.home = home
        self.entry_coid = _coid(self.venue, self.pair)
        self.book = _KrakenBook(
            responses=[{"error": [], "result": {"descr": {"order": "buy SUIUSD @ market"}, "txid": [ENTRY_TXID]}}],
            asset_pairs={self.pair: {"ordermin": "0.01", "costmin": "0.5", "lot_decimals": 5, "pair_decimals": 4}},
            balances={"USD": "100"},
        )
        self.qty = Decimal(0)

    def venue_obj(self) -> KrakenVenue:
        return KrakenVenue(
            KRAKEN_KEY,
            KRAKEN_SECRET,
            self.book,
            now_ms=lambda: 1_700_000_000_000,
            min_interval_ms=0,
            home=self.home,
        )

    def enter(self, *, buy_fill_shown: bool = True) -> Decimal:
        """Send the entry, then show it executed at ``FILL_PRICE`` with its stop resting."""
        tick(self, ENTRY_BARS, at=T0)
        [add] = [c for c in self.book.calls if c.url.endswith("/AddOrder")]
        self.qty = Decimal(add.form["volume"])
        self.book.closed_rows[ENTRY_TXID] = order_info(
            vol=str(self.qty),
            vol_exec=str(self.qty),
            status="closed",
            pair=self.pair,
            cl_ord_id=self.entry_coid,
            userref=coid_userref(self.entry_coid),
        )
        self.book.open_rows[STOP_TXID] = order_info(
            vol=str(self.qty),
            vol_exec="0",
            status="open",
            pair=self.pair,
            side="sell",
            ordertype="stop-loss",
            refid=ENTRY_TXID,
            stopprice="6.0000",
        )
        if buy_fill_shown:
            self.book.trades["TBUY0-AAAAA-BBBBBB"] = _kraken_trade(ENTRY_TXID, self.qty, side="buy")
        self.book.balances[self.base] = str(self.qty + EXTERNAL)
        tick(self, ENTRY_BARS, at=T0 + 60)  # order_outcome settles what the entry executed
        return self.qty

    def show_buy_fill(self, fill_id: str, qty: Decimal, price: Decimal) -> None:
        """One more of the entry's trades in the history."""
        self.book.trades[fill_id] = _kraken_trade(ENTRY_TXID, qty, side="buy", price=price)

    def drop_fills(self) -> None:
        """Every trade has left the history's recent window."""
        self.book.trades.clear()


# ---- Coinbase --------------------------------------------------------------------------

COINBASE_PRODUCT = {
    "product_id": "BTC-USD",
    "base_increment": "0.00000001",
    "quote_increment": "0.01",
    "base_min_size": "0.00000001",
    "quote_min_size": "1",
    "price": "12",
}


class _CoinbaseBook(FakeCoinbaseTransport):
    """Coinbase whose order history, fills and balances come from state."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.order_rows: list[dict] = []
        self.fill_rows: list[dict] = []
        self.balances: dict[str, Decimal] = {"USD": Decimal(1000)}

    def get(self, url: str, headers: dict[str, str]) -> dict:
        if "orders/historical/batch" in url:
            self.calls.append(CoinbaseCall(method="GET", url=url, headers=dict(headers)))
            return {"orders": [dict(row) for row in self.order_rows], "has_next": False}
        if "orders/historical/fills" in url:
            self.calls.append(CoinbaseCall(method="GET", url=url, headers=dict(headers)))
            return {"fills": [dict(row) for row in self.fill_rows], "cursor": ""}
        if "/brokerage/accounts" in url:
            self.calls.append(CoinbaseCall(method="GET", url=url, headers=dict(headers)))
            return {
                "accounts": [
                    {"currency": asset, "available_balance": {"value": str(value), "currency": asset}}
                    for asset, value in self.balances.items()
                ]
            }
        return super().get(url, headers)


def _coinbase_fill(entry_id: str, order_id: str, size: Decimal, *, side: str, price: Decimal = FILL_PRICE) -> dict:
    """One documented List Fills ``fills[]`` row: it names its order by ``order_id`` only."""
    return {
        "entry_id": entry_id,
        "trade_id": f"trade-{entry_id}",
        "order_id": order_id,
        "trade_time": "2026-11-26T10:00:00Z",
        "trade_type": "FILL",
        "price": str(price),
        "size": str(size),
        "commission": "0.01",
        "product_id": "BTC-USD",
        "sequence_timestamp": "2026-11-26T10:00:00.000001Z",
        "liquidity_indicator": "TAKER",
        "size_in_quote": False,
        "user_id": "docs-user",
        "side": side,
        "retail_portfolio_id": "docs-portfolio",
    }


class _CoinbaseLive:
    venue = "coinbase"
    pair = "BTC-USD"
    base = "BTC"

    def __init__(self, home: Path) -> None:
        self.home = home
        self.entry_coid = _coid(self.venue, self.pair)
        self.stop_coid = self.entry_coid + "_stop"
        self.book = _CoinbaseBook(
            post_responses=[
                {
                    "success": True,
                    "success_response": {
                        "order_id": f"order-{self.entry_coid}",
                        "product_id": self.pair,
                        "side": "BUY",
                        "client_order_id": self.entry_coid,
                        "status": "FILLED",
                    },
                },
                {
                    "success": True,
                    "success_response": {
                        "order_id": f"order-{self.stop_coid}",
                        "product_id": self.pair,
                        "side": "SELL",
                        "client_order_id": self.stop_coid,
                    },
                },
            ],
            product=dict(COINBASE_PRODUCT),
        )
        self.qty = Decimal(0)

    def venue_obj(self) -> CoinbaseVenue:
        return CoinbaseVenue(
            COINBASE_KEY,
            COINBASE_SECRET,
            self.book,
            product_id=self.pair,
            now_fn=lambda: 1_700_000_000,
            nonce_fn=lambda: "aa" * 16,
        )

    def enter(self, *, buy_fill_shown: bool = True) -> Decimal:
        """Send the IOC entry (filled at once) and its stop; show its fill at ``FILL_PRICE``."""
        tick(self, ENTRY_BARS, at=T0)
        buy, _stop = (c for c in self.book.calls if c.method == "POST" and c.url.endswith("/orders"))
        self.qty = Decimal(buy.body["order_configuration"]["market_market_ioc"]["base_size"])
        self.book.order_rows = [
            order_record(
                client_order_id=self.entry_coid,
                status="FILLED",
                filled_size=str(self.qty),
                base_size=str(self.qty),
                product_id=self.pair,
            ),
            order_record(
                client_order_id=self.stop_coid,
                status="OPEN",
                filled_size="0",
                base_size=str(self.qty),
                product_id=self.pair,
                side="SELL",
                stop_price="6",
            ),
        ]
        if buy_fill_shown:
            self.book.fill_rows.append(_coinbase_fill("fill-buy-0", f"order-{self.entry_coid}", self.qty, side="BUY"))
        self.book.balances[self.base] = self.qty + EXTERNAL
        return self.qty

    def show_buy_fill(self, fill_id: str, qty: Decimal, price: Decimal) -> None:
        """One more of the entry's fills on the List Fills page."""
        self.book.fill_rows.append(_coinbase_fill(fill_id, f"order-{self.entry_coid}", qty, side="BUY", price=price))

    def drop_fills(self) -> None:
        """Every fill has left the List Fills page."""
        self.book.fill_rows.clear()


# ---- shared ----------------------------------------------------------------------------

FEE = {"kraken": Decimal(40) / Decimal(10_000), "coinbase": Decimal(120) / Decimal(10_000)}


@pytest.fixture(params=["kraken", "coinbase"])
def live(request, home, monkeypatch):
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    cls = {"kraken": _KrakenLive, "coinbase": _CoinbaseLive}[request.param]
    write_grant(home, venue=cls.venue, pair=cls.pair)
    _arm(home, venue=cls.venue, pair=cls.pair)
    return cls(home)


def tick(live, bars: list[Candle], *, at: int) -> None:
    rc = run.tick(
        venue=live.venue, venue_obj=live.venue_obj(), reader=lambda *_: bars, home=live.home, clock=lambda: at
    )
    assert rc == 0


def _identity(live) -> OwnershipIdentity:
    return OwnershipIdentity(pack_id=PACK, venue=live.venue, pair=live.pair, mode="live")


def _state(live) -> dict:
    states = daily_loss.read_states(live.home, live.venue)
    assert states is not None
    return states[daily_loss.arm_key(_identity(live))]


def _equity_holding(live, close: Decimal) -> Decimal:
    """Starting cash, less the entry's cost at its fill price and taker fee, plus the position at ``close``."""
    return STARTING_CASH - live.qty * FILL_PRICE * (1 + FEE[live.venue]) + live.qty * close


# ---- the adapters name the entry behind a buy fill -----------------------------------------


def test_a_live_entrys_buy_fill_names_the_entry_coid(live):
    live.enter()

    fills = live.venue_obj().snapshot().recent_fills
    [buy] = [f for f in fills if f.side == "buy"]
    assert buy.order_coid == live.entry_coid
    assert buy.order_unknown is False
    assert buy.qty == live.qty
    assert buy.price == FILL_PRICE


def test_kraken_buys_without_a_client_order_name_nothing_and_are_never_unknown(home):
    book = _KrakenBook(balances={"USD": "1"})
    book.closed_rows["OMANUAL-11111-111111"] = order_info(vol="1", vol_exec="1", status="closed", pair="SUIUSD")
    book.closed_rows["OENTRY-22222-222222"] = order_info(
        vol="2", vol_exec="2", status="closed", pair="SUIUSD", cl_ord_id="entry-coid"
    )
    book.trades = {
        "T-MANUAL": _kraken_trade("OMANUAL-11111-111111", Decimal(1), side="buy"),
        "T-ENTRY": _kraken_trade("OENTRY-22222-222222", Decimal(2), side="buy"),
        "T-GONE": _kraken_trade("OGONE-33333-333333", Decimal(1), side="buy"),
        "T-NOORDER": _kraken_trade("", Decimal(1), side="buy"),
    }
    venue = KrakenVenue(KRAKEN_KEY, KRAKEN_SECRET, book, now_ms=lambda: 1, min_interval_ms=0, home=home)

    fills = {f.id: (f.order_coid, f.order_unknown) for f in venue.snapshot().recent_fills}

    assert fills == {
        "T-MANUAL": (None, False),  # a person's own buy carries no cl_ord_id
        "T-ENTRY": ("entry-coid", False),
        "T-GONE": (None, False),  # Query Orders does not show the order
        "T-NOORDER": (None, False),  # the trade names no order
    }
    [query] = [c for c in book.calls if c.url.endswith("/QueryOrders")]
    assert sorted(query.form["txid"].split(",")) == [
        "OENTRY-22222-222222",
        "OGONE-33333-333333",
        "OMANUAL-11111-111111",
    ]


def test_kraken_reads_buy_and_sell_orders_together_and_once_per_adapter(home):
    book = _KrakenBook(balances={"USD": "1"})
    book.closed_rows[ENTRY_TXID] = order_info(vol="2", vol_exec="2", status="closed", pair="SUIUSD", cl_ord_id="c1")
    book.closed_rows[STOP_TXID] = order_info(
        vol="2", vol_exec="2", status="closed", pair="SUIUSD", side="sell", ordertype="stop-loss", refid=ENTRY_TXID
    )
    book.trades = {
        "T-BUY": _kraken_trade(ENTRY_TXID, Decimal(2), side="buy"),
        "T-STOP": _kraken_trade(STOP_TXID, Decimal(2), side="sell"),
    }
    venue = KrakenVenue(KRAKEN_KEY, KRAKEN_SECRET, book, now_ms=lambda: 1, min_interval_ms=0, home=home)

    fills = {f.id: f.order_coid for f in venue.snapshot().recent_fills}
    venue.snapshot()

    assert fills == {"T-BUY": "c1", "T-STOP": "c1"}
    queries = [c.form["txid"] for c in book.calls if c.url.endswith("/QueryOrders")]
    assert [sorted(q.split(",")) for q in queries] == [sorted([ENTRY_TXID, STOP_TXID])]


def test_coinbase_buys_without_a_client_order_name_nothing_and_are_never_unknown():
    book = _CoinbaseBook(product=dict(COINBASE_PRODUCT))
    book.order_rows = [
        order_record(client_order_id="", status="FILLED", filled_size="1", side="BUY"),
        order_record(client_order_id="entry-coid", status="FILLED", filled_size="2", side="BUY"),
    ]
    book.order_rows[0]["order_id"] = "order-manual"
    book.fill_rows = [
        _coinbase_fill("f-manual", "order-manual", Decimal(1), side="BUY"),
        _coinbase_fill("f-entry", "order-entry-coid", Decimal(2), side="BUY"),
        _coinbase_fill("f-unshown", "order-not-in-history", Decimal(1), side="BUY"),
    ]
    venue = CoinbaseVenue(COINBASE_KEY, COINBASE_SECRET, book, now_fn=lambda: 1, nonce_fn=lambda: "aa" * 16)

    fills = {f.id: (f.order_coid, f.order_unknown) for f in venue.snapshot().recent_fills}

    assert fills == {
        "f-manual": (None, False),  # the order record has no client order id
        "f-entry": ("entry-coid", False),
        "f-unshown": (None, False),  # the bounded lookup does not show the order
    }
    lookups = [c.url for c in book.calls if "orders/historical/batch?order_ids=" in c.url]
    assert len(lookups) == 1  # buys' orders are read in the same lookup


# ---- the daily-loss gate prices a live entry ----------------------------------------------


def test_a_live_arm_holding_its_entry_has_computable_equity(live):
    qty = live.enter()

    tick(live, _bars("13"), at=T0 + 3_600)

    state = _state(live)
    assert state.get("unavailable") is None
    assert Decimal(state["equity"]) == _equity_holding(live, Decimal(13))
    assert project_ownership(live.home, _identity(live)).attributable_qty == qty
    assert list(map(Decimal, state["cash_flows"].values())) == [-(qty * FILL_PRICE * (1 + FEE[live.venue]))]


def test_a_live_loss_past_the_limit_holds_entries_with_daily_loss_limit(live):
    live.enter()

    tick(live, _bars("12.5"), at=T0 + 3_600)  # holds; equity marked at 12.5
    tick(live, _bars("12.5", "11"), at=T0 + 7_200)  # a fall worth more than 1% of starting cash

    state = _state(live)
    assert Decimal(state["day_low"]) == _equity_holding(live, Decimal(11))
    assert Decimal(state["day_open"]) - Decimal(state["day_low"]) >= STARTING_CASH * LIMIT_PCT / 100
    armed = ArmedPack(
        pack_path="",
        pack_sha256="0" * 64,
        pack_id=PACK,
        pack_version="1.0.0",
        venue=live.venue,
        pair=live.pair,
        cap=Decimal(100),
        stop=Decimal(5),
        mode="live",
        starting_cash=STARTING_CASH,
        requires_license=False,
        armed_at_ts=1,
        daily_loss_limit_pct=LIMIT_PCT,
    )
    view = daily_loss.project(live.home, armed, now=T0 + 7_200)
    assert (view["code"], view["reason"]) == ("daily_loss_limit", None)


def test_a_live_entry_no_fill_names_still_fails_closed(live):
    live.enter(buy_fill_shown=False)

    tick(live, _bars("13"), at=T0 + 3_600)

    state = _state(live)
    assert (state["equity"], state["unavailable"]) == (None, "entry_fill_unlinked")


# ---- a live entry is priced only from fills covering all of it ---------------------------


CHEAP, DEAR = Decimal(12), Decimal(13)


def _loss_view(live, *, now: int) -> dict:
    armed = ArmedPack(
        pack_path="",
        pack_sha256="0" * 64,
        pack_id=PACK,
        pack_version="1.0.0",
        venue=live.venue,
        pair=live.pair,
        cap=Decimal(100),
        stop=Decimal(5),
        mode="live",
        starting_cash=STARTING_CASH,
        requires_license=False,
        armed_at_ts=1,
        daily_loss_limit_pct=LIMIT_PCT,
    )
    return daily_loss.project(live.home, armed, now=now)


def test_a_live_entry_whose_shown_fills_cover_only_part_of_it_is_priced_once_all_are_shown(live):
    qty = live.enter(buy_fill_shown=False)
    cheap_qty = (qty * Decimal("0.4")).quantize(Decimal("0.00000001"))
    dear_qty = qty - cheap_qty
    assert 0 < cheap_qty < qty

    # Only the cheaper fill is shown: the dearer one has already left the
    # venue's recent window. It names the entry, but covers only part of it.
    live.show_buy_fill("fill-buy-cheap", cheap_qty, CHEAP)
    [shown] = [f for f in live.venue_obj().snapshot().recent_fills if f.side == "buy"]
    assert (shown.order_coid, shown.qty) == (live.entry_coid, cheap_qty)

    tick(live, _bars("13"), at=T0 + 3_600)

    state = _state(live)
    assert (state["equity"], state.get("unavailable")) == (None, "entry_fill_unlinked")
    assert daily_loss.cached_cash_flows(state) == {}  # nothing priced from the part, so nothing cached
    view = _loss_view(live, now=T0 + 3_600)
    assert (view["code"], view["reason"]) == ("loss_limit_unavailable", "entry_fill_unlinked")

    # The venue shows the rest: the entry is priced at all of its fills.
    live.show_buy_fill("fill-buy-dear", dear_qty, DEAR)
    tick(live, _bars("13", "13"), at=T0 + 7_200)

    cost = (cheap_qty * CHEAP + dear_qty * DEAR) * (1 + FEE[live.venue])
    state = _state(live)
    assert state.get("unavailable") is None
    assert list(map(Decimal, state["cash_flows"].values())) == [-cost]
    assert Decimal(state["equity"]) == STARTING_CASH - cost + qty * Decimal(13)
    assert cost > qty * CHEAP * (1 + FEE[live.venue])  # not the cheaper fill's price for all of it

    # Once priced whole, the entry keeps that cost after its fills leave the window.
    live.drop_fills()
    tick(live, _bars("13", "13", "13"), at=T0 + 10_800)

    state = _state(live)
    assert state.get("unavailable") is None
    assert list(map(Decimal, state["cash_flows"].values())) == [-cost]
    assert Decimal(state["equity"]) == STARTING_CASH - cost + qty * Decimal(13)
