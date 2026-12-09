"""A live buy journaled in two records is priced only from fills covering both.

``run._account_intent`` journals what a live entry executed each time
``order_outcome`` reports more of it, so an entry seen ``partial``, then
``filled``, is two records under one coid (``resolved_coid``), each with the
quantity newly executed. The daily-loss gate (M28.31) prices a live buy only
from venue fills that name its coid and cover its whole quantity (M46.F4).
That coverage spans every record of the coid together:

* Two records of 0.10 with 0.10 of fills naming the coid are not priced at
  all, let alone as 0.20, and nothing of them is cached. Equity is
  ``entry_fill_unlinked``, also after the state is saved and read back, and
  an arm with a limit holds its entries (``loss_limit_unavailable``).
* Once the venue shows fills covering both, their total is priced once and
  cached across the two records, so the same total is read back after the
  fills leave the venue's window. A record cached before (priced alone when
  it was the only one, or by an earlier build) is part of that total, never
  added to it.
* A one-record buy, and a sell, are priced as before.

Fixture journals (written in the shape ``run._account_intent`` and the tick
write) and fake fills, plus one end-to-end case on a fake Kraken transport
with the release gate patched in-process (``live_capable_release``). No
network, no keyring, an isolated ``KRELLBOT_HOME``; ``PAPER_ONLY_RELEASE``
stays True in source.
"""

from __future__ import annotations

import json
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

from fakes.fake_kraken import FakeKrakenTransport, order_info
from fakes.live_grant import write_grant

from krellbot import journal as kb_journal
from krellbot import run
from krellbot.config import ArmedPack, Config, save_config
from krellbot.pack.model import Candle
from krellbot.run import daily_loss
from krellbot.run.reconcile import OwnershipIdentity, project_ownership
from krellbot.venues.base import Fill
from krellbot.venues.kraken import KrakenVenue, coid_userref

PACK = "split-entry"
VENUE = "kraken"
PAIR = "SUIUSD"
BASE = "SUI"
H = 3_600_000
ENTRY_BAR = 2 * H
DAY0 = 1_700_006_400  # 00:00 UTC
T0 = DAY0 + 3_600
STARTING_CASH = Decimal(100)
LIMIT_PCT = Decimal(1)
FEE_BPS = run._fee_bps_for_venue(VENUE)
FEE = Decimal(FEE_BPS) / Decimal(10_000)
CLOSE = Decimal(13)
PART = Decimal("0.10")
CHEAP, DEAR = Decimal(12), Decimal(13)
IDENTITY = OwnershipIdentity(pack_id=PACK, venue=VENUE, pair=PAIR, mode="live")
COID = run.coid_for(pack_id=PACK, pack_version="1.0.0", venue=VENUE, pair=PAIR, bar_ts=ENTRY_BAR, intent="entry")
EXIT_COID = run.coid_for(pack_id=PACK, pack_version="1.0.0", venue=VENUE, pair=PAIR, bar_ts=4 * H, intent="exit")


def _candle(ts_ms: int, close: str | Decimal) -> Candle:
    c = Decimal(close)
    return Candle(ts_ms=ts_ms, open=c, high=c + 1, low=c - 1, close=c, volume=Decimal(100))


CANDLES = [_candle(3 * H, CLOSE)]


# ---- fixture journal, fills and the gate's pass ------------------------------------------


def _reconciled(*, ts: int, coid: str = COID, entry: Decimal = Decimal(0), exit_: Decimal = Decimal(0)) -> None:
    """One record ``run._account_intent`` journals: what executed under ``coid`` since its last record."""
    detail: dict = {
        "pair": PAIR,
        "mode": "live",
        "reason": run.RECONCILED_REASON,
        "resolved_coid": coid,
        "entry_qty": str(entry),
        "exit_qty": str(exit_),
        "stop_qty": "0",
    }
    if entry:
        detail["entry_coid"] = coid  # an entry coid owns its protective stop's later fill
    kb_journal.append({"ts": ts, "kind": "tick", "venue": VENUE, "pack": PACK, "bar_ts": ENTRY_BAR, "detail": detail})


