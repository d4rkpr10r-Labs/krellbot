"""A held event position takes its value only from a bid read during its trading hours (ADR 1173).

On Kalshi they end at the close time. On Polymarket they last while the market accepts orders, also after ``endDate``.
"""

import json
import math
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from krellbot.application import global_loss, live_gate
from krellbot.predictions.public_http import PredictionReadError
from tests import test_prediction_market_workflow as pm
from tests.test_observed_paper_prices import _break_marks, pool
from tests.test_paper_global_loss import PATH, call, policy

workstation = pm.workstation
venues = pytest.mark.parametrize(("provider", "unit", "side"), [("kalshi", "USD", "yes"), ("polymarket", "pUSD", "no")])
kalshi = pytest.mark.parametrize(("provider", "unit", "side"), [("kalshi", "USD", "yes")])
AGE_MS = 120_000  # The age policy() saves.
# The fixture adds a second to its clock per request. A holding check's book carries a time this much past the clock
# the check starts from, and its market record an earlier one: Kalshi makes one request for each, Polymarket two.
BOOK_MS = {"kalshi": 2000, "polymarket": 3000}
KEY = ("kalshi", "M", "yes")
HOURS = (100, 150)


def _clock(fixture, provider, field, at):
    stamp = datetime.fromtimestamp(at / 1000, timezone.utc).isoformat().replace("+00:00", "Z")
    if provider == "kalshi":
        fixture.kalshi[field + "_time"] = stamp
    else:
        fixture.poly.row[{"open": "startDate", "close": "endDate"}[field]] = stamp


def _close_listing(fixture, provider):
    if provider == "kalshi":
        fixture.kalshi["status"] = "closed"
    else:
        fixture.poly.row["closed"] = True


def _fail_book_reads(fixture):
    read = fixture.get_json

    def missing(url):
        if url.split("?")[0].endswith(("/orderbook", "/book")):
            raise PredictionReadError(404, "prediction_not_found", "The market data was not found.")
        return read(url)

    fixture.get_json = missing


def _empty_held_bids(fixture, provider):
    if provider == "polymarket":
        fixture.poly.no["bids"] = []
        return
    read = fixture.get_json

    def emptied(url):
        body = read(url)
        if url.split("?")[0].endswith("/orderbook"):
            return {"orderbook_fp": {"yes_dollars": [], "no_dollars": [["0.5000", "20.00"]]}}
        return body

    fixture.get_json = emptied


def _loss_check_whenever_the_mark_lock_is_released(monkeypatch, home):
    """Run the real loss gate each time a mark write lets go of its lock, as another process may then."""
    lock = global_loss.home_file_lock

    @contextmanager
    def released(path, filename, **kwargs):
        with lock(path, filename, **kwargs) as acquired:
            yield acquired
        live_gate.check_paper_loss(home)

    monkeypatch.setattr(global_loss, "home_file_lock", released)


def _unwritable(path, data, mode=0o600):
    raise PermissionError("read-only marks")


def _begin(workstation, provider, unit, limit="8"):
    app, headers, _ = workstation
    policy(app, headers, {unit: limit})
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


@kalshi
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
def test_after_the_close_a_book_without_a_usable_bid_makes_the_holding_unknown(workstation, provider, unit, side):
    _, _, fixture = workstation
    tick, account, _ = _begin(workstation, provider, unit)
    _clock(fixture, provider, "close", fixture.ms + 1000)
    _empty_held_bids(fixture, provider)
    assert tick("emptied")["last_decision"]["status"] == "holding"
    value = _valuation(workstation)
    assert (value["state"], value["price"]) == ("unknown", None)
    assert _loss(workstation, unit) == ("unknown", True)
    _settles(workstation, provider, tick, account)


@kalshi
def test_a_book_read_exactly_at_the_close_cannot_renew_the_held_bid(workstation, provider, unit, side):
    _, _, fixture = workstation
    tick, _, last = _begin(workstation, provider, unit)
    _clock(fixture, provider, "close", fixture.ms + BOOK_MS[provider])
    assert tick("book-at-close")["last_decision"]["status"] == "holding"
    value = _valuation(workstation)
    assert (value["state"], value["price"], value["observed_ms"]) == ("fresh", last["price"], last["observed_ms"])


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
def test_a_market_record_read_before_the_opening_cannot_renew_the_held_bid(workstation, provider, unit, side):
    _, _, fixture = workstation
    tick, _, _ = _begin(workstation, provider, unit)
    # The next check reads its market record before this opening and its book exactly at it.
    _clock(fixture, provider, "open", fixture.ms + BOOK_MS[provider])
    assert tick("record-early")["last_decision"]["status"] == "holding"
    value = _valuation(workstation)
    assert (value["state"], value["price"], value["observed_ms"]) == ("unknown", None, None)


