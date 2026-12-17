"""An open ledger position can outlast its contract's trading window."""

from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from krellbot.application import global_loss, live_gate
from tests import test_prediction_market_workflow as pm
from tests.test_observed_paper_prices import pool
from tests.test_paper_global_loss import PATH, call, policy

workstation = pm.workstation
venues = pytest.mark.parametrize(("provider", "unit"), [("kalshi", "USD"), ("polymarket", "pUSD")])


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
    assert pool(app, headers)["positions"][0]["valuation"]["state"] == "fresh"
    assert not call(app, PATH, headers)[2]["frozen"]
    return tick, first["account"]


def _unpriced(workstation, unit):
    app, headers, _ = workstation
    item = pool(app, headers)
    (position,) = item["positions"]
    assert position["quantity"] == "5" and position["status"] == "open"
    mark = position["valuation"]
    assert mark["state"] == "unknown" and mark["price"] is None and mark["fresh_for_ms"] == 0
    assert item["valuation"]["net_after_fees"] is item["valuation"]["open_value"] is None
    report = call(app, PATH, headers)[2]
    assert report["usage"][unit] == {"state": "unknown", "loss": None}
    return report["frozen"]


@venues
@pytest.mark.parametrize(("field", "offset"), [("close", 0), ("open", 30000), ("open", 2000), ("close", 2000)])
def test_active_status_cannot_extend_market_or_quote_hours(workstation, provider, unit, field, offset):
    _, _, fixture = workstation
    tick, account = _begin(workstation, provider, unit)
    _clock(fixture, provider, field, fixture.ms + offset)
    held = tick("recheck")
    assert held["last_decision"]["status"] == "holding"
    assert held["account"]["cash"] == account["cash"] and held["account"]["orders"] == account["orders"]
    assert _unpriced(workstation, unit)

    # A corrected final observation can still pay the original holding under freeze.
    _clock(fixture, provider, "open", pm.NOW - 1000)
    _clock(fixture, provider, "close", fixture.ms)
    if provider == "kalshi":
        fixture.kalshi.update(status="finalized", result="yes", settlement_value_dollars="1.0000")
    else:
        fixture.poly.row.update(closed=True, outcomePrices='["1","0"]', umaResolutionStatus="resolved")
    paid = tick("settle")
    assert paid["last_decision"]["status"] == "settled"
    assert Decimal(paid["account"]["cash"]) == Decimal(account["cash"]) + 5
    assert tick("confirm")["account"]["cash"] == paid["account"]["cash"]


@venues
def test_cached_bid_lifetime_ends_at_close_without_another_lookup(workstation, tmp_path, provider, unit):
    app, headers, fixture = workstation
    close = fixture.ms + 30000
    _clock(fixture, provider, "close", close)
    _begin(workstation, provider, unit)
    calls = len(fixture.calls)
    fixture.ms = close - 1
    assert pool(app, headers)["positions"][0]["valuation"]["fresh_for_ms"] == 1
    fixture.ms = close
    assert not _unpriced(workstation, unit)  # Reports have no side effects.
    live_gate.check_paper_loss(tmp_path)
    assert live_gate.freeze_state(tmp_path).engaged
    assert len(fixture.calls) == calls


@venues
def test_unreadable_market_clock_retires_previous_bid(workstation, provider, unit, monkeypatch):
    from krellbot.predictions.kalshi import KalshiPublic
    from krellbot.predictions.polymarket import PolymarketPublic

    tick, account = _begin(workstation, provider, unit)
    if provider == "kalshi":
        original = KalshiPublic.get_paper_market

        def stale(*args):
            return replace(original(*args), observed_at_ms=pm.NOW - 61000)

        monkeypatch.setattr(KalshiPublic, "get_paper_market", stale)
    else:
        original = PolymarketPublic.get_recording_market

        def stale(*args):
            market, ids = original(*args)
            return replace(market, observed_at_ms=pm.NOW - 61000), ids

        monkeypatch.setattr(PolymarketPublic, "get_recording_market", stale)
    held = tick("bad-clock")
    assert held["last_decision"]["reason"] == "stale_market"
    assert held["account"] == account
    assert _unpriced(workstation, unit)


def test_preopening_polymarket_book_clears_a_newer_cached_bid(workstation):
    _, _, fixture = workstation
    tick, _ = _begin(workstation, "polymarket", "pUSD")
    _clock(fixture, "polymarket", "open", fixture.ms - 1000)
    fixture.pinned_token_times[fixture.poly.no["asset_id"]] = pm.NOW
    assert tick("late-book")["last_decision"]["status"] == "holding"
    assert _unpriced(workstation, "pUSD")


@venues
def test_legacy_cached_bid_needs_a_verified_recheck(workstation, tmp_path, provider, unit):
    tick, _ = _begin(workstation, provider, unit)
    config = pm.config(provider)
    side = "yes" if provider == "kalshi" else "no"
    key = [provider, config["market_id"], side]
    stamp = workstation[2].ms
    global_loss.record_mark(tmp_path, *key, Decimal("0.50"), stamp)
    assert not _unpriced(workstation, unit)
    assert tick("recover")["last_decision"]["status"] == "holding"
    assert pool(*workstation[:2])["positions"][0]["valuation"]["state"] == "fresh"