def _buy(fill_id: str, qty: Decimal, price: Decimal) -> Fill:
    """A buy fill of the entry's order: the live adapters name it by the entry's coid (``order_coid``)."""
    return Fill(id=fill_id, coid=f"O-{fill_id}", pair=PAIR, side="buy", qty=qty, price=price, ts_ms=1, order_coid=COID)


def _pass(home: Path, fills: list[Fill], *, now: int) -> daily_loss.Measure:
    """One tick's daily-loss pass: read the saved state, measure, observe and save it, as ``run.tick`` does."""
    states = daily_loss.read_states(home, VENUE)
    assert states is not None
    key = daily_loss.arm_key(IDENTITY)
    previous = states.get(key)
    measured = daily_loss.measure(
        home,
        IDENTITY,
        ownership=project_ownership(home, IDENTITY),
        starting_cash=STARTING_CASH,
        fills=fills,
        candles=CANDLES,
        cached=daily_loss.cached_cash_flows(previous),
        fee_bps=FEE_BPS,
        hold_coid=lambda fill_id: run._unlinked_sell_coid(IDENTITY, fill_id),
    )
    daily_loss.write_states(home, VENUE, {**states, key: daily_loss.observe(previous, measured, now=now)})
    return measured


def _state(home: Path) -> dict:
    states = daily_loss.read_states(home, VENUE)
    assert states is not None
    return states[daily_loss.arm_key(IDENTITY)]


def _cached(home: Path) -> dict[str, Decimal]:
    """The saved state's cached net cash, by record digest."""
    return {key: Decimal(value) for key, value in daily_loss.cached_cash_flows(_state(home)).items()}


def _keys(home: Path) -> list[str]:
    """The identity's attributed records' digests, in journal order."""
    return [key for key, _record in daily_loss.attributed_records(home, IDENTITY)]


def _armed() -> ArmedPack:
    return ArmedPack(
        pack_path="",
        pack_sha256="0" * 64,
        pack_id=PACK,
        pack_version="1.0.0",
        venue=VENUE,
        pair=PAIR,
        cap=Decimal(100),
        stop=Decimal(5),
        mode="live",
        starting_cash=STARTING_CASH,
        requires_license=False,
        armed_at_ts=1,
        daily_loss_limit_pct=LIMIT_PCT,
    )


def _cost(*fills: tuple[Decimal, Decimal]) -> Decimal:
    """What buying at ``(qty, price)`` fills costs, with the venue's taker fee."""
    return sum((qty * price for qty, price in fills), Decimal(0)) * (1 + FEE)


# ---- two records, fills covering one of them ---------------------------------------------


def test_two_records_of_one_buy_are_not_priced_from_fills_covering_one(home):
    _reconciled(ts=T0, entry=PART)  # seen partial
    _reconciled(ts=T0 + 60, entry=PART)  # then filled: the rest
    assert project_ownership(home, IDENTITY).attributable_qty == 2 * PART

    # The venue shows 0.10 of the entry's fills: each record alone looks covered.
    measured = _pass(home, [_buy("T-1", PART, CHEAP)], now=T0)

    assert (measured.equity, measured.reason) == (None, "entry_fill_unlinked")  # not 0.20 at the one fill's price
    assert measured.priced == {}
    state = _state(home)
    assert (state["equity"], state["unavailable"]) == (None, "entry_fill_unlinked")
    assert daily_loss.cached_cash_flows(state) == {}  # nothing of either record cached