@venues
def test_a_check_after_a_later_opening_replaces_the_held_bid_without_an_unknown_moment(
    workstation, tmp_path, monkeypatch, provider, unit, side
):
    _, _, fixture = workstation
    tick, _, last = _begin(workstation, provider, unit)
    # The opening moves to just after the last bid, and the next check reads after it.
    _clock(fixture, provider, "open", last["observed_ms"] + 1000)
    _loss_check_whenever_the_mark_lock_is_released(monkeypatch, tmp_path)
    assert tick("opened")["last_decision"]["status"] == "holding"
    value = _valuation(workstation)
    assert value["state"] == "fresh" and value["observed_ms"] > last["observed_ms"]
    assert not live_gate.freeze_state(tmp_path).engaged
    assert _loss(workstation, unit) == ("clear", False)


@kalshi
@pytest.mark.parametrize("check", ["open", "closed", "failed_read"])
def test_a_cached_bid_read_at_the_close_reads_unknown_after_the_next_check(
    workstation, tmp_path, provider, unit, side, check
):
    _, _, fixture = workstation
    tick, account, last = _begin(workstation, provider, unit)
    close = fixture.ms + 1000
    _clock(fixture, provider, "close", close)
    # An earlier release priced the holding from a book read at the close.
    fixture.ms = close
    key = [provider, pm.config(provider)["market_id"], side]
    global_loss.record_mark(tmp_path, *key, Decimal(last["price"]), close)
    assert _valuation(workstation)["state"] == "fresh"
    # The next check withdraws it, whether the listing still reads open, now reads closed, or its book cannot be read.
    if check == "closed":
        _close_listing(fixture, provider)
    elif check == "failed_read":
        _fail_book_reads(fixture)
    assert tick("recheck")["last_decision"]["status"] == ("pending" if check == "closed" else "holding")
    value = _valuation(workstation)
    assert (value["state"], value["price"], value["observed_ms"]) == ("unknown", None, None)
    assert _loss(workstation, unit) == ("unknown", True)
    # Still the one v1 file per mark that every release reads, now without a price.
    path = global_loss._mark_path(tmp_path, key)
    assert json.loads(path.read_bytes()) == {"key": key, "price": None, "at_ms": close}
    assert [p.name for p in path.parent.iterdir()] == [path.name]
    _settles(workstation, provider, tick, account)


@kalshi
def test_an_earlier_close_reported_as_closed_withdraws_the_bid_read_at_or_after_it(workstation, provider, unit, side):
    _, _, fixture = workstation
    tick, account, last = _begin(workstation, provider, unit)
    _clock(fixture, provider, "close", last["observed_ms"])
    _close_listing(fixture, provider)
    assert tick("closed-early")["last_decision"]["status"] == "pending"
    value = _valuation(workstation)
    assert (value["state"], value["price"], value["observed_ms"]) == ("unknown", None, None)
    assert _loss(workstation, unit) == ("unknown", True)
    _settles(workstation, provider, tick, account)


def test_a_polymarket_bid_read_after_end_date_renews_while_the_market_accepts_orders(workstation, tmp_path):
    app, headers, fixture = workstation
    tick, _, last = _begin(workstation, "polymarket", "pUSD")
    end = fixture.ms + 1000
    _clock(fixture, "polymarket", "close", end)
    # Every later check reads after endDate, and the market still accepts orders.
    assert tick("after-end")["last_decision"]["status"] == "holding"
    value = _valuation(workstation)
    assert value["state"] == "fresh" and value["observed_ms"] > end
    # Past the age the bid read before endDate would have reached, the holding is still priced.
    fixture.ms = last["observed_ms"] + AGE_MS + 1000
    assert tick("past-age")["last_decision"]["status"] == "holding"
    value = _valuation(workstation)
    assert value["state"] == "fresh" and value["observed_ms"] > last["observed_ms"] + AGE_MS
    assert _loss(workstation, "pUSD") == ("clear", False)
    assert not live_gate.freeze_state(tmp_path).engaged
    # Under the limit, entries stay open: another run still buys.
    other = pm.config("kalshi")
    pm.command(app, headers, "arm", **other)
    bought = pm.command(app, headers, "tick", run_id=other["run_id"], request_id="other")
    assert bought["last_decision"]["status"] == "filled"


