"""Offline venue evidence, with no fee estimates or duplicate execution debits."""

import json
from decimal import Decimal
from types import SimpleNamespace

import pytest
import test_kraken_stop_fill_attribution_uses_asset_pair_key as attribution
import test_live_missing_stop_is_replaced_not_sold as repair

from krellbot import journal, run
from krellbot.storage.database import OperationalStore
from krellbot.storage.outbox import Outbox
from krellbot.venues.coinbase import _parse_coinbase_fills
from krellbot.venues.kraken import _parse_recent_trades

live = repair.live


@pytest.mark.parametrize("fee", ["0", "0.000000000000000000123", None, "NaN", "bad"])
def test_reported_fee_is_decimal_or_unknown(fee):
    trade = {"price": "12.340", "vol": "0.023", "time": "1"}
    row = {"price": "12.340", "size": "0.023"}
    if fee is not None:
        trade.update(fee=fee, fee_asset="EUR")
        row.update(commission=fee, commission_currency="EUR")
    [kraken] = _parse_recent_trades({"result": {"trades": {"one": trade}}})
    [(coinbase, _)] = _parse_coinbase_fills({"fills": [row]})
    for fill in (kraken, coinbase):
        assert fill.price == Decimal("12.340")
        assert fill.qty == Decimal("0.023")
        assert fill.fee == (Decimal(fee) if fee in ("0", "0.000000000000000000123") else None)
        assert fill.fee_asset == ("EUR" if fee is not None else None)


def _records(home):
    return [r["detail"] for r in journal.read_records_lenient(home) if r["kind"] == "live_fill"]


def test_stop_observed_on_two_ticks_and_a_restart_is_recorded_once(live):
    assert repair._tick(live, repair._bars("13")) == 0
    live.execute_stop()
    assert repair._tick(live, repair._bars("13", "14")) == 0
    assert repair._tick(live, repair._bars("13", "14", "15")) == 0
    [record] = _records(live.home)
    assert record["intent"] == "stop"
    assert record["fill_id"] == live.make_venue().snapshot().recent_fills[0].id
    assert Decimal(record["qty"]) == live.qty
    assert repair._owned(live) == 0


def test_delayed_split_execution_and_close_use_only_matching_durable_orders(home):
    outbox = Outbox(OperationalStore(home / "ops.sqlite"))
    fills = []
    for coid, kind, side in (
        ("purchase", "entry", "buy"),
        ("sale", "exit", "sell"),
        ("close", "exit", "sell"),
        ("paper", "entry", "buy"),
    ):
        body = json.dumps({"kind": kind, "pair": "BTC-USD", "pack_id": "strategy", "bar_ts": 12})
        outbox.dispatch(coid, body, lambda *_: None, mode="paper" if coid == "paper" else "live", venue="coinbase")
        fills.append(_fill(coid, side))
    journal.append(
        {
            "ts": 123,
            "kind": "tick",
            "venue": "coinbase",
            "pack": "strategy",
            "bar_ts": 12,
            "detail": {"mode": "live", "close_coid": "close"},
        }
    )
    assert not _records(home)
    fills.extend(
        [
            fills[0],
            _fill("purchase", "buy", "second"),
            _fill("purchase", "sell"),
            _fill("manual", "buy"),
            _fill("purchase", "buy", "wrong", "ETH-USD"),
        ]
    )
    for snapshot in (fills[:1], fills, fills[::-1]):
        run._resolve_obligations(
            home,
            venue="coinbase",
            venue_obj=object(),
            snap=SimpleNamespace(recent_fills=snapshot),
            journal=journal.append,
            now=124,
            mode="live",
        )
    rows = _records(home)
    assert sorted((r["intent"], r["fill_id"]) for r in rows) == [
        ("close", "one"),
        ("entry", "one"),
        ("entry", "second"),
        ("exit", "one"),
        ("stop", "one"),
    ]
    for row in rows:
        assert (row["qty"], row["price"], row["fee"], row["fee_asset"]) == ("0.05", "12.340", "0.0001", None)


