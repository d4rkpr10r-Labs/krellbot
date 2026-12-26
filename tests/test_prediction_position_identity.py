"""Only the Polymarket condition and token pair a paper run is committed to can price, fill or pay it."""

import sqlite3
from contextlib import closing
from decimal import Decimal

import pytest

from krellbot.application import global_loss, live_gate
from tests import test_prediction_market_workflow as events
from tests.test_observed_paper_prices import pool
from tests.test_paper_global_loss import policy

workstation = events.workstation
RUN = "weather-polymarket"


def substitute(venues):
    other = "0x" + "0e" * 32
    venues.poly.row["conditionId"] = other
    venues.poly.yes["market"] = venues.poly.no["market"] = other
    venues.poly.no["bids"] = [{"price": "0.39", "size": "20"}]


def resolve(venues):
    venues.poly.row.update(closed=True, outcomePrices='["1","0"]', umaResolutionStatus="resolved")


def begin(workstation):
    app, headers, _ = workstation
    pack = events.config("polymarket")
    events.command(app, headers, "arm", **pack)
    return lambda key: events.command(app, headers, "tick", run_id=pack["run_id"], request_id=key)


def service(tmp_path, venues):
    from krellbot.application.markets import prediction_providers
    from krellbot.application.prediction_runs import PredictionRuns

    return PredictionRuns(tmp_path, prediction_providers(transport=venues), clock_ms=lambda: venues.ms)


def edit(home, *statements):
    with closing(sqlite3.connect(home / "ops.sqlite")) as db:
        for statement in statements:
            db.execute(*(statement if isinstance(statement, tuple) else (statement,)))
        db.commit()


def stored(home, run_id=RUN):
    query = "SELECT json_extract(payload,'$.native_sha256') FROM prediction_runs WHERE id=?"
    with closing(sqlite3.connect(home / "ops.sqlite")) as db:
        return db.execute(query, (run_id,)).fetchone()[0]


# A run saved before this change has no pair of its own.
FORGET = "UPDATE prediction_runs SET payload=json_remove(payload,'$.native_sha256')"


def held_mark(home, venues):
    return global_loss.read_mark(home, "polymarket", "123", "no", now_ms=venues.ms, age=300)[0]


def test_another_condition_cannot_supply_the_mark_for_an_open_position(workstation, tmp_path):
    app, headers, venues = workstation
    policy(app, headers, {"pUSD": "5"})
    tick = begin(workstation)
    assert tick("buy")["last_decision"]["status"] == "filled"
    assert not live_gate.freeze_state(tmp_path).engaged
    substitute(venues)
    result = tick("reprice")
    assert result["last_decision"]["reason"] == "market_identity_mismatch"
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
    assert refused["last_decision"]["reason"] == "market_identity_mismatch"
    assert refused["account"]["orders"] == [] and "signal" not in refused


def test_second_owner_cannot_publish_a_substitute_bid_before_ledger_rejects_its_order(workstation, tmp_path):
    app, headers, venues = workstation
    first = begin(workstation)
    assert first("buy")["last_decision"]["status"] == "filled"
    events.command(app, headers, "arm", **events.config("polymarket", run_id="neighbor"))
    prior = global_loss.read_mark(tmp_path, "polymarket", "123", "no", now_ms=venues.ms, age=300)
    assert prior[0] == "fresh"
    substitute(venues)
    refused = events.command(app, headers, "tick", run_id="neighbor", request_id="other")
    assert refused["last_decision"]["reason"] == "market_identity_mismatch"
    assert not refused["account"]["orders"]
    assert global_loss.read_mark(tmp_path, "polymarket", "123", "no", now_ms=venues.ms, age=300) == prior