def test_a_polymarket_bid_that_collapses_after_end_date_breaches_the_loss_limit(workstation, tmp_path):
    _, _, fixture = workstation
    tick, _, _ = _begin(workstation, "polymarket", "pUSD", limit="1")
    _clock(fixture, "polymarket", "close", fixture.ms + 1000)
    fixture.poly.no["bids"] = [{"price": "0.05", "size": "1"}]
    assert tick("collapsed")["last_decision"]["status"] == "holding"
    value = _valuation(workstation)
    assert (value["state"], value["price"]) == ("fresh", "0.05")
    assert _loss(workstation, "pUSD") == ("breach", True)
    assert live_gate.freeze_state(tmp_path).engaged


def test_once_a_polymarket_market_stops_accepting_orders_its_last_bid_ages_out(workstation):
    _, _, fixture = workstation
    tick, account, _ = _begin(workstation, "polymarket", "pUSD")
    end = fixture.ms + 1000
    _clock(fixture, "polymarket", "close", end)
    assert tick("after-end")["last_decision"]["status"] == "holding"
    renewed = _valuation(workstation)
    assert renewed["state"] == "fresh" and renewed["observed_ms"] > end
    # No book is read once orders stop, and the bid read after endDate stays until it ages out (ADR 0606).
    fixture.poly.row["acceptingOrders"] = False
    assert tick("stopped")["last_decision"]["status"] == "pending"
    value = _valuation(workstation)
    assert (value["state"], value["price"], value["observed_ms"]) == ("fresh", renewed["price"], renewed["observed_ms"])
    assert _loss(workstation, "pUSD") == ("clear", False)
    fixture.ms = renewed["observed_ms"] + AGE_MS + 1000
    assert tick("aged")["last_decision"]["status"] == "pending"
    assert _valuation(workstation)["state"] == "stale"
    assert _loss(workstation, "pUSD") == ("stale", True)
    _settles(workstation, "polymarket", tick, account)


@pytest.mark.parametrize("check", ["not_accepting_orders", "closed", "failed_read"])
def test_an_earlier_polymarket_end_date_never_withdraws_the_bid_saved_at_the_fill(workstation, check):
    _, _, fixture = workstation
    tick, _, last = _begin(workstation, "polymarket", "pUSD")
    _clock(fixture, "polymarket", "close", last["observed_ms"])
    if check == "not_accepting_orders":
        fixture.poly.row["acceptingOrders"] = False
    elif check == "closed":
        _close_listing(fixture, "polymarket")
    else:
        _fail_book_reads(fixture)
    assert tick("recheck")["last_decision"]["status"] == ("holding" if check == "failed_read" else "pending")
    value = _valuation(workstation)
    assert (value["state"], value["price"], value["observed_ms"]) == ("fresh", last["price"], last["observed_ms"])
    assert _loss(workstation, "pUSD") == ("clear", False)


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


def test_a_check_takes_the_mark_lock_once_to_save_a_bid_and_not_when_nothing_changes(workstation, monkeypatch):
    app, headers, fixture = workstation
    config = pm.config("kalshi")
    pm.command(app, headers, "arm", **config)

    def tick(request):
        return pm.command(app, headers, "tick", run_id=config["run_id"], request_id=request)

    assert tick("first")["last_decision"]["status"] == "filled"
    lock, holds = global_loss.home_file_lock, []

    @contextmanager
    def counted(home, filename, **kwargs):
        with lock(home, filename, **kwargs) as acquired:
            holds.append(acquired)
            yield acquired

    monkeypatch.setattr(global_loss, "home_file_lock", counted)
    assert tick("holding")["last_decision"]["status"] == "holding"
    assert holds == [True]
    # A closed listing reads no book, and its bid was read within the hours: nothing to save.
    _close_listing(fixture, "kalshi")
    assert tick("closed")["last_decision"]["status"] == "pending"
    assert holds == [True]


