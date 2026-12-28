"""Shared prediction limits, later-book exits and independent paper balances."""

import sqlite3
from contextlib import closing
from dataclasses import replace
from decimal import Decimal

import pytest

from krellbot.application.prediction_runs import PredictionRuns
from krellbot.pack.event_contract import pack_from_run
from krellbot.storage.outbox import Outbox
from tests.test_prediction_market_workflow import command, config
from tests.test_prediction_run_recovery import Clock, PublicData
from tests.test_prediction_strategy_rules import strategy

pytest_plugins = ["tests.test_prediction_market_workflow"]


class Quotes(PublicData):
    category = "Economics"
    bid = "0.30"
    depth = "10"
    settled = None

    def get_paper_market(self, market_id):
        m = replace(super().get_paper_market(market_id), category=self.category, close_ts_ms=2 * 86_400_000)
        if self.settled == market_id:
            m = replace(m, lifecycle="finalized", provider_status="finalized", result="no", settlement_value=Decimal(0))
        return m

    def get_book(self, market_id):
        data = super().get_book(market_id)
        data["yes_bids"] = [{"price": self.bid, "quantity": self.depth}]
        return data


@pytest.fixture
def venue():
    return Quotes(Clock())


def start(path, venue, run_id, **risk):
    pack = strategy(run_id=run_id, market_id=run_id.upper(), quantity="2", expires_at_ms=2 * 86_400_000)
    pack["risk"].update(risk)
    svc = PredictionRuns(path, {"kalshi": venue}, clock_ms=venue.clock)
    svc.command("arm", {"pack": pack})
    return svc


def tick(svc, rid, request="first"):
    return svc.command("tick", {"run_id": rid, "request_id": request})


def test_waiting_buy_cannot_bypass_tighter_category_cap_after_restart(tmp_path, venue):
    svc = start(tmp_path, venue, "original")
    venue.frozen = True
    assert tick(svc, "original")["last_decision"]["status"] == "waiting"
    venue.frozen = False
    venue.category = "ECONOMICS"
    restarted = start(tmp_path, venue, "other", category_capital="1")
    assert tick(restarted, "other")["account"]["positions"][0]["cost_basis"] == "0.82"
    restarted.command("pause", {"run_id": "other"})
    venue.category = "Economics"
    blocked = tick(restarted, "original", "post")
    assert blocked["last_decision"]["reason"] == "category_capital_limit"
    assert not blocked["account"]["orders"] and blocked["account"]["cash"] == "10"
    # A fresh decision sizes down into the remaining category budget.
    venue.category = None
    smaller = tick(restarted, "original", "resize")
    assert Decimal(smaller["last_decision"]["shared_remaining"]) == Decimal("0.18")
    assert Decimal(0) < Decimal(smaller["account"]["positions"][0]["cost_basis"]) <= Decimal("0.18")
    venue.category = "Weather"
    # Unknown positions count in every category, known unrelated ones do not.
    svc = start(tmp_path, venue, "third")
    assert tick(svc, "third")["account"]["positions"][0]["cost_basis"] == "0.82"


def test_daily_limit_counts_loss_even_after_stop_and_resets_at_utc_midnight(tmp_path, venue):
    svc = start(tmp_path, venue, "first")
    tick(svc, "first")
    svc.command("stop", {"run_id": "first"})
    svc = start(tmp_path, venue, "second", daily_loss="0.82")
    assert tick(svc, "second")["last_decision"]["reason"] == "daily_loss_limit"
    venue.settled = "FIRST"
    venue.clock.ms += 10
    settled = tick(svc, "first", "settle")
    assert settled["account"]["realized_pnl"] == "-0.82"
    assert tick(svc, "second", "same-day")["last_decision"]["reason"] == "daily_loss_limit"
    venue.clock.ms = 86_400_001
    assert tick(svc, "second", "tomorrow")["last_decision"]["status"] == "filled"


def test_in_flight_reservation_counts_and_new_limit_is_checked_before_fill(tmp_path, venue, monkeypatch):
    service = start(tmp_path, venue, "first", daily_loss="0.83")
    other = start(tmp_path, venue, "second")
    dispatch = Outbox.dispatch

    def intervene(box, coid, body, send, **kwargs):
        monkeypatch.setattr(Outbox, "dispatch", dispatch)
        # The first order reserved most of the daily allowance, reducing
        # the second order even though the first hasn't received a fill.
        concurrent = tick(other, "second")
        assert Decimal(concurrent["last_decision"]["shared_remaining"]) < Decimal("0.01")
        assert Decimal(concurrent["account"]["positions"][0]["cost_basis"]) < Decimal("0.01")
        start(tmp_path, venue, "tighter", daily_loss="0.5")
        return dispatch(box, coid, body, send, **kwargs)

    monkeypatch.setattr(Outbox, "dispatch", intervene)
    cancelled = tick(service, "first")
    assert cancelled["last_decision"]["reason"] == "daily_loss_limit"
    assert cancelled["last_decision"]["status"] == "cancelled"
    assert cancelled["account"]["reserved"] == "0" and cancelled["account"]["cash"] == "10"


