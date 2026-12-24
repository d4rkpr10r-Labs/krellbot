"""No simulated execution can stand in for a market observation."""

import json
import shutil
import time
from contextlib import contextmanager
from decimal import Decimal as D
from decimal import Inexact, localcontext

import pytest

from krellbot.application import global_loss, live_gate
from tests import test_entry_size_preview_matches_tick_sizing as sizes
from tests import test_prediction_market_workflow as events
from tests.test_paper_exposure_pools import fill, report
from tests.test_paper_global_loss import holding, mark, policy

workstation = events.workstation


def pool(app, headers):
    (item,) = report(app, headers)["pools"]
    return item


def test_no_observation_never_uses_wallet_fill_and_expiry_drops_value(workstation, tmp_path):
    app, headers, venues = workstation
    holding(tmp_path)
    first = pool(app, headers)
    assert first["positions"][0]["valuation"]["state"] == "unknown"
    assert first["valuation"]["net_after_fees"] is None
    mark(tmp_path, venues.ms, "102")
    current = pool(app, headers)
    value = current["positions"][0]["valuation"]
    assert value["source"] == "closed_candle"
    assert value["state"] == "fresh" and value["price"] == "102"
    assert value["observed_ms"] == venues.ms
    assert D(current["valuation"]["net_after_fees"]) == D(2)
    venues.ms += 300001
    expired = pool(app, headers)
    stale = expired["positions"][0]["valuation"]
    assert stale["state"] == "stale" and stale["price"] is None
    assert stale["observed_ms"] == value["observed_ms"]
    assert expired["valuation"]["net_after_fees"] is None
    assert expired["valuation"]["open_value"] is None
    assert not venues.calls


@pytest.mark.usefixtures("home")
def test_closed_spot_bar_beats_simulated_price_even_when_loss_limits_off(
    workstation, tmp_path, monkeypatch, fresh_keyring
):
    app, headers, venues = workstation
    venues.ms = sizes.NOW_S * 1000
    sizes._rules(
        tmp_path,
        "kraken",
        "SUIUSD",
        min_quantity="0.01",
        min_notional="1",
        quantity_increment="0.001",
        price_increment="0.001",
    )
    sizes._arm(tmp_path, "kraken", "SUIUSD", balance="1000", cap="50")
    csv = sizes._cache(tmp_path, "kraken", "SUIUSD", "9", "10")
    sizes._real_tick(tmp_path, "kraken", csv, monkeypatch)
    # The CLI fixture takes already-closed rows. A still-forming row must
    # never replace the observed close, even if larger and more recent.
    global_loss.record_close(tmp_path, "kraken", "SUIUSD", {"timeframe": "1h"}, sizes._bar(2, "35"))
    assert not global_loss.enabled(tmp_path)
    price = pool(app, headers)["positions"][0]["valuation"]
    assert D(price["price"]) == 10
    assert D(sizes._wallet(tmp_path, "kraken")["recent_fills"][0]["price"]) > 10
    assert price["observed_ms"] == sizes.T0_MS + sizes.HOUR_MS * 2


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_entry_and_held_book_updates_keep_native_bid_and_held_read_out_of_comparison(workstation, provider):
    app, headers, venues = workstation
    venues.poly.no["bids"] = [{"price": "0.14", "size": "100"}]
    fill(app, headers, provider, "test")
    first = pool(app, headers)
    valuation = first["positions"][0]["valuation"]
    assert valuation["state"] == "fresh" and valuation["source"] == "held_bid"
    assert D(valuation["price"]) == (D("0.40") if provider == "kalshi" else D("0.14"))
    assert D(first["valuation"]["net_after_fees"]) == (D("-0.5875") if provider == "kalshi" else D("-1.36"))
    events.command(app, headers, "pause", run_id="test")
    venues.poly.no["bids"] = [{"price": "0.12", "size": "100"}]
    held = events.command(app, headers, "tick", run_id="test", request_id="holding")["last_decision"]
    assert held["status"] == "holding"
    updated = pool(app, headers)["positions"][0]["valuation"]
    assert D(updated["price"]) == (D("0.40") if provider == "kalshi" else D("0.12"))
    assert updated["observed_ms"] > valuation["observed_ms"]
    # A book read only to value the holding is not strategy evidence.
    assert held["comparison"]["books"] == []


def test_cleared_native_bids_invalidate_older_read_without_changing_holdings(workstation):
    app, headers, venues = workstation
    fill(app, headers, "polymarket", "test")
    venues.poly.no["bids"] = []
    held = events.command(app, headers, "tick", run_id="test", request_id="holding")["last_decision"]
    assert held["status"] == "holding"
    position = pool(app, headers)["positions"][0]
    assert position["valuation"]["state"] == "unknown"
    assert position["valuation"]["price"] is None
    assert position["quantity"] == "5"