@pytest.mark.parametrize(("stamp", "hours"), [(100, HOURS), (110, HOURS), (10**13, (100, math.inf))])
def test_withdrawing_keeps_a_bid_read_within_the_hours_byte_for_byte(tmp_path, stamp, hours):
    global_loss.record_mark(tmp_path, *KEY, Decimal("0.310"), stamp)
    path = global_loss._mark_path(tmp_path, list(KEY))
    global_loss.record_mark(tmp_path, *KEY, None, None, hours=hours)
    assert path.read_bytes() == b'{"at_ms": %d, "key": ["kalshi", "M", "yes"], "price": "0.310"}' % stamp
    assert global_loss.read_mark(tmp_path, *KEY, now_ms=stamp + 10, age=300) == ("fresh", Decimal("0.310"), stamp)


@pytest.mark.parametrize(("stamp", "hours"), [(99, HOURS), (150, HOURS), (151, HOURS), (99, (100, math.inf))])
def test_a_withdrawn_bid_comes_back_only_with_a_read_at_its_time_or_later(tmp_path, stamp, hours):
    global_loss.record_mark(tmp_path, *KEY, Decimal("0.31"), stamp)
    global_loss.record_mark(tmp_path, *KEY, None, None, hours=hours)
    assert global_loss.read_mark(tmp_path, *KEY, now_ms=200, age=300) == ("unknown", None, None)
    global_loss.record_mark(tmp_path, *KEY, Decimal("0.32"), stamp - 1)
    assert global_loss.read_mark(tmp_path, *KEY, now_ms=200, age=300) == ("unknown", None, None)
    global_loss.record_mark(tmp_path, *KEY, Decimal("0.33"), stamp)
    assert global_loss.read_mark(tmp_path, *KEY, now_ms=200, age=300) == ("fresh", Decimal("0.33"), stamp)


def test_an_older_read_within_the_hours_still_withdraws_a_bid_read_after_them(tmp_path):
    global_loss.record_mark(tmp_path, *KEY, Decimal("0.31"), 160)
    # The older read cannot replace the cached bid, but it goes in the same lock hold.
    global_loss.record_mark(tmp_path, *KEY, Decimal("0.30"), 140, hours=HOURS)
    path = global_loss._mark_path(tmp_path, list(KEY))
    assert json.loads(path.read_bytes()) == {"key": list(KEY), "price": None, "at_ms": 160}


def test_withdrawing_never_rewrites_another_key_or_an_unknown_mark(tmp_path, monkeypatch):
    path = global_loss._mark_path(tmp_path, list(KEY))
    path.parent.mkdir(parents=True)
    other = b'{"at_ms": 160, "key": ["kalshi", "N", "yes"], "price": "0.31"}'
    path.write_bytes(other)
    global_loss.record_mark(tmp_path, *KEY, None, None, hours=HOURS)
    assert path.read_bytes() == other
    unknown = b'{"at_ms": 160, "key": ["kalshi", "M", "yes"], "price": null}'
    path.write_bytes(unknown)
    monkeypatch.setattr(global_loss, "atomic_write", _unwritable)
    global_loss.record_mark(tmp_path, *KEY, None, None, hours=HOURS)
    global_loss.record_mark(tmp_path, *KEY, Decimal("0.30"), 140, hours=HOURS)
    assert path.read_bytes() == unknown


def test_withdrawing_takes_the_mark_lock_only_for_a_bid_it_withdraws(tmp_path, monkeypatch):
    global_loss.record_mark(tmp_path, *KEY, Decimal("0.31"), 120)
    elsewhere = tmp_path / "elsewhere"
    _break_marks(tmp_path, monkeypatch, "busy")
    # Nothing cached, or a bid read within the hours: nothing to withdraw, so no lock and no mark made.
    global_loss.record_mark(elsewhere, *KEY, None, None, hours=HOURS)
    assert not elsewhere.exists()
    global_loss.record_mark(tmp_path, *KEY, None, None, hours=HOURS)
    with pytest.raises(ValueError, match="mark_lock_busy"):
        global_loss.record_mark(tmp_path, *KEY, None, None, hours=(130, 150))