def test_a_reloaded_state_still_neither_prices_nor_caches_the_split_buy(home):
    _reconciled(ts=T0, entry=PART)
    _reconciled(ts=T0 + 60, entry=PART)
    shown = [_buy("T-1", PART, CHEAP)]
    _pass(home, shown, now=T0)

    # The next tick reads the saved state back and measures again.
    measured = _pass(home, shown, now=T0 + 3_600)

    assert (measured.equity, measured.reason) == (None, "entry_fill_unlinked")
    assert measured.priced == {}
    assert _cached(home) == {}
    view = daily_loss.project(home, _armed(), now=T0 + 3_600)
    assert (view["code"], view["reason"], view["equity"]) == ("loss_limit_unavailable", "entry_fill_unlinked", None)


# ---- fills covering both records -----------------------------------------------------------


def test_fills_covering_both_records_price_their_total_once_and_the_cache_keeps_it(home):
    _reconciled(ts=T0, entry=PART)
    _reconciled(ts=T0 + 60, entry=PART)
    _pass(home, [_buy("T-1", PART, CHEAP)], now=T0)  # one of the entry's fills: not priced
    assert _cached(home) == {}

    # The venue shows the rest of the entry's fills.
    measured = _pass(home, [_buy("T-1", PART, CHEAP), _buy("T-2", PART, DEAR)], now=T0 + 3_600)

    cost = _cost((PART, CHEAP), (PART, DEAR))
    assert cost == Decimal("2.51")
    assert measured.reason is None
    assert measured.equity == STARTING_CASH - cost + 2 * PART * CLOSE == Decimal("100.09")
    flows = _cached(home)
    assert sorted(flows) == sorted(_keys(home))  # both records cached together
    assert sum(flows.values()) == -cost  # the entry's cost, once

    # Its fills leave the venue's window: the reloaded cache alone gives the same total, not twice it.
    measured = _pass(home, [], now=T0 + 7_200)

    assert (measured.equity, measured.reason, measured.priced) == (Decimal("100.09"), None, {})
    assert _cached(home) == flows
    view = daily_loss.project(home, _armed(), now=T0 + 7_200)
    assert (view["code"], view["reason"], view["equity"]) == (None, None, "100.09")


def test_a_buy_whose_two_records_are_covered_from_the_start_is_priced_once(home):
    _reconciled(ts=T0, entry=PART)
    _reconciled(ts=T0 + 60, entry=PART)

    measured = _pass(home, [_buy("T-1", PART, CHEAP), _buy("T-2", PART, DEAR)], now=T0)

    cost = _cost((PART, CHEAP), (PART, DEAR))
    assert (measured.equity, measured.reason) == (STARTING_CASH - cost + 2 * PART * CLOSE, None)
    assert sum(_cached(home).values()) == -cost
    assert _pass(home, [], now=T0 + 3_600).equity == STARTING_CASH - cost + 2 * PART * CLOSE


# ---- a record cached before is part of its buy's total -------------------------------------


def test_a_record_priced_before_its_buy_grew_is_part_of_the_total_never_added_to_it(home):
    # Seen partial: the one record is priced alone from the fill that covers it.
    _reconciled(ts=T0, entry=PART)
    assert _pass(home, [_buy("T-1", PART, CHEAP)], now=T0).equity == STARTING_CASH - _cost((PART, CHEAP)) + PART * CLOSE
    [first] = _keys(home)
    assert _cached(home) == {first: -_cost((PART, CHEAP))}

    # Then filled. The first fill has left the venue's window: the 0.10 shown
    # does not cover both records, cached or not, so nothing more is priced.
    _reconciled(ts=T0 + 3_600, entry=PART)
    measured = _pass(home, [_buy("T-2", PART, DEAR)], now=T0 + 3_600)
    assert (measured.equity, measured.reason, measured.priced) == (None, "entry_fill_unlinked", {})
    assert _cached(home) == {first: -_cost((PART, CHEAP))}

    # Both fills shown: the entry's total is priced once; the first record's value is part of it.
    measured = _pass(home, [_buy("T-1", PART, CHEAP), _buy("T-2", PART, DEAR)], now=T0 + 7_200)
    cost = _cost((PART, CHEAP), (PART, DEAR))
    assert measured.equity == STARTING_CASH - cost + 2 * PART * CLOSE
    flows = _cached(home)
    assert flows[first] == -_cost((PART, CHEAP))  # a cached value never changes
    assert sum(flows.values()) == -cost

    assert _pass(home, [], now=T0 + 10_800).equity == STARTING_CASH - cost + 2 * PART * CLOSE