def test_replaced_token_pair_cannot_settle_and_restored_pair_pays_once_under_freeze(workstation, tmp_path):
    _, _, venues = workstation
    tick = begin(workstation)
    funded = tick("buy")
    assert funded["last_decision"]["status"] == "filled"
    live_gate.engage_kill(tmp_path, reason="independent reviewer", now=events.NOW // 1000)
    resolve(venues)
    tokens = venues.poly.final["tokens"]
    original = venues.poly.row["clobTokenIds"]
    venues.poly.row["clobTokenIds"] = '["789","456"]'
    tokens[0]["token_id"], tokens[1]["token_id"] = "456", "789"
    bad = tick("wrong")
    assert bad["last_decision"]["reason"] == "market_identity_mismatch"
    assert bad["account"] == funded["account"]
    venues.poly.row["clobTokenIds"] = original
    tokens[0]["token_id"], tokens[1]["token_id"] = "789", "456"
    for request_id in ("correct", "again"):
        paid = tick(request_id)
        assert Decimal(paid["account"]["cash"]) == Decimal(funded["account"]["cash"]) + 5
    assert live_gate.freeze_state(tmp_path).engaged


def test_a_run_saved_before_pairs_is_paid_once_on_the_pair_its_fill_was_checked_under(workstation, tmp_path):
    _, _, venues = workstation
    tick = begin(workstation)
    funded = tick("buy")
    pair = funded["last_decision"]["comparison"]["native_sha256"]
    edit(tmp_path, FORGET)
    resolve(venues)
    for request_id in ("final", "again"):
        paid = tick(request_id)
        assert paid["last_decision"]["status"] == "settled", paid["last_decision"]
        assert Decimal(paid["account"]["cash"]) == Decimal(funded["account"]["cash"]) + 5
    assert stored(tmp_path) == pair


def test_a_run_saved_before_pairs_keeps_its_fill_pair_when_the_listing_changes(workstation, tmp_path):
    _, _, venues = workstation
    tick = begin(workstation)
    funded = tick("buy")
    edit(tmp_path, FORGET)
    substitute(venues)
    refused = tick("next")
    assert refused["last_decision"]["reason"] == "market_identity_mismatch"
    assert refused["account"] == funded["account"]
    assert held_mark(tmp_path, venues) == "unknown"
    assert stored(tmp_path) == funded["last_decision"]["comparison"]["native_sha256"]


@pytest.mark.parametrize(
    "damage",
    [
        "UPDATE prediction_ticks SET decision=json_set(decision,'$.comparison.native_sha256','invalid')",
        "UPDATE prediction_ticks SET decision='{'",
        "DELETE FROM prediction_ticks",
    ],
    ids=["damaged-pair", "unreadable-check", "no-checks"],
)
def test_a_holding_whose_pair_cannot_be_proved_is_never_priced_or_paid_from_the_listing(workstation, tmp_path, damage):
    app, headers, venues = workstation
    tick = begin(workstation)
    funded = tick("buy")
    edit(tmp_path, FORGET, damage)
    resolve(venues)
    refused = tick("final")
    assert refused["last_decision"]["reason"] == "market_identity_unverified"
    assert refused["account"] == funded["account"] and stored(tmp_path) is None
    assert held_mark(tmp_path, venues) == "unknown"
    # A run that holds nothing yet cannot bid on this market either: they share its observed price.
    events.command(app, headers, "arm", **events.config("polymarket", run_id="neighbor"))
    other = events.command(app, headers, "tick", run_id="neighbor", request_id="other")
    assert other["last_decision"]["reason"] == "market_identity_unverified"
    assert held_mark(tmp_path, venues) == "unknown"


# v1.0.0-beta.3 and earlier recorded no pair for their checks.
UNRECORDED = "UPDATE prediction_ticks SET decision=json_remove(decision,'$.comparison')"


@pytest.mark.parametrize("later", [False, True], ids=["no-pair-recorded", "pair-recorded-after"])
def test_a_holding_bought_before_checks_recorded_pairs_keeps_the_first_pair_recorded_for_it(
    workstation, tmp_path, later
):
    _, _, venues = workstation
    tick = begin(workstation)
    funded = tick("buy")
    pair = funded["last_decision"]["comparison"]["native_sha256"]
    held = tick("hold") if later else funded
    assert held["last_decision"]["status"] == ("holding" if later else "filled")
    edit(tmp_path, FORGET, UNRECORDED + " WHERE request_id='buy'")
    if later:
        substitute(venues)
        refused = tick("next")
        assert refused["last_decision"]["reason"] == "market_identity_mismatch"
        assert refused["account"] == held["account"]
    else:
        resolve(venues)
        for request_id in ("final", "again"):
            paid = tick(request_id)
            assert paid["last_decision"]["status"] == "settled", paid["last_decision"]
            assert Decimal(paid["account"]["cash"]) == Decimal(funded["account"]["cash"]) + 5
    assert stored(tmp_path) == pair


def test_a_pair_seen_before_buying_never_blocks_the_position(workstation, tmp_path):
    app, headers, _ = workstation
    tick = begin(workstation)
    events.command(app, headers, "pause", run_id=RUN)
    assert tick("paused")["last_decision"]["reason"] == "entries_paused"
    events.command(app, headers, "resume", run_id=RUN)
    funded = tick("buy")
    assert funded["last_decision"]["status"] == "filled"
    # The run saw another pair before it bought: only the checks behind its order count.
    edit(
        tmp_path,
        FORGET,
        "UPDATE prediction_ticks SET decision=json_set(decision,'$.comparison.native_sha256','" + "0" * 64 + "')"
        " WHERE request_id='paused'",
    )
    held = tick("next")
    assert held["last_decision"]["status"] == "holding", held["last_decision"]
    assert stored(tmp_path) == funded["last_decision"]["comparison"]["native_sha256"]


@pytest.mark.parametrize("listing", ["same", "changed"])
def test_a_waiting_decision_saved_before_pairs_fills_only_on_the_pair_it_was_made_from(workstation, tmp_path, listing):
    _, _, venues = workstation
    tick = begin(workstation)
    venues.pinned_token_times[venues.poly.yes["asset_id"]] = events.NOW - 500
    assert tick("old")["last_decision"]["status"] == "waiting"
    venues.pinned_token_times.clear()
    edit(tmp_path, FORGET)
    if listing == "changed":
        substitute(venues)
    result = tick("new")
    if listing == "same":
        assert result["last_decision"]["status"] == "filled"
        assert result["account"]["orders"][0]["provenance"]["decision_id"] == "old"
    else:
        assert result["last_decision"]["reason"] == "market_identity_mismatch"
        assert result["account"]["orders"] == [] and "signal" not in result
        assert stored(tmp_path) is None
        # The refused check is not a pair the run kept, so the next check gives the same reason.
        assert tick("later")["last_decision"]["reason"] == "market_identity_mismatch"


@pytest.mark.parametrize("recorded", [True, False], ids=["pair-recorded", "no-pair-recorded"])
def test_a_run_that_committed_nothing_keeps_the_pair_its_checks_recorded(workstation, tmp_path, recorded):
    app, headers, venues = workstation
    tick = begin(workstation)
    events.command(app, headers, "pause", run_id=RUN)
    # A check that buys nothing commits the run to nothing, but it records the pair it read.
    assert tick("paused")["last_decision"]["reason"] == "entries_paused"
    events.command(app, headers, "resume", run_id=RUN)
    edit(tmp_path, FORGET, *(() if recorded else (UNRECORDED,)))
    substitute(venues)
    result = tick("listing")
    if recorded:
        assert result["last_decision"]["reason"] == "market_identity_mismatch"
        assert result["account"]["orders"] == [] and stored(tmp_path) is None
    else:
        assert result["last_decision"]["status"] == "filled", result["last_decision"]
        assert stored(tmp_path) == result["last_decision"]["comparison"]["native_sha256"]


def test_another_runs_pair_never_blocks_a_holders_own_payout(workstation, tmp_path):
    app, headers, venues = workstation
    tick = begin(workstation)
    funded = tick("buy")
    events.command(app, headers, "arm", **events.config("polymarket", run_id="neighbor"))
    edit(
        tmp_path,
        FORGET + " WHERE id='" + RUN + "'",
        ("UPDATE prediction_runs SET payload=json_set(payload,'$.native_sha256',?) WHERE id='neighbor'", ("0" * 64,)),
    )
    resolve(venues)
    paid = tick("final")
    assert paid["last_decision"]["status"] == "settled", paid["last_decision"]
    assert Decimal(paid["account"]["cash"]) == Decimal(funded["account"]["cash"]) + 5


def test_two_first_checks_at_once_bind_one_pair(workstation, tmp_path, monkeypatch):
    from krellbot.predictions.polymarket import PolymarketPublic

    _, _, venues = workstation
    for run_id in ("first", "second"):
        service(tmp_path, venues).command("arm", events.config("polymarket", run_id=run_id))
    read = PolymarketPublic.get_recording_market

    def slow(self, market_id):
        observed = read(self, market_id)
        monkeypatch.setattr(PolymarketPublic, "get_recording_market", read)
        substitute(venues)
        # The other run reads the new pair and binds it before this read reaches its own check.
        other = service(tmp_path, venues).command("tick", {"run_id": "second", "request_id": "b"})
        assert other["last_decision"]["status"] == "filled"
        return observed

    monkeypatch.setattr(PolymarketPublic, "get_recording_market", slow)
    late = service(tmp_path, venues).command("tick", {"run_id": "first", "request_id": "a"})
    assert late["last_decision"]["reason"] == "market_identity_mismatch"
    assert stored(tmp_path, "first") is None and stored(tmp_path, "second")


def test_the_pair_is_saved_before_the_check_decides(workstation, tmp_path, monkeypatch):
    from krellbot.predictions.polymarket import PolymarketPublic

    _, _, venues = workstation
    service(tmp_path, venues).command("arm", events.config("polymarket"))

    def interrupted(self, market_id):
        raise RuntimeError("the process stops here")

    with monkeypatch.context() as patch:
        patch.setattr(PolymarketPublic, "get_paper_fees", interrupted)
        with pytest.raises(RuntimeError):
            service(tmp_path, venues).command("tick", {"run_id": RUN, "request_id": "a"})
    assert stored(tmp_path)
    substitute(venues)
    later = service(tmp_path, venues).command("tick", {"run_id": RUN, "request_id": "b"})
    assert later["last_decision"]["reason"] == "market_identity_mismatch"


def test_a_kalshi_run_has_no_token_pair_to_keep(workstation, tmp_path):
    app, headers, _ = workstation
    events.command(app, headers, "arm", **events.config("kalshi"))
    traded = events.command(app, headers, "tick", run_id="weather-kalshi", request_id="first")
    assert traded["last_decision"]["status"] == "filled" and "native_sha256" not in traded


@pytest.mark.parametrize("holder", [True, False], ids=["holder", "no-commitment"])
def test_a_damaged_run_row_still_keeps_the_pair_its_strategy_committed_to(workstation, tmp_path, holder):
    app, headers, venues = workstation
    tick = begin(workstation)
    if holder:
        assert tick("buy")["last_decision"]["status"] == "filled"
    edit(tmp_path, ("UPDATE prediction_runs SET payload=? WHERE id=?", ('{"damaged', RUN)))
    events.command(app, headers, "arm", **events.config("polymarket", run_id="neighbor"))
    prior = global_loss.read_mark(tmp_path, "polymarket", "123", "no", now_ms=venues.ms, age=300)
    substitute(venues)
    result = events.command(app, headers, "tick", run_id="neighbor", request_id="other")
    if holder:
        assert result["last_decision"]["reason"] == "market_identity_mismatch"
        assert stored(tmp_path, "neighbor") is None
        assert global_loss.read_mark(tmp_path, "polymarket", "123", "no", now_ms=venues.ms, age=300) == prior
    else:
        assert result["last_decision"]["status"] == "filled"