def test_held_bid_read_under_another_outcome_token_is_unknown_and_not_evidence(workstation, monkeypatch):
    from krellbot.predictions.polymarket import PolymarketPublic

    app, headers, venues = workstation
    fill(app, headers, "polymarket", "test")
    assert pool(app, headers)["positions"][0]["valuation"]["state"] == "fresh"
    events.command(app, headers, "pause", run_id="test")
    read = PolymarketPublic.get_recording_book

    def remapped(self, market_id):
        book, native = read(self, market_id)
        return book, {**native, "no_asset_id": "321"}

    monkeypatch.setattr(PolymarketPublic, "get_recording_book", remapped)
    venues.poly.no["bids"] = [{"price": "0.12", "size": "100"}]
    held = events.command(app, headers, "tick", run_id="test", request_id="holding")["last_decision"]
    assert held["status"] == "holding"
    position = pool(app, headers)["positions"][0]
    assert position["valuation"]["state"] == "unknown" and position["valuation"]["price"] is None
    assert position["quantity"] == "5"
    # The valuation read stays out of this check's evidence, which keeps its own token mapping.
    assert held["comparison"]["books"] == [] and held["comparison"]["native_sha256"]


def test_failed_held_book_read_keeps_the_last_bid_until_it_ages_out(workstation, tmp_path):
    from krellbot.predictions.public_http import PredictionReadError

    app, headers, venues = workstation
    fill(app, headers, "kalshi", "test")
    policy(app, headers, {"USD": "1000"}, age=300)
    last = pool(app, headers)["positions"][0]["valuation"]
    assert last["state"] == "fresh" and global_loss.refusal(tmp_path) is None
    events.command(app, headers, "pause", run_id="test")
    read = venues.get_json_with_metadata

    def unavailable(url):
        if url.split("?")[0].endswith("/orderbook"):
            raise PredictionReadError(503, "prediction_unavailable", "Public market data is unavailable.")
        return read(url)

    venues.get_json_with_metadata = unavailable
    held = events.command(app, headers, "tick", run_id="test", request_id="unavailable")["last_decision"]
    assert held["status"] == "holding"
    # A failed read observed nothing, so it neither replaces nor erases the last bid.
    position = pool(app, headers)["positions"][0]
    assert position["quantity"] == "5" and position["valuation"]["state"] == "fresh"
    assert (position["valuation"]["price"], position["valuation"]["observed_ms"]) == (
        last["price"],
        last["observed_ms"],
    )
    assert global_loss.refusal(tmp_path) is None
    assert not live_gate.freeze_state(tmp_path).engaged
    venues.ms = last["observed_ms"] + 300_000
    held = events.command(app, headers, "tick", run_id="test", request_id="still-unavailable")["last_decision"]
    assert held["status"] == "holding"
    stale = pool(app, headers)["positions"][0]["valuation"]
    assert (stale["state"], stale["price"], stale["observed_ms"]) == ("stale", None, last["observed_ms"])
    assert global_loss.refusal(tmp_path) == "paper_loss_stale"
    assert live_gate.freeze_state(tmp_path).engaged


@pytest.mark.parametrize("status", ["inactive", "closed"])
def test_paused_or_closed_market_keeps_its_last_bid_through_settlement_without_a_freeze(workstation, tmp_path, status):
    app, headers, venues = workstation
    fill(app, headers, "kalshi", "test")
    policy(app, headers, {"USD": "1000"}, age=7200)
    last = pool(app, headers)["positions"][0]["valuation"]
    venues.kalshi.update(status=status, result="")
    held = events.command(app, headers, "tick", run_id="test", request_id="not-open")["last_decision"]
    assert held["status"] == "pending"
    (position,) = pool(app, headers)["positions"]
    assert position["status"] == "pending"
    assert (position["valuation"]["state"], position["valuation"]["price"]) == ("fresh", last["price"])
    assert global_loss.refusal(tmp_path) is None
    venues.ms += 600_000
    venues.kalshi.update(status="finalized", result="yes", settlement_value_dollars="1.0000")
    paid = events.command(app, headers, "tick", run_id="test", request_id="final")["last_decision"]
    assert paid["status"] == "settled"
    settled = pool(app, headers)
    assert settled["positions"] == [] and settled["valuation"]["state"] == "fresh"
    assert global_loss.refusal(tmp_path) is None
    assert not live_gate.freeze_state(tmp_path).engaged