def test_a_value_an_earlier_build_cached_for_one_record_is_not_added_again(home):
    rest = Decimal("0.15")
    _reconciled(ts=T0, entry=PART)
    _reconciled(ts=T0 + 60, entry=rest)
    first, _second = _keys(home)
    # An earlier build priced each record alone: the 0.10 record from a 0.10
    # fill of the rest (the only one shown then), the 0.15 record not at all.
    earlier = -_cost((PART, DEAR))
    daily_loss.write_states(home, VENUE, {daily_loss.arm_key(IDENTITY): {"cash_flows": {first: str(earlier)}}})

    measured = _pass(home, [_buy("T-1", PART, CHEAP), _buy("T-2", rest, DEAR)], now=T0)

    cost = _cost((PART, CHEAP), (rest, DEAR))
    assert measured.equity == STARTING_CASH - cost + (PART + rest) * CLOSE  # the fills' cost, once
    flows = _cached(home)
    assert flows[first] == earlier
    assert sum(flows.values()) == -cost
    assert _pass(home, [], now=T0 + 3_600).equity == STARTING_CASH - cost + (PART + rest) * CLOSE


def test_a_buy_is_cached_whole_or_not_at_all_when_one_of_its_records_holds_an_unpriced_sell(home):
    # A second record of the same buy that also journals a sell, in the shape
    # of the tick's own record of a bar whose stop filled before its entry
    # bought: the buy named by entry_coid, the stop fill by id.
    _reconciled(ts=T0, entry=PART)
    stopped = Decimal("0.05")
    kb_journal.append(
        {
            "ts": T0 + 60,
            "kind": "tick",
            "venue": VENUE,
            "pack": PACK,
            "bar_ts": 3 * H,
            "detail": {
                "pair": PAIR,
                "mode": "live",
                "reason": "entry",
                "entry_qty": str(PART),
                "exit_qty": "0",
                "stop_qty": str(stopped),
                "stop_fill_ids": ["S-1"],
                "entry_coid": COID,
            },
        }
    )
    buys = [_buy("T-1", PART, CHEAP), _buy("T-2", PART, DEAR)]

    # The entry's fills cover both records, but the stop fill is not shown.
    measured = _pass(home, buys, now=T0)
    assert (measured.equity, measured.reason, measured.priced) == (None, "fill_price_unknown", {})
    assert _cached(home) == {}

    stop_fill = Fill(id="S-1", coid="O-S-1", pair=PAIR, side="sell", qty=stopped, price=Decimal(11), ts_ms=2)
    measured = _pass(home, [*buys, stop_fill], now=T0 + 3_600)
    cash = -_cost((PART, CHEAP), (PART, DEAR)) + stopped * Decimal(11) * (1 - FEE)
    assert measured.equity == STARTING_CASH + cash + (2 * PART - stopped) * CLOSE
    assert sorted(_cached(home)) == sorted(_keys(home))
    assert sum(_cached(home).values()) == cash
    assert _pass(home, [], now=T0 + 7_200).equity == STARTING_CASH + cash + (2 * PART - stopped) * CLOSE


# ---- a one-record buy and a sell, as before --------------------------------------------------


