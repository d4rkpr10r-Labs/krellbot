"""A Polymarket paper run acts only on a listing of the condition and token pair it keeps (ADR 0619).

Only a run that holds the market, or has an order in flight in it, can stop another run's check of another pair.
"""

import sqlite3
from contextlib import closing
from decimal import Decimal

import pytest

from krellbot.application import global_loss, live_gate
from tests import test_prediction_market_workflow as events
from tests.test_observed_paper_prices import pool
from tests.test_paper_global_loss import policy
from tests.test_polymarket_public_binary_markets import CONDITION

workstation = events.workstation
RUN = "weather-polymarket"
MISMATCH = "market_identity_mismatch"
UNVERIFIED = "market_identity_unverified"
HELD = "market_held_by_another_run"


def substitute(venues):
    other = "0x" + "0e" * 32
    venues.poly.row["conditionId"] = other
    venues.poly.yes["market"] = venues.poly.no["market"] = other
    venues.poly.no["bids"] = [{"price": "0.39", "size": "20"}]


def restore(venues):
    venues.poly.row["conditionId"] = venues.poly.yes["market"] = venues.poly.no["market"] = CONDITION
    venues.poly.no["bids"] = [{"price": "0.31", "size": "1"}]


def unlist(venues):
    """List token IDs that have no order book. Returns the listed IDs."""
    listed = venues.poly.row["clobTokenIds"]
    venues.poly.row["clobTokenIds"] = '["111","222"]'
    return listed


def resolve(venues):
    venues.poly.row.update(closed=True, outcomePrices='["1","0"]', umaResolutionStatus="resolved")


def begin(workstation, run_id=RUN, **changes):
    app, headers, _ = workstation
    events.command(app, headers, "arm", **events.config("polymarket", run_id=run_id, **changes))
    return lambda key: events.command(app, headers, "tick", run_id=run_id, request_id=key)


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
# v1.0.0-beta.3 and earlier recorded no pair for their checks.
UNRECORDED = "UPDATE prediction_ticks SET decision=json_remove(decision,'$.comparison')"


def mark(home, venues):
    return global_loss.read_mark(home, "polymarket", "123", "no", now_ms=venues.ms, age=300)


def held_mark(home, venues):
    return mark(home, venues)[0]


def test_another_condition_cannot_supply_the_mark_for_an_open_position(workstation, tmp_path):
    app, headers, venues = workstation
    policy(app, headers, {"pUSD": "5"})
    tick = begin(workstation)
    assert tick("buy")["last_decision"]["status"] == "filled"
    assert not live_gate.freeze_state(tmp_path).engaged
    substitute(venues)
    result = tick("reprice")
    assert result["last_decision"]["reason"] == MISMATCH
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
    assert refused["last_decision"]["reason"] == MISMATCH
    assert refused["account"]["orders"] == [] and "signal" not in refused


def test_second_owner_cannot_publish_a_substitute_bid_before_ledger_rejects_its_order(workstation, tmp_path):
    app, headers, venues = workstation
    first = begin(workstation)
    assert first("buy")["last_decision"]["status"] == "filled"
    events.command(app, headers, "arm", **events.config("polymarket", run_id="neighbor"))
    prior = mark(tmp_path, venues)
    assert prior[0] == "fresh"
    substitute(venues)
    refused = events.command(app, headers, "tick", run_id="neighbor", request_id="other")
    assert refused["last_decision"]["reason"] == HELD and refused["last_decision"]["held_by"] == RUN
    assert not refused["account"]["orders"]
    assert mark(tmp_path, venues) == prior


def test_a_run_kept_on_another_pair_cannot_publish_while_a_holder_keeps_its_own(workstation, tmp_path):
    _, _, venues = workstation
    substitute(venues)
    # The forecast has no edge on these books, so the run confirms this pair and holds nothing.
    neighbor = begin(workstation, run_id="neighbor", probability_yes="0.6")
    assert neighbor("first")["last_decision"]["status"] == "no_trade"
    assert stored(tmp_path, "neighbor")
    restore(venues)
    tick = begin(workstation)
    assert tick("buy")["last_decision"]["status"] == "filled"
    prior = mark(tmp_path, venues)
    substitute(venues)
    refused = neighbor("second")
    assert refused["last_decision"]["reason"] == HELD and refused["last_decision"]["held_by"] == RUN
    assert mark(tmp_path, venues) == prior


