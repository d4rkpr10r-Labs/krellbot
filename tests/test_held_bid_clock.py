"""A held event position takes its value only from a bid read during the contract's trading hours (ADR 1173)."""

import json
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from krellbot.application import global_loss
from tests import test_prediction_market_workflow as pm
from tests.test_observed_paper_prices import _break_marks, pool
from tests.test_paper_global_loss import PATH, call, policy

workstation = pm.workstation
venues = pytest.mark.parametrize(("provider", "unit", "side"), [("kalshi", "USD", "yes"), ("polymarket", "pUSD", "no")])
AGE_MS = 120_000  # The age policy() saves.
KEY = ("kalshi", "M", "yes")


def _clock(fixture, provider, field, at):
    stamp = datetime.fromtimestamp(at / 1000, timezone.utc).isoformat().replace("+00:00", "Z")
    if provider == "kalshi":
        fixture.kalshi[field + "_time"] = stamp
    else:
        fixture.poly.row[{"open": "startDate", "close": "endDate"}[field]] = stamp


def _begin(workstation, provider, unit):
    app, headers, _ = workstation
    policy(app, headers, {unit: "8"})
    config = pm.config(provider)
    pm.command(app, headers, "arm", **config)

    def tick(request):
        return pm.command(app, headers, "tick", run_id=config["run_id"], request_id=request)

    first = tick("first")
    assert first["last_decision"]["status"] == "filled"
    assert _loss(workstation, unit) == ("clear", False)
    return tick, first["account"], _valuation(workstation)


def _valuation(workstation):
    return pool(*workstation[:2])["positions"][0]["valuation"]


def _loss(workstation, unit):
    app, headers, _ = workstation
    body = call(app, PATH, headers)[2]
    return body["usage"][unit]["state"], body["frozen"]


def _settles(workstation, provider, tick, account):
    """A final pays the holding once, whatever its mark reads and even under an entry freeze."""
    _, _, fixture = workstation
    if provider == "kalshi":
        fixture.kalshi.update(status="finalized", result="yes", settlement_value_dollars="1.0000")
    else:
        fixture.poly.row.update(closed=True, outcomePrices='["1","0"]', umaResolutionStatus="resolved")
    paid = tick("settle")
    assert paid["last_decision"]["status"] == "settled"
    assert Decimal(paid["account"]["cash"]) == Decimal(account["cash"]) + 5
    assert tick("repeat")["account"]["cash"] == paid["account"]["cash"]


@venues
def test_a_listing_still_open_after_its_close_cannot_renew_the_held_bid(workstation, provider, unit, side):
    _, _, fixture = workstation
    tick, account, last = _begin(workstation, provider, unit)
    _clock(fixture, provider, "close", fixture.ms + 1000)
    held = tick("after-close")
    assert held["last_decision"]["status"] == "holding"
    assert (held["account"]["cash"], held["account"]["orders"]) == (account["cash"], account["orders"])
    # The last bid read during trading hours stays until it ages out, as a closed market's does (ADR 0606).
    value = _valuation(workstation)
    assert (value["state"], value["price"], value["observed_ms"]) == ("fresh", last["price"], last["observed_ms"])
    assert _loss(workstation, unit) == ("clear", False)
    fixture.ms = last["observed_ms"] + AGE_MS + 1
    assert tick("aged")["last_decision"]["status"] == "holding"
    assert _valuation(workstation)["state"] == "stale"
    assert _loss(workstation, unit) == ("stale", True)
    _settles(workstation, provider, tick, account)


@venues
def test_a_postponed_opening_leaves_the_holding_unvalued_until_trading_opens(workstation, provider, unit, side):
    _, _, fixture = workstation
    tick, account, _ = _begin(workstation, provider, unit)
    opening = fixture.ms + 30_000
    _clock(fixture, provider, "open", opening)
    assert tick("postponed")["last_decision"]["status"] == "holding"
    # The bid read at the fill now falls before the opening, like the book this check read.
    value = _valuation(workstation)
    assert (value["state"], value["price"], value["observed_ms"]) == ("unknown", None, None)
    assert _loss(workstation, unit) == ("unknown", True)
    # The first book read once trading opens prices the holding again. The freeze waits for a release (ADR 0604).
    fixture.ms = opening
    assert tick("opened")["last_decision"]["status"] == "holding"
    value = _valuation(workstation)
    assert value["state"] == "fresh" and value["observed_ms"] > opening
    assert _loss(workstation, unit) == ("clear", True)
    _settles(workstation, provider, tick, account)


@venues
def test_a_cached_bid_read_after_the_close_reads_unknown_after_the_next_check(
    workstation, tmp_path, provider, unit, side
):
    _, _, fixture = workstation
    tick, account, last = _begin(workstation, provider, unit)
    close = fixture.ms + 1000
    _clock(fixture, provider, "close", close)
    # An earlier release priced the holding from a book read at or after the close.
    fixture.ms = close
    key = [provider, pm.config(provider)["market_id"], side]
    global_loss.record_mark(tmp_path, *key, Decimal(last["price"]), close)
    assert _valuation(workstation)["state"] == "fresh"
    assert tick("recheck")["last_decision"]["status"] == "holding"
    value = _valuation(workstation)
    assert (value["state"], value["price"], value["observed_ms"]) == ("unknown", None, None)
    assert _loss(workstation, unit) == ("unknown", True)
    # Still the one v1 file per mark that every release reads, now without a price.
    path = global_loss._mark_path(tmp_path, key)
    assert json.loads(path.read_bytes()) == {"key": key, "price": None, "at_ms": close}
    assert [p.name for p in path.parent.iterdir()] == [path.name]
    _settles(workstation, provider, tick, account)