def test_unresolved_outcome_values_nothing_even_with_a_fresh_bid(workstation, tmp_path):
    app, headers, venues = workstation
    fill(app, headers, "kalshi", "test")
    policy(app, headers, {"USD": "1000"}, age=7200)
    venues.kalshi.update(status="finalized", result="yes", settlement_value_dollars="0.5000")
    held = events.command(app, headers, "tick", run_id="test", request_id="disputed")["last_decision"]
    assert held["status"] == "unresolved"
    result = pool(app, headers)
    assert result["status"] == "unresolved" and result["positions"][0]["quantity"] == "5"
    assert result["positions"][0]["valuation"]["state"] == "unknown"
    assert result["valuation"] == {"state": "unknown", "open_value": None, "net_after_fees": None}
    assert global_loss.refusal(tmp_path) == "paper_loss_unknown"
    assert live_gate.freeze_state(tmp_path).engaged


def _event_pool(pool_status, position_status):
    position = {
        "market": "M",
        "owner": "r",
        "side": "yes",
        "quantity": "5",
        "cost_basis": "2",
        "status": position_status,
    }
    return {
        "pool_id": "event:kalshi:r",
        "venue": "kalshi",
        "currency": "USD",
        "status": pool_status,
        "realized_after_fees": "-0.1",
        "open_cost": "2",
        "positions": [position],
    }


@pytest.mark.parametrize(
    ("pool_status", "position_status", "state"),
    [
        ("recorded", "open", "clear"),
        ("recorded", "pending", "clear"),
        ("recorded", "unresolved", "unknown"),
        ("unresolved", "pending", "unknown"),
        ("unchecked", "open", "unknown"),
        ("mismatch", "open", "unknown"),
    ],
)
def test_only_verified_open_or_pending_holdings_take_a_fresh_bid(tmp_path, pool_status, position_status, state):
    now = time.time_ns() // 1_000_000
    global_loss.record_mark(tmp_path, "kalshi", "M", "yes", D("0.4"), now)
    with localcontext() as ctx:
        ctx.prec = 128
        ctx.traps[Inexact] = True
        usage = global_loss._usage(tmp_path, [_event_pool(pool_status, position_status)], "USD", "10", now, 300)
    pools = [_event_pool(pool_status, position_status)]
    global_loss.value_pools(tmp_path, pools)
    assert usage["state"] == state
    assert pools[0]["valuation"]["state"] == ("fresh" if state == "clear" else "unknown")
    if state == "clear":
        assert usage["loss"] == "0.1" and pools[0]["valuation"]["net_after_fees"] == "-0.1"


def test_remaining_lifetime_counts_from_the_observation_and_follows_the_policy_age(workstation, tmp_path):
    app, headers, venues = workstation
    holding(tmp_path)
    mark(tmp_path, venues.ms - 1000, "102")
    assert pool(app, headers)["positions"][0]["valuation"]["fresh_for_ms"] == 299_000
    policy(app, headers, {}, age=60)
    value = pool(app, headers)["positions"][0]["valuation"]
    assert (value["state"], value["fresh_for_ms"]) == ("fresh", 59_000)


def test_unreadable_loss_policy_leaves_current_value_unknown(workstation, tmp_path):
    app, headers, venues = workstation
    holding(tmp_path)
    mark(tmp_path, venues.ms, "102")
    assert pool(app, headers)["valuation"]["state"] == "fresh"
    (tmp_path / "run" / "paper-loss-v1.json").write_text("{")
    value = pool(app, headers)
    assert value["positions"][0]["valuation"]["state"] == "unknown"
    assert value["valuation"] == {"state": "unknown", "open_value": None, "net_after_fees": None}


def test_entry_book_under_another_outcome_token_leaves_the_holding_unvalued(workstation, monkeypatch):
    from krellbot.predictions.polymarket import PolymarketPublic

    app, headers, _ = workstation
    read = PolymarketPublic.get_recording_book

    def remapped(self, market_id):
        book, native = read(self, market_id)
        return book, {**native, "no_asset_id": "321"}

    monkeypatch.setattr(PolymarketPublic, "get_recording_book", remapped)
    assert fill(app, headers, "polymarket", "test")["last_decision"]["status"] == "filled"
    position = pool(app, headers)["positions"][0]
    assert position["quantity"] == "5"
    assert position["valuation"]["state"] == "unknown" and position["valuation"]["price"] is None


def test_crossed_held_book_is_not_a_bid(workstation):
    app, headers, venues = workstation
    fill(app, headers, "polymarket", "test")
    assert pool(app, headers)["positions"][0]["valuation"]["state"] == "fresh"
    events.command(app, headers, "pause", run_id="test")
    # The held NO book now bids above its 0.40 ask.
    venues.poly.no["bids"] = [{"price": "0.45", "size": "100"}]
    held = events.command(app, headers, "tick", run_id="test", request_id="crossed")["last_decision"]
    assert held["status"] == "holding"
    position = pool(app, headers)["positions"][0]
    assert position["quantity"] == "5"
    assert position["valuation"]["state"] == "unknown" and position["valuation"]["price"] is None