def test_a_holding_whose_buying_check_recorded_no_pair_blocks_another_runs_bid(workstation, tmp_path):
    app, headers, venues = workstation
    tick = begin(workstation)
    assert tick("buy")["last_decision"]["status"] == "filled"
    edit(tmp_path, FORGET, UNRECORDED)
    events.command(app, headers, "arm", **events.config("polymarket", run_id="neighbor"))
    prior = mark(tmp_path, venues)
    substitute(venues)
    refused = events.command(app, headers, "tick", run_id="neighbor", request_id="other")
    assert refused["last_decision"]["reason"] == HELD and refused["last_decision"]["held_by"] == RUN
    assert mark(tmp_path, venues) == prior


def test_an_order_in_flight_blocks_another_runs_check_of_another_pair(workstation, tmp_path, monkeypatch):
    from krellbot.storage.outbox import Outbox

    app, headers, venues = workstation
    tick = begin(workstation)
    with monkeypatch.context() as patch:
        # The simulated send never happens, so the reserved order stays in flight.
        patch.setattr(Outbox, "dispatch", lambda self, *args, **kwargs: None)
        assert tick("buy")["last_decision"]["status"] == "needs_reconcile"
    events.command(app, headers, "arm", **events.config("polymarket", run_id="neighbor"))
    prior = mark(tmp_path, venues)
    substitute(venues)
    refused = events.command(app, headers, "tick", run_id="neighbor", request_id="other")
    assert refused["last_decision"]["reason"] == HELD and refused["last_decision"]["held_by"] == RUN
    assert mark(tmp_path, venues) == prior


@pytest.mark.parametrize("before", ["paused", "expired", "decided", "stopped", "damaged"])
def test_a_run_that_holds_nothing_never_blocks_another_run(workstation, tmp_path, before):
    app, headers, venues = workstation
    # Without an edge on these books, the run reads them, keeps their pair and buys nothing.
    changes = {} if before in ("paused", "expired") else {"probability_yes": "0.6"}
    if before == "expired":
        changes["expires_at_ms"] = venues.ms + 5000
    first = begin(workstation, run_id="first", **changes)
    if before == "paused":
        events.command(app, headers, "pause", run_id="first")
    if before == "expired":
        venues.ms += 10_000
    checked = first("check")["last_decision"]
    if before in ("paused", "expired"):
        assert checked["reason"] == {"paused": "entries_paused", "expired": "forecast_expired"}[before]
    else:
        assert checked["status"] == "no_trade", checked
        assert stored(tmp_path, "first") == checked["comparison"]["native_sha256"]
    substitute(venues)
    if before in ("decided", "stopped"):
        # Its forecast was checked against the books of the old pair, so it stays on that pair.
        assert first("relisted")["last_decision"]["reason"] == MISMATCH
    if before == "stopped":
        events.command(app, headers, "stop", run_id="first")
    if before == "damaged":
        # Neither row is read: no run that holds this market saved it.
        edit(
            tmp_path,
            "UPDATE prediction_runs SET payload='{' WHERE id='first'",
            "INSERT INTO prediction_runs VALUES ('not a run id', '{')",
        )
    second = begin(workstation, run_id="second")("buy")
    assert second["last_decision"]["status"] == "filled", second["last_decision"]
    assert stored(tmp_path, "second") == second["last_decision"]["comparison"]["native_sha256"]


def test_a_pair_no_book_confirmed_is_never_kept(workstation, tmp_path):
    _, _, venues = workstation
    tick = begin(workstation)
    listed = unlist(venues)
    assert tick("unlisted")["last_decision"]["reason"] == "invalid_market_data"
    assert stored(tmp_path) is None
    venues.poly.row["clobTokenIds"] = listed
    bought = tick("listed")
    assert bought["last_decision"]["status"] == "filled", bought["last_decision"]
    assert stored(tmp_path) == bought["last_decision"]["comparison"]["native_sha256"]