def test_a_one_record_buy_and_a_sell_are_priced_as_before(home):
    qty = 2 * PART
    _reconciled(ts=T0, entry=qty)
    _reconciled(ts=T0 + 60, coid=EXIT_COID, exit_=qty)
    exit_fill = Fill(
        id="T-3", coid="O-T-3", pair=PAIR, side="sell", qty=qty, price=Decimal(14), ts_ms=3, order_coid=EXIT_COID
    )

    measured = _pass(home, [_buy("T-1", PART, CHEAP), _buy("T-2", PART, DEAR), exit_fill], now=T0)

    # Each record's net cash, priced as before: its quantity at its fills' volume-weighted price.
    entry, sale = _keys(home)
    buy_cash = -(qty * (PART * CHEAP + PART * DEAR) / (2 * PART) * (1 + FEE))
    sell_cash = qty * (qty * Decimal(14)) / qty * (1 - FEE)
    assert measured.priced == {entry: str(buy_cash), sale: str(sell_cash)}
    assert (buy_cash, sell_cash) == (Decimal("-2.51"), Decimal("2.7888"))
    assert measured.equity == STARTING_CASH + buy_cash + sell_cash
    assert _pass(home, [], now=T0 + 3_600).equity == STARTING_CASH + buy_cash + sell_cash


# ---- end to end: Kraken reports the entry partial, then filled -------------------------------

ENTRY_TXID = "OENTRY-AAAAA-BBBBBB"
STOP_TXID = "OSTOP-CCCCC-DDDDDD"
EXTERNAL = Decimal(100)
ENTRY_BARS = [_candle(0, "10"), _candle(H, "10"), _candle(ENTRY_BAR, "12")]


def _bars(*closes: str) -> list[Candle]:
    return [*ENTRY_BARS, *(_candle((3 + i) * H, close) for i, close in enumerate(closes))]


class _Kraken(FakeKrakenTransport):
    """Kraken whose order lists, Query Orders and trade history come from state."""

    def __init__(self) -> None:
        super().__init__(
            responses=[{"error": [], "result": {"descr": {"order": "buy SUIUSD @ market"}, "txid": [ENTRY_TXID]}}],
            asset_pairs={PAIR: {"ordermin": "0.01", "costmin": "0.5", "lot_decimals": 5, "pair_decimals": 4}},
            balances={"USD": "100"},
        )
        self.open_rows: dict[str, dict] = {}
        self.closed_rows: dict[str, dict] = {}
        self.trades: dict[str, dict] = {}

    def post(self, url: str, form: dict[str, str], headers: dict[str, str]) -> dict:
        endpoint = url.rsplit("/", 1)[-1]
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

    def entry(self, *, executed: Decimal, of: Decimal, status: str) -> dict:
        """Kraken's own record of the entry order: ``executed`` of ``of`` (``vol_exec``)."""
        return order_info(
            vol=str(of),
            vol_exec=str(executed),
            status=status,
            pair=PAIR,
            cl_ord_id=COID,
            userref=coid_userref(COID),
        )

    def trade(self, qty: Decimal, price: Decimal) -> dict:
        """One documented TradesHistory row of the entry's order (``ordertxid``)."""
        return {
            "ordertxid": ENTRY_TXID,
            "postxid": "TKH2SE-M7IF5-CFI7LT",
            "pair": PAIR,
            "time": 1_700_000_100.25,
            "type": "buy",
            "ordertype": "market",
            "price": str(price),
            "cost": str(qty * price),
            "fee": "0.01",
            "vol": str(qty),
            "margin": "0.00000",
            "misc": "",
            "trade_id": 4_242,
            "maker": False,
        }


def _arm_live(home: Path) -> None:
    pack = {
        "schema_version": 1,
        "id": PACK,
        "version": "1.0.0",
        "label": "Split entry",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 50}},
        "markets": [{"venue": VENUE, "pair": PAIR}],
    }
    pack_path = home / f"{PACK}.json"
    pack_path.write_text(json.dumps(pack), encoding="utf-8")
    armed = _armed()
    armed.pack_path = str(pack_path)
    save_config(home, Config(armed=[armed]))