@venues
def test_a_market_record_older_than_the_position_cannot_renew_the_held_bid(
    workstation, monkeypatch, provider, unit, side
):
    from krellbot.predictions.kalshi import KalshiPublic
    from krellbot.predictions.polymarket import PolymarketPublic

    _, _, fixture = workstation
    tick, _, last = _begin(workstation, provider, unit)
    _clock(fixture, provider, "close", fixture.ms + 1000)

    def delayed(market):
        # A late copy of a record taken before the position's last one, still showing the longer hours.
        return replace(market, observed_at_ms=pm.NOW, close_ts_ms=pm.NOW + 86_400_000)

    if provider == "kalshi":
        read = KalshiPublic.get_paper_market
        monkeypatch.setattr(KalshiPublic, "get_paper_market", lambda client, market: delayed(read(client, market)))
    else:
        read_pair = PolymarketPublic.get_recording_market

        def late(client, market_id):
            market, native = read_pair(client, market_id)
            return delayed(market), native

        monkeypatch.setattr(PolymarketPublic, "get_recording_market", late)
    assert tick("delayed")["last_decision"]["status"] == "holding"
    value = _valuation(workstation)
    assert (value["price"], value["observed_ms"]) == (last["price"], last["observed_ms"])


def _unwritable(path, data, mode=0o600):
    raise PermissionError("read-only marks")


@pytest.mark.parametrize(("failure", "reason"), [("unwritable", "paper_mark_unavailable"), ("busy", "mark_lock_busy")])
def test_with_a_loss_limit_a_withdrawal_that_cannot_be_saved_refuses_the_check(
    workstation, tmp_path, monkeypatch, failure, reason
):
    _, _, fixture = workstation
    tick, _, last = _begin(workstation, "kalshi", "USD")
    close = fixture.ms + 1000
    _clock(fixture, "kalshi", "close", close)
    fixture.ms = close
    global_loss.record_mark(tmp_path, "kalshi", pm.config("kalshi")["market_id"], "yes", Decimal(last["price"]), close)
    if failure == "busy":
        _break_marks(tmp_path, monkeypatch, "busy")
    else:
        monkeypatch.setattr(global_loss, "atomic_write", _unwritable)
    refused = tick("recheck")
    assert (refused["last_decision"]["status"], refused["last_decision"]["reason"]) == ("refused", reason)
    assert [p["quantity"] for p in refused["account"]["positions"]] == ["5"]


def test_without_a_loss_limit_a_check_waits_for_a_busy_mark_lock_only_once(workstation, monkeypatch):
    app, headers, _ = workstation
    config = pm.config("kalshi")
    pm.command(app, headers, "arm", **config)
    assert pm.command(app, headers, "tick", run_id=config["run_id"], request_id="first")["last_decision"]["status"] == (
        "filled"
    )
    waits = []

    @contextmanager
    def busy(home, filename):
        waits.append(filename)
        yield False

    monkeypatch.setattr(global_loss, "home_file_lock", busy)
    held = pm.command(app, headers, "tick", run_id=config["run_id"], request_id="busy")
    assert held["last_decision"]["status"] == "holding"
    assert waits == [".observed-marks.lock"]


def test_withdrawing_keeps_a_bid_read_within_the_hours_byte_for_byte(tmp_path):
    global_loss.record_mark(tmp_path, *KEY, Decimal("0.310"), 110)
    path = global_loss._mark_path(tmp_path, list(KEY))
    global_loss.withdraw_mark(tmp_path, *KEY, 100, 150)
    assert path.read_bytes() == b'{"at_ms": 110, "key": ["kalshi", "M", "yes"], "price": "0.310"}'
    assert global_loss.read_mark(tmp_path, *KEY, now_ms=160, age=300) == ("fresh", Decimal("0.310"), 110)


@pytest.mark.parametrize("stamp", [99, 150, 151])
def test_a_withdrawn_bid_comes_back_only_with_a_newer_read(tmp_path, stamp):
    global_loss.record_mark(tmp_path, *KEY, Decimal("0.31"), stamp)
    global_loss.withdraw_mark(tmp_path, *KEY, 100, 150)
    assert global_loss.read_mark(tmp_path, *KEY, now_ms=200, age=300) == ("unknown", None, None)
    global_loss.record_mark(tmp_path, *KEY, Decimal("0.32"), stamp - 1)
    assert global_loss.read_mark(tmp_path, *KEY, now_ms=200, age=300) == ("unknown", None, None)
    global_loss.record_mark(tmp_path, *KEY, Decimal("0.33"), stamp + 1)
    assert global_loss.read_mark(tmp_path, *KEY, now_ms=200, age=300) == ("fresh", Decimal("0.33"), stamp + 1)


def test_withdrawing_needs_the_mark_lock_and_leaves_no_mark_where_none_was(tmp_path, monkeypatch):
    global_loss.withdraw_mark(tmp_path, *KEY, 100, 150)
    assert not (tmp_path / "run" / "observed-marks-v1").exists()
    _break_marks(tmp_path, monkeypatch, "busy")
    with pytest.raises(ValueError, match="mark_lock_busy"):
        global_loss.withdraw_mark(tmp_path, *KEY, 100, 150)