def test_a_listing_that_changes_only_its_protocol_version_keeps_the_pair(workstation, tmp_path):
    _, _, venues = workstation
    tick = begin(workstation)
    funded = tick("buy")
    pair = stored(tmp_path)
    venues.poly.row.update(version="v2", positionIds=venues.poly.row["clobTokenIds"])
    held = tick("v2")
    assert held["last_decision"]["status"] == "holding", held["last_decision"]
    # The check records the digest of what it read, protocol version included.
    assert held["last_decision"]["comparison"]["native_sha256"] != pair
    assert held_mark(tmp_path, venues) == "fresh"
    venues.poly.row.update(closed=True, outcomePrices='["1","0"]', resolutionStatus="resolved")
    for request_id in ("final", "again"):
        paid = tick(request_id)
        assert paid["last_decision"]["status"] == "settled", paid["last_decision"]
        assert Decimal(paid["account"]["cash"]) == Decimal(funded["account"]["cash"]) + 5
    assert stored(tmp_path) == pair


def test_two_runs_that_read_different_pairs_at_once_never_both_hold(workstation, tmp_path, monkeypatch):
    from krellbot.execution.event_contracts import PredictionPaperLedger

    _, _, venues = workstation
    for run_id in ("first", "second"):
        service(tmp_path, venues).command("arm", events.config("polymarket", run_id=run_id))
    execute = PredictionPaperLedger.execute
    inner = []

    def overlapping(self, **order):
        if order["provenance"].owner == "strategy:first" and not inner:
            # The first run has kept the pair its book read confirmed and is about to buy. The listing changes, and
            # the second run's whole check, buy included, runs before the first run's order.
            substitute(venues)
            inner.append(service(tmp_path, venues).command("tick", {"run_id": "second", "request_id": "b"}))
        return execute(self, **order)

    monkeypatch.setattr(PredictionPaperLedger, "execute", overlapping)

    def tick(run_id, key):
        return service(tmp_path, venues).command("tick", {"run_id": run_id, "request_id": key})

    late = tick("first", "a")
    assert inner[0]["last_decision"]["status"] == "filled", inner[0]["last_decision"]
    # The ledger refuses the first run's order, which rests on a book read before the second run bought.
    assert late["last_decision"]["status"] == "refused", late["last_decision"]
    assert late["account"]["positions"] == []
    assert stored(tmp_path, "first") != stored(tmp_path, "second")
    assert mark(tmp_path, venues)[1] == Decimal("0.39")
    # Each run stays on its own pair, and the holder's blocks the other.
    assert tick("first", "a2")["last_decision"]["reason"] == MISMATCH
    assert tick("second", "b2")["last_decision"]["status"] == "holding"
    restore(venues)
    refused = tick("first", "a3")["last_decision"]
    assert refused["reason"] == HELD and refused["held_by"] == "second"
    assert tick("second", "b3")["last_decision"]["reason"] == MISMATCH


def test_the_pair_a_book_read_confirmed_is_saved_before_the_order(workstation, tmp_path, monkeypatch):
    from krellbot.execution.event_contracts import PredictionPaperLedger

    _, _, venues = workstation
    service(tmp_path, venues).command("arm", events.config("polymarket"))

    def interrupted(self, **order):
        raise RuntimeError("the process stops here")

    with monkeypatch.context() as patch:
        patch.setattr(PredictionPaperLedger, "execute", interrupted)
        with pytest.raises(RuntimeError):
            service(tmp_path, venues).command("tick", {"run_id": RUN, "request_id": "a"})
    assert stored(tmp_path)
    substitute(venues)
    later = service(tmp_path, venues).command("tick", {"run_id": RUN, "request_id": "b"})
    assert later["last_decision"]["reason"] == MISMATCH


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
    assert bad["last_decision"]["reason"] == MISMATCH
    assert bad["account"] == funded["account"]
    venues.poly.row["clobTokenIds"] = original
    tokens[0]["token_id"], tokens[1]["token_id"] = "789", "456"
    for request_id in ("correct", "again"):
        paid = tick(request_id)
        assert Decimal(paid["account"]["cash"]) == Decimal(funded["account"]["cash"]) + 5
    assert live_gate.freeze_state(tmp_path).engaged