def _tick(home: Path, kraken: _Kraken, bars: list[Candle], *, at: int) -> None:
    venue = KrakenVenue(
        "FAKE_KEY_FOR_KRAKEN_TESTS",
        "kQH5HW/8p1uGOVjbgWA7FunAmGO8lsSUXNsu3eow76sz84Q18fWxnyRzBHCd3pd5nE9qa99HAZtuZuj6F1huXg==",
        kraken,
        now_ms=lambda: 1_700_000_000_000,
        min_interval_ms=0,
        home=home,
    )
    assert run.tick(venue=VENUE, venue_obj=venue, reader=lambda *_: bars, home=home, clock=lambda: at) == 0


def _reconciled_entry_qtys(home: Path) -> list[Decimal]:
    return [
        Decimal(r["detail"]["entry_qty"])
        for r in kb_journal.read_records_lenient(home)
        if r.get("kind") == "tick" and (r.get("detail") or {}).get("resolved_coid") == COID
    ]


def test_a_kraken_entry_seen_partial_then_filled_is_priced_once_fills_cover_both(
    home, monkeypatch, live_capable_release
):
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    write_grant(home, venue=VENUE, pair=PAIR)
    _arm_live(home)
    kraken = _Kraken()

    _tick(home, kraken, ENTRY_BARS, at=T0)  # the entry is sent; Kraken's acknowledgement executes nothing
    [add] = [c for c in kraken.calls if c.url.endswith("/AddOrder")]
    qty = Decimal(add.form["volume"])
    first = (qty / 2).quantize(Decimal("0.00001"), rounding=ROUND_DOWN)
    rest = qty - first
    assert 0 < first <= rest

    # Kraken's record shows part executed with the order still open, and its trade.
    kraken.open_rows[ENTRY_TXID] = kraken.entry(executed=first, of=qty, status="open")
    kraken.trades["T-FIRST"] = kraken.trade(first, CHEAP)
    kraken.balances[BASE] = str(first + EXTERNAL)
    _tick(home, kraken, ENTRY_BARS, at=T0 + 60)  # the same bar: order_outcome reads it partial
    assert _reconciled_entry_qtys(home) == [first]

    # Then filled, its stop resting. The first trade has left the recent
    # window; the one listed is the rest's, and alone it covers either record.
    del kraken.open_rows[ENTRY_TXID]
    kraken.closed_rows[ENTRY_TXID] = kraken.entry(executed=qty, of=qty, status="closed")
    kraken.open_rows[STOP_TXID] = order_info(
        vol=str(qty),
        vol_exec="0",
        status="open",
        pair=PAIR,
        side="sell",
        ordertype="stop-loss",
        refid=ENTRY_TXID,
        stopprice="6.0000",
    )
    kraken.trades = {"T-REST": kraken.trade(rest, DEAR)}
    kraken.balances[BASE] = str(qty + EXTERNAL)
    _tick(home, kraken, _bars("13"), at=T0 + 3_600)

    assert _reconciled_entry_qtys(home) == [first, rest]  # two records under one coid
    assert project_ownership(home, IDENTITY).attributable_qty == qty
    state = _state(home)
    assert (state["equity"], state["unavailable"]) == (None, "entry_fill_unlinked")
    assert daily_loss.cached_cash_flows(state) == {}

    # Kraken lists both trades: the entry is priced at both, once.
    kraken.trades = {"T-FIRST": kraken.trade(first, CHEAP), "T-REST": kraken.trade(rest, DEAR)}
    _tick(home, kraken, _bars("13", "13"), at=T0 + 7_200)

    cost = _cost((first, CHEAP), (rest, DEAR))
    state = _state(home)
    assert state.get("unavailable") is None
    assert Decimal(state["equity"]) == STARTING_CASH - cost + qty * CLOSE
    assert sum(_cached(home).values()) == -cost

    # Both trades leave the window: the cache keeps the same total.
    kraken.trades = {}
    _tick(home, kraken, _bars("13", "13", "13"), at=T0 + 10_800)

    state = _state(home)
    assert state.get("unavailable") is None
    assert Decimal(state["equity"]) == STARTING_CASH - cost + qty * CLOSE
    assert sum(_cached(home).values()) == -cost