def test_exit_only_on_later_native_bid_for_owned_size_then_no_reentry(tmp_path, venue):
    svc = start(tmp_path, venue, "first", take_profit="0.60", stop_loss="0.25")
    assert tick(svc, "first")["account"]["positions"][0]["quantity"] == "2"
    assert tick(svc, "first", "hold")["last_decision"]["reason"] == "exit_not_triggered"
    svc.command("pause", {"run_id": "first"})
    venue.frozen = True
    venue.bid, venue.price = "0.65", "0.70"
    waiting = tick(svc, "first", "wait")
    assert waiting["last_decision"]["status"] == "waiting"
    assert waiting["last_decision"]["intent"] == "sell_yes"
    venue.clock.ms += 4
    venue.depth = "0.75"
    sold = tick(svc, "first", "sell")
    assert sold["last_decision"]["reason"] == "take_profit"
    assert sold["last_decision"]["status"] == "partial"
    assert sold["account"]["positions"][0]["quantity"] == "1.25"
    venue.frozen = False
    venue.bid, venue.depth = "0.24", "20"
    result = tick(svc, "first", "stop-loss")
    assert result["last_decision"]["reason"] == "stop_loss"
    assert result["account"]["orders"][-1]["filled"] == "1.25"
    assert result["account"]["positions"][0]["status"] == "exited"
    assert result["account"]["cash"] == "9.9675"
    assert result["account"]["realized_pnl"] == "-0.0325"
    svc.command("resume", {"run_id": "first"})
    assert tick(svc, "first", "later")["last_decision"]["status"] == "exited"


def test_native_no_exit_when_forecast_expires_and_cross_provider_fee_guard(workstation):
    app, headers, transport = workstation
    pack = pack_from_run(config("polymarket"))
    pack["risk"].update(take_profit="0.65")
    rid = pack["id"]
    command(app, headers, "arm", pack=pack)
    entered = command(app, headers, "tick", run_id=rid, request_id="buy")
    # Exactly $2 basis and $0.06 taker fees. No room left even on Kalshi.
    assert entered["account"]["cash"] == "7.94"
    kalshi = pack_from_run(config("kalshi"))
    kalshi["risk"]["daily_loss"] = "2.06"
    command(app, headers, "arm", pack=kalshi)
    blocked = command(app, headers, "tick", run_id=kalshi["id"], request_id="blocked")
    assert blocked["last_decision"]["reason"] == "daily_loss_limit"
    transport.ms = pack["forecast"]["expires_at_ms"] + 1
    transport.poly.no.update(bids=[{"price": "0.70", "size": "9"}], asks=[{"price": "0.75", "size": "9"}])
    sold = command(app, headers, "tick", run_id=rid, request_id="sell")
    assert sold["last_decision"]["intent"] == "sell_no"
    assert sold["account"]["orders"][-1]["fee"] == "0.0525"
    assert sold["account"]["cash"] == "11.3875"


def test_waiting_no_intent_cannot_fill_on_a_later_crossed_yes_book(workstation):
    app, headers, transport = workstation
    run = config("polymarket")
    command(app, headers, "arm", **run)
    transport.pinned_token_times[transport.poly.yes["asset_id"]] = transport.ms
    waiting = command(app, headers, "tick", run_id=run["run_id"], request_id="wait")
    assert waiting["last_decision"]["intent"] == "buy_no"
    assert waiting["last_decision"]["status"] == "waiting"
    transport.pinned_token_times.clear()
    transport.poly.yes["bids"] = [{"price": "0.75", "size": "10"}]
    blocked = command(app, headers, "tick", run_id=run["run_id"], request_id="crossed")
    assert blocked["last_decision"]["reason"] == "invalid_book"
    assert not blocked["account"]["orders"] and blocked["account"]["cash"] == "10"


@pytest.mark.parametrize("corrupt", ["{", "[" * 2000 + "0" + "]" * 2000])
def test_corrupt_run_details_cannot_discard_an_armed_daily_limit(tmp_path, venue, corrupt):
    svc = start(tmp_path, venue, "holding")
    assert tick(svc, "holding")["account"]["positions"][0]["cost_basis"] == "0.82"
    start(tmp_path, venue, "limit", daily_loss="0.82")
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db, db:
        db.execute("UPDATE prediction_runs SET payload=? WHERE id='limit'", (corrupt,))
    restarted = start(tmp_path, venue, "neighbor")
    blocked = tick(restarted, "neighbor")
    assert blocked["last_decision"]["reason"] == "daily_loss_limit"
    assert blocked["account"]["orders"] == []
    assert blocked["account"]["cash"] == "10"