def test_value_that_cannot_be_totalled_exactly_reads_unknown_without_failing_the_read(tmp_path):
    now = time.time_ns() // 1_000_000
    global_loss.record_mark(tmp_path, "coinbase", "ETH-USD", "spot", D("1." + "1" * 32), now)
    position = {"market": "ETH-USD", "owner": "eth", "side": "ETH", "quantity": "0." + "3" * 100, "status": "open"}
    pools = [
        {
            "pool_id": "spot:coinbase",
            "venue": "coinbase",
            "currency": "USD",
            "status": "matches",
            "realized_after_fees": "0",
            "open_cost": "1",
            "positions": [{**position, "cost_basis": "1"}],
        }
    ]
    global_loss.value_pools(tmp_path, pools)
    assert pools[0]["valuation"] == {"state": "unknown", "open_value": None, "net_after_fees": None}
    assert pools[0]["positions"][0]["valuation"]["state"] == "unknown"


@contextmanager
def _busy(home, filename):
    yield False


def _break_marks(home, monkeypatch, failure):
    if failure == "busy":
        monkeypatch.setattr(global_loss, "home_file_lock", _busy)
        return
    marks = home / "run" / "observed-marks-v1"
    shutil.rmtree(marks, ignore_errors=True)
    marks.parent.mkdir(parents=True, exist_ok=True)
    marks.write_text("not a directory")


@pytest.mark.parametrize("failure", ["unwritable", "busy"])
def test_without_a_loss_limit_a_failed_mark_write_never_refuses_entry_or_holding(
    workstation, tmp_path, monkeypatch, failure
):
    app, headers, _ = workstation
    _break_marks(tmp_path, monkeypatch, failure)
    assert not global_loss.enabled(tmp_path)
    assert fill(app, headers, "kalshi", "test")["last_decision"]["status"] == "filled"
    held = events.command(app, headers, "tick", run_id="test", request_id="holding")["last_decision"]
    assert held["status"] == "holding"
    assert pool(app, headers)["positions"][0]["valuation"]["state"] == "unknown"
    assert not live_gate.freeze_state(tmp_path).engaged


@pytest.mark.parametrize("check", ["entry", "holding"])
@pytest.mark.parametrize(("failure", "reason"), [("unwritable", "paper_mark_unavailable"), ("busy", "mark_lock_busy")])
def test_with_a_loss_limit_a_failed_mark_write_still_refuses(
    workstation, tmp_path, monkeypatch, check, failure, reason
):
    app, headers, _ = workstation
    policy(app, headers, {"USD": "1000"}, age=300)
    if check == "holding":
        assert fill(app, headers, "kalshi", "test")["last_decision"]["status"] == "filled"
        _break_marks(tmp_path, monkeypatch, failure)
        result = events.command(app, headers, "tick", run_id="test", request_id="holding")
        assert len(result["account"]["positions"]) == 1
    else:
        _break_marks(tmp_path, monkeypatch, failure)
        result = fill(app, headers, "kalshi", "test")
        assert result["account"]["positions"] == []
    assert (result["last_decision"]["status"], result["last_decision"]["reason"]) == ("refused", reason)


def test_event_book_reader_remains_usable_without_comparison_context(workstation):
    from krellbot.application.markets import prediction_providers
    from krellbot.application.prediction_runs import _book

    _, _, venues = workstation
    client = prediction_providers(transport=venues)["kalshi"]
    book, stamp = _book(client, events.config("kalshi"), lambda: venues.ms)
    assert book.executable("sell_yes")[0].price == D("0.4") and stamp == venues.ms


@pytest.mark.parametrize("broken", ["future", "wrong identity", "bad price", "unbounded"])
def test_malformed_mark_cannot_fabricate_a_valuation(workstation, tmp_path, broken):
    app, headers, venues = workstation
    holding(tmp_path)
    path = global_loss._mark_path(tmp_path, ["coinbase", "ETH-USD", "spot"])
    mark(tmp_path, venues.ms, "103")
    raw = json.loads(path.read_bytes())
    if broken == "future":
        raw["at_ms"] += 1
    elif broken == "wrong identity":
        raw["key"][1] = "BTC-USD"
    elif broken == "unbounded":
        raw["price"] = "1e100000000"
    else:
        raw["price"] = "NaN"
    path.write_text(json.dumps(raw))
    result = pool(app, headers)
    assert result["valuation"]["state"] == "unknown"
    assert result["valuation"]["net_after_fees"] is None
