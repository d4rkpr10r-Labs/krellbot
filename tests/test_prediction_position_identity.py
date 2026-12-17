"""Only the contract observed at entry can supply a later price or payout."""

import pytest

from krellbot.application import global_loss, live_gate
from tests import test_prediction_market_workflow as events
from tests.test_observed_paper_prices import pool
from tests.test_paper_global_loss import policy

workstation = events.workstation


def substitute(venues):
    other = "0x" + "0e" * 32
    venues.poly.row["conditionId"] = other
    venues.poly.yes["market"] = venues.poly.no["market"] = other
    venues.poly.no["bids"] = [{"price": "0.39", "size": "20"}]


def begin(workstation):
    app, headers, _ = workstation
    pack = events.config("polymarket")
    events.command(app, headers, "arm", **pack)
    return lambda key: events.command(app, headers, "tick", run_id=pack["run_id"], request_id=key)


def test_another_condition_cannot_supply_the_mark_for_an_open_position(workstation, tmp_path):
    app, headers, venues = workstation
    policy(app, headers, {"pUSD": "5"})
    tick = begin(workstation)
    assert tick("buy")["last_decision"]["status"] == "filled"
    assert not live_gate.freeze_state(tmp_path).engaged
    substitute(venues)
    result = tick("reprice")
    assert result["account"]["positions"][0]["quantity"] == "5"
    value = pool(app, headers)["positions"][0]["valuation"]
    assert value["state"] == "unknown" and value["price"] is None
    assert global_loss.report(tmp_path)["usage"]["pUSD"] == {"state": "unknown", "loss": None}
    assert live_gate.freeze_state(tmp_path).engaged


def test_retained_signal_cannot_execute_after_condition_changes(workstation):
    _, _, venues = workstation
    tick = begin(workstation)
    venues.pinned_token_times[venues.poly.yes["asset_id"]] = events.NOW - 500
    assert tick("old")["last_decision"]["status"] == "waiting"
    venues.pinned_token_times.clear()
    substitute(venues)
    refused = tick("new")
    assert refused["last_decision"]["status"] == "refused"
    assert refused["account"]["orders"] == [] and "signal" not in refused


@pytest.mark.parametrize("book_number", [1, 2])
def test_mid_tick_condition_change_cannot_buy(workstation, monkeypatch, book_number):
    from krellbot.predictions.polymarket import PolymarketPublic

    _, _, venues = workstation
    tick = begin(workstation)
    read = PolymarketPublic.get_recording_book
    count = 0

    def changed(self, market_id):
        nonlocal count
        count += 1
        if count == book_number:
            substitute(venues)
        return read(self, market_id)

    monkeypatch.setattr(PolymarketPublic, "get_recording_book", changed)
    result = tick("inflight")
    assert result["last_decision"]["status"] == "refused" and result["account"]["orders"] == []


def test_second_owner_cannot_publish_a_substitute_bid_before_ledger_rejects_its_order(workstation, tmp_path):
    app, headers, venues = workstation
    first = begin(workstation)
    assert first("buy")["last_decision"]["status"] == "filled"
    events.command(app, headers, "arm", **events.config("polymarket", run_id="neighbor"))
    prior = global_loss.read_mark(tmp_path, "polymarket", "123", "no", now_ms=venues.ms, age=300)
    assert prior[0] == "fresh"
    substitute(venues)
    refused = events.command(app, headers, "tick", run_id="neighbor", request_id="other")
    assert not refused["account"]["orders"]
    assert global_loss.read_mark(tmp_path, "polymarket", "123", "no", now_ms=venues.ms, age=300) == prior


@pytest.mark.parametrize("storage", ["inline-v1", "sidecar-v1", "corrupt", "missing", "no-ticks"])
def test_historical_binding_is_recovered_from_the_first_fill_across_restart(workstation, tmp_path, storage):
    import sqlite3
    from contextlib import closing

    from krellbot.application.markets import prediction_providers
    from krellbot.application.prediction_runs import PredictionRuns

    _, _, venues = workstation
    clients = prediction_providers(transport=venues)

    mode = "sidecar-v1" if storage in ("corrupt", "missing", "no-ticks") else storage

    def restarted():
        return PredictionRuns(tmp_path, clients, clock_ms=lambda: venues.ms, comparison_storage=mode)

    run_id = "legacy-owner"
    restarted().command("arm", events.config("polymarket", run_id=run_id))
    order = restarted().command("tick", {"run_id": run_id, "request_id": "first"})
    assert order["last_decision"]["status"] == "filled"
    # Pre-binding homes have only the durable comparison alongside the tick.
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db:
        db.execute(
            "UPDATE prediction_runs SET payload=json_remove(payload,'$.native_sha256','$.last_decision.comparison')"
        )
        if storage == "corrupt":
            db.execute("UPDATE prediction_tick_observations SET sha256='invalid'")
        if storage in ("missing", "no-ticks"):
            db.execute("DELETE FROM prediction_tick_observations")
        if storage == "no-ticks":
            db.execute("DELETE FROM prediction_ticks")
        db.commit()
    substitute(venues)
    result = restarted().command("tick", {"run_id": run_id, "request_id": "next"})
    assert result["last_decision"]["status"] == "refused"
    assert global_loss.read_mark(tmp_path, "polymarket", "123", "no", now_ms=venues.ms, age=300)[0] == "unknown"


def test_replaced_token_pair_cannot_settle_and_restored_pair_pays_once_under_freeze(workstation, tmp_path):
    from decimal import Decimal

    _, _, venues = workstation
    tick = begin(workstation)
    funded = tick("buy")
    assert funded["last_decision"]["status"] == "filled"
    live_gate.engage_kill(tmp_path, reason="independent reviewer", now=events.NOW // 1000)
    venues.poly.row.update(closed=True, outcomePrices='["1","0"]', umaResolutionStatus="resolved")
    tokens = venues.poly.final["tokens"]
    original = venues.poly.row["clobTokenIds"]
    venues.poly.row["clobTokenIds"] = '["789","456"]'
    tokens[0]["token_id"], tokens[1]["token_id"] = "456", "789"
    bad = tick("wrong")
    assert bad["last_decision"]["status"] == "refused"
    assert bad["account"] == funded["account"]
    venues.poly.row["clobTokenIds"] = original
    tokens[0]["token_id"], tokens[1]["token_id"] = "789", "456"
    for request_id in ("correct", "again"):
        paid = tick(request_id)
        assert Decimal(paid["account"]["cash"]) == Decimal(funded["account"]["cash"]) + 5
    assert live_gate.freeze_state(tmp_path).engaged


def test_signal_cannot_bind_without_the_original_comparison(workstation, tmp_path):
    import sqlite3
    from contextlib import closing

    _, _, venues = workstation
    tick = begin(workstation)
    venues.pinned_token_times[venues.poly.yes["asset_id"]] = events.NOW - 500
    assert tick("old")["last_decision"]["status"] == "waiting"
    venues.pinned_token_times.clear()
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db:
        db.execute(
            "UPDATE prediction_runs SET payload=json_remove(payload,'$.native_sha256','$.last_decision.comparison')"
        )
        db.execute("UPDATE prediction_ticks SET decision=json_remove(decision,'$.comparison')")
        db.commit()
    substitute(venues)
    refused = tick("new")
    assert refused["last_decision"]["status"] == "refused"
    assert refused["account"]["orders"] == [] and "signal" not in refused