def test_a_restored_pair_values_the_holding_from_its_next_book_read(workstation, tmp_path):
    _, _, venues = workstation
    tick = begin(workstation)
    assert tick("buy")["last_decision"]["status"] == "filled"
    state, price, at = mark(tmp_path, venues)
    assert state == "fresh"
    substitute(venues)
    assert tick("relisted")["last_decision"]["reason"] == MISMATCH
    assert held_mark(tmp_path, venues) == "unknown"
    restore(venues)
    # The held books have not changed since the last bid was read.
    venues.pinned_token_times.update({venues.poly.yes["asset_id"]: at, venues.poly.no["asset_id"]: at})
    assert tick("restored")["last_decision"]["status"] == "holding"
    assert mark(tmp_path, venues) == ("fresh", price, at)


def test_after_a_relisting_entries_stay_open_once_its_unit_has_no_loss_limit(workstation, tmp_path):
    app, headers, venues = workstation
    saved = policy(app, headers, {"pUSD": "5"})
    tick = begin(workstation)
    assert tick("buy")["last_decision"]["status"] == "filled"
    substitute(venues)
    assert tick("relisted")["last_decision"]["reason"] == MISMATCH
    assert live_gate.freeze_state(tmp_path).engaged
    # While the unit has a limit, the unvalued holding engages the freeze again after each release.
    live_gate.release_kill(tmp_path)
    assert tick("again")["last_decision"]["reason"] == MISMATCH
    assert live_gate.freeze_state(tmp_path).engaged
    policy(app, headers, {}, revision=saved["revision"])
    live_gate.release_kill(tmp_path)
    assert tick("later")["last_decision"]["reason"] == MISMATCH
    assert not live_gate.freeze_state(tmp_path).engaged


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
    assert refused["last_decision"]["reason"] == MISMATCH
    assert refused["account"] == funded["account"]
    assert held_mark(tmp_path, venues) == "unknown"
    assert stored(tmp_path) == funded["last_decision"]["comparison"]["native_sha256"]


@pytest.mark.parametrize(
    "damage",
    [
        "UPDATE prediction_ticks SET decision=json_set(decision,'$.comparison.native_sha256','invalid')",
        "UPDATE prediction_ticks SET decision='{'",
        "DELETE FROM prediction_ticks",
        (
            "UPDATE ledger SET payload=json_set(payload,'$.order.filled','0')"
            " WHERE json_extract(payload,'$.order.status')='filled'"
        ),
    ],
    ids=["damaged-pair", "unreadable-check", "no-checks", "no-filled-order"],
)
def test_a_holding_whose_pair_cannot_be_proved_is_never_priced_or_paid_from_the_listing(workstation, tmp_path, damage):
    app, headers, venues = workstation
    tick = begin(workstation)
    funded = tick("buy")
    edit(tmp_path, FORGET, damage)
    resolve(venues)
    refused = tick("final")
    assert refused["last_decision"]["reason"] == UNVERIFIED
    assert refused["account"]["positions"][0]["quantity"] == "5"
    assert refused["account"]["cash"] == funded["account"]["cash"] and stored(tmp_path) is None
    assert held_mark(tmp_path, venues) == "unknown"
    # Another run cannot bid on this market either: they share its observed price.
    events.command(app, headers, "arm", **events.config("polymarket", run_id="neighbor"))
    other = events.command(app, headers, "tick", run_id="neighbor", request_id="other")
    assert other["last_decision"]["reason"] == HELD
    assert held_mark(tmp_path, venues) == "unknown"


def test_a_holding_whose_checks_confirmed_two_pairs_is_never_priced_or_paid_from_the_listing(workstation, tmp_path):
    _, _, venues = workstation
    tick = begin(workstation)
    venues.pinned_token_times[venues.poly.yes["asset_id"]] = events.NOW - 500
    assert tick("old")["last_decision"]["status"] == "waiting"
    venues.pinned_token_times.clear()
    funded = tick("new")
    assert funded["account"]["orders"][0]["provenance"]["decision_id"] == "old"
    other = "0" * 64
    edit(
        tmp_path,
        FORGET,
        "UPDATE prediction_ticks SET decision=json_set(decision,'$.comparison.native_sha256','" + other + "')"
        " WHERE request_id='old'",
    )
    resolve(venues)
    refused = tick("final")
    assert refused["last_decision"]["reason"] == UNVERIFIED
    assert refused["account"]["cash"] == funded["account"]["cash"] and stored(tmp_path) is None