def _fill(coid, side, identity="one", pair="BTC-USD"):
    from krellbot.venues.base import Fill

    return Fill(
        identity, coid, pair, side, Decimal("0.05"), Decimal("12.340"), 1000, order_coid=coid, fee=Decimal("0.0001")
    )


@pytest.mark.parametrize(("venue", "fee"), [("kraken", "0.12000"), ("coinbase", "0.06")])
def test_snapshot_keeps_the_exact_venue_fee_after_linking(home, venue, fee):
    from test_live_snapshot_never_reads_a_partial_reply_as_empty import ACCOUNTS

    [fill] = ACCOUNTS[venue]().adapter(home).snapshot().recent_fills
    assert fill.order_coid
    assert str(fill.fee) == fee
    assert fill.fee_asset is None


@pytest.mark.parametrize("bad", [None, {"unexpected": "id"}, [], False])
def test_coinbase_does_not_invent_an_execution_id(bad):
    [(fill, _)] = _parse_coinbase_fills({"fills": [{"entry_id": bad, "price": "1", "size": "2"}]})
    assert not fill.id


def test_interrupted_close_respects_read_only_then_recovers_without_a_close_tick(home):
    body = json.dumps({"kind": "exit", "pair": "BTC-USD", "pack_id": "strategy", "bar_ts": 12, "operator_close": True})
    Outbox(OperationalStore(home / "ops.sqlite")).dispatch("sold", body, lambda *_: None, mode="live", venue="coinbase")
    snap = SimpleNamespace(recent_fills=[_fill("sold", "sell")])
    for guarded in (True, False):
        run._resolve_obligations(
            home,
            venue="coinbase",
            venue_obj=object(),
            snap=snap,
            journal=journal.append,
            now=124,
            mode="live",
            paper_intents_only=guarded,
        )
        if guarded:
            assert not journal.read_records_lenient(home)
    [row] = _records(home)
    assert row["intent"] == "close"


arm = attribution.arm


def test_journaling_never_uses_up_a_failed_market_check_before_exit(arm):
    qty = arm.enter()
    arm.stop_fills()
    arm.transport.asset_pairs_failures = 1
    arm.tick(attribution._bars("13", "10"))
    assert not arm.sells()
    assert not [r for r in _records(arm.home) if r["intent"] == "stop"]
    arm.tick(attribution._bars("13", "10", "9"))
    [stop] = [r for r in _records(arm.home) if r["intent"] == "stop"]
    assert stop["fill_id"] == "TSTOP0-AAAAA-BBBBBB"
    assert Decimal(stop["qty"]) == qty
    assert not arm.sells()


def test_reconcile_only_uses_the_confirmed_stop_alias_without_a_second_lookup(home):
    from krellbot.storage.outbox import audit_needs_reconcile
    from krellbot.venues.base import OrderOutcome

    store = OperationalStore(home / "ops.sqlite")
    body = json.dumps({"kind": "stop", "pair": "XBTUSD", "qty": "0.05", "pack_id": "strategy", "bar_ts": 12})
    Outbox(store).dispatch("repair", body, lambda *_: None, mode="live", venue="kraken")
    audit_needs_reconcile(store, coid="repair")
    calls = []

    def same_pair(a, b):
        calls.append((a, b))
        return True

    venue = SimpleNamespace(
        same_pair=same_pair, stop_outcome=lambda *_a, **_kw: OrderOutcome("filled", Decimal("0.05"), ("one",), True)
    )
    snap = SimpleNamespace(recent_fills=[_fill("repair", "sell", pair="XXBTZUSD")])
    run._resolve_obligations(
        home, venue="kraken", venue_obj=venue, snap=snap, journal=journal.append, now=124, mode="live"
    )
    assert calls == [("XXBTZUSD", "XBTUSD")]
    [row] = _records(home)
    assert row["intent"] == "stop"
    assert row["pair"] == "XBTUSD"