@venues
def test_slow_book_lookup_can_expire_the_market_observation(workstation, provider, unit, monkeypatch):
    _, _, fixture = workstation
    tick, _ = _begin(workstation, provider, unit)
    read = fixture.get_json
    delayed = False

    def slow(url):
        nonlocal delayed
        if not delayed and ("/orderbook" in url or "/book?" in url):
            fixture.ms += 61000
            delayed = True
        return read(url)

    monkeypatch.setattr(fixture, "get_json", slow)
    assert tick("slow")["last_decision"]["status"] == "holding"
    assert delayed and _unpriced(workstation, unit)


def test_competing_hours_and_an_older_quote_cannot_keep_the_previous_deadline(workstation):
    app, headers, fixture = workstation
    tick, _ = _begin(workstation, "polymarket", "pUSD")
    previous = pool(app, headers)["positions"][0]["valuation"]["observed_ms"]
    close = fixture.ms + 30000
    _clock(fixture, "polymarket", "close", close)
    fixture.pinned_token_times[fixture.poly.no["asset_id"]] = previous - 1
    held = tick("competing-hours")
    assert held["last_decision"]["status"] == "holding"
    assert _unpriced(workstation, "pUSD")
    fixture.ms = close
    assert _unpriced(workstation, "pUSD")


def test_replayed_market_terms_cannot_extend_a_newer_close(workstation, monkeypatch):
    from krellbot.predictions.kalshi import KalshiPublic

    _, _, fixture = workstation
    _clock(fixture, "kalshi", "close", fixture.ms + 30000)
    tick, _ = _begin(workstation, "kalshi", "USD")
    read = KalshiPublic.get_paper_market

    def delayed(*args):
        return replace(read(*args), observed_at_ms=pm.NOW, close_ts_ms=pm.NOW + 100000)

    monkeypatch.setattr(KalshiPublic, "get_paper_market", delayed)
    assert tick("earlier-market")["last_decision"]["status"] == "holding"
    assert _unpriced(workstation, "USD")


@pytest.mark.parametrize("market_at", [99, 100])
def test_newer_quote_cannot_extend_session_with_older_or_same_time_terms(tmp_path, market_at):
    key = ("polymarket", "123", "no")
    global_loss.record_mark(tmp_path, *key, Decimal("0.31"), 110, window=(0, 150, 100))
    assert global_loss.read_mark(tmp_path, *key, now_ms=149, age=300)[0] == "fresh"
    for stamp in (120, 130):
        global_loss.record_mark(tmp_path, *key, Decimal("0.35"), stamp, window=(0, 200, market_at))
        assert global_loss.read_mark(tmp_path, *key, now_ms=151, age=300) == ("unknown", None, None)
    global_loss.record_mark(tmp_path, *key, Decimal("0.34"), 155, window=(0, 200, 152))
    assert global_loss.read_mark(tmp_path, *key, now_ms=156, age=300) == ("fresh", Decimal("0.34"), 155)


def test_identical_replayed_hours_cannot_roll_back_the_market_clock(tmp_path):
    key = ("kalshi", "123", "yes")
    global_loss.record_mark(tmp_path, *key, Decimal("0.31"), 110, window=(0, 150, 100))
    global_loss.record_mark(tmp_path, *key, Decimal("0.32"), 111, window=(0, 150, 90))
    global_loss.record_mark(tmp_path, *key, Decimal("0.35"), 120, window=(0, 200, 99))
    assert global_loss.read_mark(tmp_path, *key, now_ms=151, age=300) == ("unknown", None, None)


@pytest.mark.parametrize("failed_read", [True, False])
def test_missing_or_delayed_depth_cannot_erase_verified_terms(tmp_path, failed_read):
    key = ("kalshi", "123", "yes")
    global_loss.record_mark(tmp_path, *key, Decimal("0.31"), 110, window=(0, 150, 100))
    if failed_read:
        global_loss.record_mark(tmp_path, *key, None, 120)
        assert global_loss.read_mark(tmp_path, *key, now_ms=121, age=300)[0] == "unknown"
    else:
        global_loss.record_mark(tmp_path, *key, Decimal("0.38"), 109, window=(0, 150, 120))
        assert global_loss.read_mark(tmp_path, *key, now_ms=121, age=300) == ("fresh", Decimal("0.31"), 110)
    observed_at = 99 if failed_read else 115
    global_loss.record_mark(tmp_path, *key, Decimal("0.35"), 130, window=(0, 200, observed_at))
    assert global_loss.read_mark(tmp_path, *key, now_ms=151, age=300) == ("unknown", None, None)


def test_a_failed_read_requires_new_market_evidence_even_if_hours_match(tmp_path):
    key = ("kalshi", "123", "yes")
    global_loss.record_mark(tmp_path, *key, Decimal("0.31"), 110, window=(0, 150, 100))
    global_loss.record_mark(tmp_path, *key, None, 120)
    global_loss.record_mark(tmp_path, *key, Decimal("0.35"), 130, window=(0, 150, 115))
    assert global_loss.read_mark(tmp_path, *key, now_ms=133, age=300) == ("unknown", None, None)
    global_loss.record_mark(tmp_path, *key, Decimal("0.34"), 136, window=(0, 150, 135))
    assert global_loss.read_mark(tmp_path, *key, now_ms=140, age=300) == ("fresh", Decimal("0.34"), 136)