@pytest.mark.parametrize("first_read", ["confirmed", "unconfirmed"])
def test_a_holding_whose_buying_check_recorded_no_pair_keeps_the_first_pair_a_valuation_read_confirms(
    workstation, tmp_path, first_read
):
    _, _, venues = workstation
    tick = begin(workstation)
    pair = tick("buy")["last_decision"]["comparison"]["native_sha256"]
    edit(tmp_path, FORGET, UNRECORDED)
    if first_read == "unconfirmed":
        listed = unlist(venues)
        assert tick("unlisted")["last_decision"]["status"] == "holding"
        assert stored(tmp_path) is None
        venues.poly.row["clobTokenIds"] = listed
    assert tick("hold")["last_decision"]["status"] == "holding"
    assert stored(tmp_path) == pair
    substitute(venues)
    assert tick("next")["last_decision"]["reason"] == MISMATCH


def test_a_holding_whose_buying_check_recorded_no_pair_is_paid_once_on_the_listing(workstation, tmp_path):
    _, _, venues = workstation
    tick = begin(workstation)
    funded = tick("buy")
    edit(tmp_path, FORGET, UNRECORDED)
    resolve(venues)
    for request_id in ("final", "again"):
        paid = tick(request_id)
        assert paid["last_decision"]["status"] == "settled", paid["last_decision"]
        assert Decimal(paid["account"]["cash"]) == Decimal(funded["account"]["cash"]) + 5
    # A final read checks no book, so it confirms no pair.
    assert stored(tmp_path) is None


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
    waiting = tick("old")["last_decision"]
    assert waiting["status"] == "waiting"
    venues.pinned_token_times.clear()
    edit(tmp_path, FORGET)
    if listing == "changed":
        substitute(venues)
    result = tick("new")
    if listing == "same":
        assert result["last_decision"]["status"] == "filled"
        assert result["account"]["orders"][0]["provenance"]["decision_id"] == "old"
    else:
        assert result["last_decision"]["reason"] == MISMATCH
        assert result["account"]["orders"] == [] and "signal" not in result
        assert tick("later")["last_decision"]["reason"] == MISMATCH
    assert stored(tmp_path) == waiting["comparison"]["native_sha256"]


@pytest.mark.parametrize("recorded", [True, False], ids=["pair-recorded", "no-pair-recorded"])
def test_a_run_saved_before_pairs_that_holds_nothing_keeps_the_next_pair_a_book_confirms(
    workstation, tmp_path, recorded
):
    _, _, venues = workstation
    # The forecast has no edge on these books, so a check reads them and buys nothing.
    tick = begin(workstation, probability_yes="0.6")
    assert tick("checked")["last_decision"]["status"] == "no_trade"
    edit(tmp_path, FORGET, *(() if recorded else (UNRECORDED,)))
    substitute(venues)
    result = tick("listing")
    assert result["last_decision"]["status"] == "no_trade", result["last_decision"]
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


def test_a_run_that_keeps_a_pair_refuses_a_read_that_names_none(workstation, tmp_path, monkeypatch):
    from krellbot.predictions.polymarket import PolymarketPublic

    _, _, venues = workstation
    tick = begin(workstation)
    assert tick("buy")["last_decision"]["status"] == "filled"
    read = PolymarketPublic.get_recording_market
    monkeypatch.setattr(
        PolymarketPublic, "get_recording_market", lambda self, market_id: (read(self, market_id)[0], None)
    )
    assert tick("unnamed")["last_decision"]["reason"] == UNVERIFIED
    assert held_mark(tmp_path, venues) == "unknown"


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
    prior = mark(tmp_path, venues)
    substitute(venues)
    result = events.command(app, headers, "tick", run_id="neighbor", request_id="other")
    if holder:
        assert result["last_decision"]["reason"] == HELD and result["last_decision"]["held_by"] == RUN
        assert stored(tmp_path, "neighbor") is None
        assert mark(tmp_path, venues) == prior
    else:
        assert result["last_decision"]["status"] == "filled"
