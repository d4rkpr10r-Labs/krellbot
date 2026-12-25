"""Discovery compares locally observed, matching, current contract terms only."""

import json
from decimal import Decimal, localcontext

import pytest

from krellbot.application import live_gate
from krellbot.application.capture import CaptureService
from krellbot.application.watchlist import change_watchlist
from tests import test_prediction_market_workflow as workflow
from tests.test_markets_read_api import HOST, call, session
from tests.test_ns06_api import _build_app
from tests.test_observation_capture import NOW, sample, watch

BASE = "/api/v1/prediction-discovery"


def read_pair(home, *, rules="rules v1", broken=None):
    watch(home)
    now = NOW

    def read(_, provider, key):
        data = sample(key, now, rules="rules v1" if now == NOW else rules)
        frame = data["observations"][0]
        frame["market"]["open_ts_ms"] = NOW - 1000
        if now != NOW:
            for name, price in (("yes_bids", "0.28"), ("yes_asks", "0.30"), ("no_bids", "0.70"), ("no_asks", "0.72")):
                frame["book"][name][0]["price"] = price
            if broken == "off_grid":
                frame["book"]["yes_bids"][0]["price"] = "0.285"
                frame["book"]["no_asks"][0]["price"] = "0.715"
            elif broken == "stale_book":
                frame["book"]["observed_at_ms"] = NOW
            elif broken == "gap":
                raise TimeoutError("private")
            elif broken == "missing":
                frame["book"]["yes_bids"] = []
                frame["book"]["no_asks"] = []
        return data

    service = CaptureService(home, reader=read, clock_ms=lambda: now)
    for _ in range(2):
        service.run_once({"kalshi": 1})
        now += 15000
    app = _build_app(home)
    app.state.krellbot.clock = lambda: (NOW + 16000) / 1000
    return app, session(app)


def post(app, headers, row):
    body = json.dumps(row).encode()
    return call(
        app,
        BASE + "/trial",
        [*headers, ("Content-Type", "application/json"), ("Content-Length", str(len(body)))],
        "POST",
        body,
    )


def test_mover_new_and_close_reasons_pin_a_reproducible_isolated_trial(tmp_path):
    app, headers = read_pair(tmp_path)
    assert call(app, BASE, [HOST])[0] == 403
    assert call(app, BASE + "?extra=1", headers)[0] == 400
    with localcontext() as context:
        context.prec = 2
        status, response, feed = call(app, BASE, headers)
    assert status == 200 and "no-store" in str(response)
    (row,) = feed["items"]
    assert row["matches"] == ["mover", "new", "closing_soon"]
    # The bid fell 12 points and the ask 20, so both sides moved at least 12.
    assert row["change_points"] == "-12" and row["midpoint"] == "0.29"
    assert (row["from_bid"], row["from_ask"], row["bid"], row["ask"]) == ("0.4", "0.5", "0.28", "0.3")
    assert row["open_ms"] == NOW - 1000 and row["close_ms"] == NOW + 3600000
    assert row["from_ms"] == NOW and row["at_ms"] == NOW + 15000
    payload = row["trial"]
    assert post(app, headers[:-1], payload)[0] == 403
    assert post(app, headers, {**payload, "arm": True})[0] == 400
    assert post(app, headers, {**payload, "evidence_sha256": "a" * 64})[0] == 409
    live_gate.engage_kill(tmp_path, reason="private", now=7)
    status, _, result = post(app, headers, payload)
    assert status == 200 and result == post(app, headers, payload)[2]
    assert result["strategy"]["probability_yes"] == "0.5"
    assert result["report"]["observation_count"] == 2 and result["report"]["events"][-1]["status"] == "waiting"
    assert result["report"]["evidence"]["ordered_decisions_sha256"]
    assert not (tmp_path / "ops.sqlite").exists() and live_gate.kill_state(tmp_path).engaged
    assert "private" not in str(result)
    app.state.krellbot.clock = lambda: (NOW + 80000) / 1000
    assert "mover" not in call(app, BASE, headers)[2]["items"][0]["matches"]
    assert post(app, headers, payload)[0] == 409


@pytest.mark.parametrize("broken", ["terms", "stale_book", "off_grid", "gap", "missing"])
def test_unknown_quotes_and_gaps_cannot_claim_movement(tmp_path, broken):
    app, headers = read_pair(tmp_path, rules="changed" if broken == "terms" else "rules v1", broken=broken)
    (row,) = call(app, BASE, headers)[2]["items"]
    assert "mover" not in row["matches"] and row["change_points"] is None
    assert row["trial"] is None and row["reason"]
    assert "private" not in str(row)


def test_polymarket_first_capture_uses_book_time_and_actual_opening_date(tmp_path, monkeypatch):
    from krellbot.predictions.replay import capture
    from tests.test_polymarket_public_binary_markets import Transport

    monkeypatch.setattr("time.time_ns", lambda: NOW * 1000000)
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    change_watchlist(
        tmp_path, {"provider": "polymarket", "action": "save", "market_id": "123", "title": "Public market"}
    )
    transport = Transport()
    service = CaptureService(tmp_path, reader=lambda *args: capture(*args, transport=transport))
    assert service.run_once({"polymarket": 1})["captured"] == 1
    app = _build_app(tmp_path)
    app.state.krellbot.clock = lambda: NOW / 1000
    (row,) = call(app, BASE, session(app))[2]["items"]
    assert row["provider"] == "polymarket" and row["at_ms"] == NOW
    assert "new" not in row["matches"] and row["open_ms"] < NOW - 86400000
    assert Decimal(row["midpoint"]) > 0 and not row["trial"]


def test_public_page_scan_is_bounded_watchlist_independent_and_honors_capture_interval(tmp_path, monkeypatch):
    from krellbot.application import watchlist
    from krellbot.predictions import replay

    app = _build_app(tmp_path)
    headers = session(app)
    now = NOW
    app.state.krellbot.clock = lambda: now / 1000
    calls = []

    def capture(home, provider, market_id, transport):
        calls.append((provider, market_id))
        return sample(market_id, now)

    monkeypatch.setattr(replay, "capture", capture)

    def scan(ids, h=headers):
        raw = json.dumps({"provider": "kalshi", "market_ids": ids}).encode()
        return call(
            app,
            BASE + "/scan",
            [*h, ("Content-Type", "application/json"), ("Content-Length", str(len(raw)))],
            "POST",
            raw,
        )

    assert scan(["A"], headers[:-1])[0] == 403
    assert scan(["A", "A"])[0] == 400
    assert scan(["A", "B", "C", "D", "E", "F"])[0] == 400
    assert scan(["../outside"])[0] == 400
    assert not calls
    assert len(scan(["A", "B"])[2]["items"]) == 2
    assert scan(["A"])[2]["attempts"]["kalshi"] == 0
    assert len(calls) == 2
    now += 15000
    report = scan(["A"])[2]
    assert report["items"][0]["trial"]
    assert post(app, headers, report["items"][0]["trial"])[0] == 200
    assert not watchlist.saved_markets(tmp_path)["items"]
    assert not (tmp_path / "ops.sqlite").exists()


def test_fee_version_boundary_never_offers_an_unreplayable_trial(tmp_path):
    import sqlite3
    from contextlib import closing

    from krellbot.application.observation_store import ObservationStore
    from krellbot.predictions.fees import WAIVER_MODEL

    app, headers = read_pair(tmp_path)
    with closing(sqlite3.connect(ObservationStore(tmp_path).path)) as db, db:
        db.execute(
            "UPDATE observation_v1 SET sample=json_set(sample,'$.observations[0].fees.model_version',?) WHERE sequence=2",
            (WAIVER_MODEL,),
        )
    (row,) = call(app, BASE, headers)[2]["items"]
    assert row["trial"] is None and row["reason"] == "need_comparable_book"


def quotes(home, *rows):
    """Capture KX-0 once per (time, YES bid, YES ask). The market opened a second before NOW."""
    watch(home)
    clock = [NOW]

    def read(_, provider, key):
        data = sample(key, clock[0])
        frame = data["observations"][0]
        frame["market"]["open_ts_ms"] = NOW - 1000
        bid, ask = clock[1:]
        book = frame["book"]
        book["yes_bids"][0]["price"], book["yes_asks"][0]["price"] = bid, ask
        book["no_bids"][0]["price"] = str(1 - Decimal(ask))
        book["no_asks"][0]["price"] = str(1 - Decimal(bid))
        return data

    for at, bid, ask in rows:
        clock[:] = [at, bid, ask]
        CaptureService(home, reader=read, clock_ms=lambda: clock[0]).run_once({"kalshi": 1})


def feed_at(home, at):
    app = _build_app(home)
    app.state.krellbot.clock = lambda: at / 1000
    headers = session(app)
    status, _, body = call(app, BASE, headers)
    assert status == 200
    return app, headers, body["items"]


def test_a_gap_ends_the_window_without_hiding_the_current_observation(tmp_path):
    from krellbot.application.observation_store import ObservationStore

    quotes(tmp_path, (NOW, "0.40", "0.50"), (NOW + 45000, "0.28", "0.30"))
    assert [row["gap"] for row in ObservationStore(tmp_path).history("kalshi", "KX-0")] == [None, "missed_interval"]
    _, _, (row,) = feed_at(tmp_path, NOW + 46000)
    assert row["reason"] == "capture_gap" and row["matches"] == ["new", "closing_soon"]
    assert row["midpoint"] == "0.29" and row["at_ms"] == NOW + 45000
    assert row["change_points"] is None and row["trial"] is None and row["from_ms"] is None

    quotes(tmp_path, (NOW + 60000, "0.34", "0.36"))
    app, headers, (row,) = feed_at(tmp_path, NOW + 61000)
    assert row["reason"] is None and row["matches"] == ["mover", "new", "closing_soon"]
    assert row["from_ms"] == NOW + 45000 and row["change_points"] == "6"
    status, _, result = post(app, headers, row["trial"])
    assert status == 200 and result["report"]["observation_count"] == 2
    assert result["report"]["first_ms"] == NOW + 45000


@pytest.mark.parametrize("side", ["book", "market"])
def test_evidence_older_than_its_capture_is_named_stale(tmp_path, side):
    watch(tmp_path)

    def read(_, provider, key):
        data = sample(key, NOW)
        frame = data["observations"][0]
        frame[side]["observed_at_ms"] = NOW - 61000
        return data

    CaptureService(tmp_path, reader=read, clock_ms=lambda: NOW).run_once({"kalshi": 1})
    _, _, (row,) = feed_at(tmp_path, NOW + 1000)
    assert row["reason"] == "stale" and row["at_ms"] == NOW
    assert row["midpoint"] is None and row["change_points"] is None and row["trial"] is None


def test_a_damaged_older_record_ends_the_window_without_failing_the_feed(tmp_path):
    import sqlite3
    from contextlib import closing

    from krellbot.application.observation_store import ObservationStore

    read_pair(tmp_path)
    with closing(sqlite3.connect(ObservationStore(tmp_path).path)) as db, db:
        db.execute("UPDATE observation_v1 SET observed_ms='damaged' WHERE sequence=1")
    _, _, (row,) = feed_at(tmp_path, NOW + 16000)
    assert row["reason"] == "need_comparable_book" and row["midpoint"] == "0.29"
    assert row["change_points"] is None and row["trial"] is None


def test_scan_refuses_offline_fixture_mode_and_a_running_capture_pass(tmp_path, monkeypatch):
    from krellbot.application.observation_store import ObservationStore
    from krellbot.predictions import replay
    from krellbot.run.lock import TickLock

    app = _build_app(tmp_path)
    headers = session(app)
    app.state.krellbot.clock = lambda: NOW / 1000
    calls = []
    monkeypatch.setattr(replay, "capture", lambda *args, **kwargs: calls.append(args))
    raw = json.dumps({"provider": "kalshi", "market_ids": ["A"]}).encode()

    def scan():
        return call(
            app,
            BASE + "/scan",
            [*headers, ("Content-Type", "application/json"), ("Content-Length", str(len(raw)))],
            "POST",
            raw,
        )

    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    assert scan()[::2] == (403, {"code": "prediction_offline"})
    assert not ObservationStore.exists(tmp_path)
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE")
    fake_wait(monkeypatch)
    with TickLock(tmp_path, "observation-capture") as acquired:
        assert acquired
        assert scan()[::2] == (409, {"code": "capture_busy"})
    assert not calls


workstation = workflow.workstation
DAY = 86_400_000


def record(home, at, prices, edit=None):
    """Capture each market once at `at` with its YES (bid, ask). edit(data) can change a capture before it lands."""
    watch(home, names=tuple(prices))

    def read(_, provider, key):
        data = sample(key, at)
        frame = data["observations"][0]
        frame["market"]["open_ts_ms"] = NOW - 1000
        bid, ask = prices[key]
        book = frame["book"]
        book["yes_bids"][0]["price"], book["yes_asks"][0]["price"] = bid, ask
        book["no_bids"][0]["price"], book["no_asks"][0]["price"] = str(1 - Decimal(ask)), str(1 - Decimal(bid))
        if edit:
            edit(data)
        return data

    CaptureService(home, reader=read, clock_ms=lambda: at).run_once({"kalshi": len(prices)})


def scan_request(app, headers, ids, provider="kalshi"):
    raw = json.dumps({"provider": provider, "market_ids": ids}).encode()
    return call(
        app,
        BASE + "/scan",
        [*headers, ("Content-Type", "application/json"), ("Content-Length", str(len(raw)))],
        "POST",
        raw,
    )


def test_a_mover_needs_bid_and_ask_to_move_five_points_the_same_way(tmp_path):
    moves = {
        "KX-A": (("0.49", "0.51"), ("0.49", "0.99")),  # Only the ask moved.
        "KX-B": (("0.30", "0.40"), ("0.36", "0.44")),  # Both rose, the ask by four points.
        "KX-C": (("0.01", "0.99"), ("0.44", "0.46")),  # The spread closed from both sides.
        "KX-D": (("0.40", "0.50"), ("0.45", "0.55")),  # Both rose exactly five points.
        "KX-E": (("0.40", "0.50"), ("0.28", "0.30")),  # Both fell, the bid by twelve points.
    }
    for index, at in enumerate((NOW, NOW + 15000)):
        record(tmp_path, at, {market: pair[index] for market, pair in moves.items()})
    _, _, items = feed_at(tmp_path, NOW + 16000)
    assert [row["market_id"] for row in items] == ["KX-E", "KX-D", "KX-B", "KX-A", "KX-C"]
    assert [(row["change_points"], "mover" in row["matches"]) for row in items] == [
        ("-12", True),
        ("5", True),
        ("4", False),
        ("0", False),
        ("0", False),
    ]
    spread = items[3]
    assert (spread["from_bid"], spread["from_ask"], spread["bid"], spread["ask"]) == ("0.49", "0.51", "0.49", "0.99")
    assert spread["midpoint"] == "0.74" and spread["from_ms"] == NOW and spread["trial"]


def test_a_trial_pin_keeps_its_window_after_later_captures_until_it_is_stale(tmp_path):
    record(tmp_path, NOW, {"KX-0": ("0.40", "0.50"), "KX-1": ("0.30", "0.40")})
    record(tmp_path, NOW + 15000, {"KX-0": ("0.28", "0.30"), "KX-1": ("0.36", "0.46")})
    app, headers, items = feed_at(tmp_path, NOW + 16000)
    pin = next(row["trial"] for row in items if row["market_id"] == "KX-0")
    assert pin["sequence"] == 2
    record(tmp_path, NOW + 30000, {"KX-0": ("0.20", "0.22"), "KX-1": ("0.36", "0.46")})
    app.state.krellbot.clock = lambda: (NOW + 75000) / 1000
    assert {row["trial"]["sequence"] for row in call(app, BASE, headers)[2]["items"]} == {3}
    status, _, result = post(app, headers, pin)
    assert status == 200 and result["report"]["observation_count"] == 2
    assert (result["report"]["first_ms"], result["report"]["last_ms"]) == (NOW, NOW + 15000)
    for other in ({**pin, "market_id": "KX-1"}, {**pin, "sequence": 3}, {**pin, "sequence": 99}):
        assert post(app, headers, other)[::2] == (409, {"code": "evidence_changed"})
    app.state.krellbot.clock = lambda: (NOW + 75001) / 1000
    assert post(app, headers, pin)[::2] == (409, {"code": "evidence_changed"})
    latest = call(app, BASE, headers)[2]["items"][0]["trial"]
    beyond = {**latest, "sequence": latest["sequence"] + 1}
    assert post(app, headers, beyond)[::2] == (409, {"code": "evidence_changed"})
    assert post(app, headers, latest)[0] == 200


def test_a_pin_cannot_select_a_window_across_a_gap(tmp_path):
    from krellbot.application.observation_store import ObservationStore
    from krellbot.predictions.replay import _digest

    quotes(tmp_path, (NOW, "0.40", "0.50"), (NOW + 45000, "0.28", "0.30"))
    app, headers, (row,) = feed_at(tmp_path, NOW + 46000)
    assert row["reason"] == "capture_gap" and row["trial"] is None
    first, second = (saved["sample"] for saved in ObservationStore(tmp_path).history("kalshi", "KX-0"))
    tape = {**second, "observations": first["observations"] + second["observations"]}
    crafted = {"provider": "kalshi", "market_id": "KX-0", "sequence": 2, "evidence_sha256": _digest(tape)}
    assert post(app, headers, crafted)[::2] == (409, {"code": "evidence_changed"})


@pytest.mark.parametrize(
    "change",
    [
        {"provider": "nope"},
        {"provider": ["kalshi"]},
        {"market_id": 5},
        {"market_id": "../KX-0"},
        {"sequence": "2"},
        {"sequence": True},
        {"sequence": 2.0},
        {"sequence": 0},
        {"sequence": 2**63},
        {"evidence_sha256": 5},
        {"evidence_sha256": "A" * 64},
        {"arm": True},
    ],
)
def test_a_malformed_trial_request_is_a_bad_request(tmp_path, change):
    app, headers = read_pair(tmp_path)
    (row,) = call(app, BASE, headers)[2]["items"]
    assert post(app, headers, {**row["trial"], **change})[::2] == (400, {"code": "invalid_request"})


def test_discovery_failures_keep_distinct_statuses_and_codes(tmp_path):
    from krellbot.application.observation_store import ObservationStore
    from krellbot.application.watchlist import watch_path

    app, headers = read_pair(tmp_path)
    (row,) = call(app, BASE, headers)[2]["items"]
    assert call(app, BASE + "?extra=1", headers)[::2] == (400, {"code": "invalid_request"})
    unpinned = {key: value for key, value in row["trial"].items() if key != "sequence"}
    assert post(app, headers, unpinned)[::2] == (400, {"code": "invalid_request"})
    assert post(app, headers, {**row["trial"], "evidence_sha256": "a" * 64})[::2] == (
        409,
        {"code": "evidence_changed"},
    )
    archive = ObservationStore(tmp_path).path
    saved = archive.read_bytes()
    archive.write_bytes(b"damaged")
    assert call(app, BASE, headers)[::2] == (503, {"code": "discovery_unavailable"})
    assert post(app, headers, row["trial"])[::2] == (503, {"code": "discovery_unavailable"})
    archive.write_bytes(saved)
    assert post(app, headers, row["trial"])[0] == 200
    watch_path(tmp_path).write_text("{")
    assert call(app, BASE, headers)[::2] == (409, {"code": "watchlist_unreadable"})


def test_a_feed_fault_after_a_scan_is_not_a_bad_request(tmp_path, monkeypatch):
    from krellbot.application import discovery
    from krellbot.predictions import replay

    app = _build_app(tmp_path)
    headers = session(app)
    app.state.krellbot.clock = lambda: NOW / 1000
    calls = []

    def capture(home, provider, market_id, transport):
        calls.append(market_id)
        return sample(market_id, NOW)

    def broken(*args, **kwargs):
        raise ValueError("private")

    monkeypatch.setattr(replay, "capture", capture)
    monkeypatch.setattr(discovery, "feed", broken)
    assert scan_request(app, headers, ["A", "A"])[::2] == (400, {"code": "invalid_request"})
    assert scan_request(app, headers, ["A"])[::2] == (503, {"code": "discovery_unavailable"})
    assert calls == ["A"]


def fake_wait(monkeypatch, release=None, after=None):
    """Replace the scan's wait. Each sleep checks it runs off the event loop and moves a fake clock."""
    import asyncio

    from krellbot.application import discovery

    clock, slept = [0], []

    def sleep(seconds):
        with pytest.raises(RuntimeError):
            asyncio.get_running_loop()
        slept.append(seconds)
        clock[0] += round(seconds * 1000)
        if len(slept) == after:
            release()

    monkeypatch.setattr(discovery, "_monotonic_ms", lambda: clock[0])
    monkeypatch.setattr(discovery, "_sleep", sleep)
    return slept


def test_a_scan_waits_up_to_two_seconds_off_the_event_loop_for_a_capture_pass(tmp_path, monkeypatch):
    from krellbot.predictions import replay
    from krellbot.run.lock import TickLock

    app = _build_app(tmp_path)
    headers = session(app)
    app.state.krellbot.clock = lambda: NOW / 1000
    calls = []

    def capture(home, provider, market_id, transport):
        calls.append(market_id)
        return sample(market_id, NOW)

    monkeypatch.setattr(replay, "capture", capture)
    lock = TickLock(tmp_path, "observation-capture")
    assert lock.acquire()
    slept = fake_wait(monkeypatch, lock.release, after=5)
    status, _, body = scan_request(app, headers, ["A"])
    assert status == 200 and calls == ["A"] and slept == [0.1] * 5
    assert body["captured"] == 1 and body["items"][0]["midpoint"] == "0.45"

    slept = fake_wait(monkeypatch)
    assert lock.acquire()
    try:
        assert scan_request(app, headers, ["B"])[::2] == (409, {"code": "capture_busy"})
    finally:
        lock.release()
    assert calls == ["A"] and slept == [0.1] * 20


@pytest.mark.parametrize("bid,ask", [("0.40", "0.38"), ("0.40", "0.40")])
def test_a_crossed_or_locked_latest_book_has_no_quote(tmp_path, bid, ask):
    quotes(tmp_path, (NOW, "0.40", "0.50"), (NOW + 15000, bid, ask))
    _, _, (row,) = feed_at(tmp_path, NOW + 16000)
    assert row["reason"] == "depth_unknown" and row["midpoint"] is None
    assert row["bid"] is None and row["ask"] is None
    assert row["change_points"] is None and row["trial"] is None


def test_a_capture_dated_after_the_local_clock_is_stale(tmp_path):
    quotes(tmp_path, (NOW, "0.40", "0.50"), (NOW + 15000, "0.28", "0.30"))
    _, _, (row,) = feed_at(tmp_path, NOW + 14000)
    assert row["reason"] == "stale" and row["at_ms"] == NOW + 15000
    assert row["midpoint"] is None and row["trial"] is None


@pytest.mark.parametrize("side", ["book", "market"])
def test_an_older_capture_must_be_fresh_at_its_own_capture(tmp_path, side):
    def stale(data):
        data["observations"][0][side]["observed_at_ms"] = NOW - 61000

    record(tmp_path, NOW, {"KX-0": ("0.40", "0.50")}, stale)
    record(tmp_path, NOW + 15000, {"KX-0": ("0.28", "0.30")})
    _, _, (row,) = feed_at(tmp_path, NOW + 16000)
    assert row["reason"] == "need_comparable_book" and row["midpoint"] == "0.29"
    assert row["from_ms"] is None and row["change_points"] is None and row["trial"] is None


@pytest.mark.parametrize("beyond,matches", [(0, ["new", "closing_soon"]), (1, [])])
def test_new_and_closing_soon_use_24_hour_windows(tmp_path, beyond, matches):
    now = NOW + 1000

    def times(data):
        market = data["observations"][0]["market"]
        market["open_ts_ms"], market["close_ts_ms"] = now - DAY - beyond, now + DAY + beyond

    record(tmp_path, NOW, {"KX-0": ("0.40", "0.50")}, times)
    _, _, (row,) = feed_at(tmp_path, now)
    assert row["matches"] == matches and row["midpoint"] == "0.45"


def test_the_window_holds_up_to_twelve_consecutive_captures(tmp_path):
    def capture(n):
        bid = Decimal("0.20") + Decimal("0.01") * n
        quotes(tmp_path, (NOW + 15000 * n, str(bid), str(bid + Decimal("0.10"))))

    for n in range(3):
        capture(n)
    app, headers, (row,) = feed_at(tmp_path, NOW + 31000)
    assert (row["from_ms"], row["from_bid"], row["change_points"]) == (NOW, "0.2", "2")
    assert post(app, headers, row["trial"])[2]["report"]["observation_count"] == 3
    for n in range(3, 13):
        capture(n)
    app, headers, (row,) = feed_at(tmp_path, NOW + 181000)
    assert (row["from_ms"], row["from_bid"], row["change_points"]) == (NOW + 15000, "0.21", "11")
    assert post(app, headers, row["trial"])[2]["report"]["observation_count"] == 12


def test_a_window_never_mixes_capture_sources(tmp_path):
    def public(data):
        data["source"] = "Kalshi public data"

    record(tmp_path, NOW, {"KX-0": ("0.40", "0.50")}, public)
    record(tmp_path, NOW + 15000, {"KX-0": ("0.28", "0.30")})
    _, _, (row,) = feed_at(tmp_path, NOW + 16000)
    assert row["reason"] == "need_comparable_book" and row["source"] == "Fixture"
    assert row["change_points"] is None and row["trial"] is None


def test_an_older_capture_must_be_open_at_its_own_capture(tmp_path):
    def opens_later(data):
        data["observations"][0]["market"]["open_ts_ms"] = NOW + 5000

    record(tmp_path, NOW, {"KX-0": ("0.40", "0.50")}, opens_later)
    record(tmp_path, NOW + 15000, {"KX-0": ("0.28", "0.30")}, opens_later)
    _, _, (row,) = feed_at(tmp_path, NOW + 16000)
    assert row["reason"] == "need_comparable_book" and row["matches"] == ["new", "closing_soon"]
    assert row["change_points"] is None and row["trial"] is None


@pytest.mark.parametrize("extra", [',"zz":NaN', ',"zz":1'])
@pytest.mark.parametrize("sequence,reason", [(2, "invalid_observation"), (1, "need_comparable_book")])
def test_a_damaged_record_affects_only_its_own_market(tmp_path, extra, sequence, reason):
    import sqlite3
    from contextlib import closing

    from krellbot.application.observation_store import ObservationStore

    record(tmp_path, NOW, {"KX-0": ("0.40", "0.50"), "KX-1": ("0.30", "0.40")})
    record(tmp_path, NOW + 15000, {"KX-0": ("0.28", "0.30"), "KX-1": ("0.36", "0.46")})
    with closing(sqlite3.connect(ObservationStore(tmp_path).path)) as db, db:
        db.execute(
            "UPDATE observation_v1 SET sample=substr(sample,1,length(sample)-1)||?||'}' "
            "WHERE market_id='KX-0' AND sequence=?",
            (extra, sequence),
        )
    app, headers, items = feed_at(tmp_path, NOW + 16000)
    damaged, healthy = sorted(items, key=lambda row: row["market_id"])
    assert damaged["reason"] == reason and damaged["trial"] is None
    assert healthy["reason"] is None and post(app, headers, healthy["trial"])[0] == 200


def test_the_feed_reads_what_the_archive_records_for_both_providers(workstation):
    app, headers, _ = workstation
    for provider, market in (("kalshi", workflow.KALSHI_ID), ("polymarket", "123")):
        status, _, body = scan_request(app, headers, [market], provider)
        assert status == 200 and body["captured"] == 1
        (row,) = body["items"]
        assert row["reason"] == "need_comparable_book" and row["midpoint"] and row["bid"] and row["ask"]


def test_a_queued_trial_judges_expiry_when_its_worker_starts(tmp_path, monkeypatch):
    from krellbot.api import discovery as routes

    app, headers = read_pair(tmp_path)
    (row,) = call(app, BASE, headers)[2]["items"]
    queued = routes.run_in_threadpool

    async def start_late(*args, **kwargs):
        # The request arrives in time. Its worker starts once the pinned capture is over 60 seconds old.
        app.state.krellbot.clock = lambda: (NOW + 75001) / 1000
        return await queued(*args, **kwargs)

    monkeypatch.setattr(routes, "run_in_threadpool", start_late)
    assert post(app, headers, row["trial"])[::2] == (409, {"code": "evidence_changed"})


def polymarket_row(home, monkeypatch, edit):
    """Capture public Polymarket market 123 once at NOW. edit(observation) runs before it lands."""
    from krellbot.predictions.replay import capture
    from tests.test_polymarket_public_binary_markets import Transport

    monkeypatch.setattr("time.time_ns", lambda: NOW * 1000000)
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    change_watchlist(home, {"provider": "polymarket", "action": "save", "market_id": "123", "title": "Public market"})
    transport = Transport()

    def read(*args):
        data = capture(*args, transport=transport)
        edit(data["observations"][0])
        return data

    assert CaptureService(home, reader=read).run_once({"polymarket": 1})["captured"] == 1
    _, _, (row,) = feed_at(home, NOW)
    return row


def test_a_polymarket_capture_with_another_markets_tokens_is_invalid(tmp_path, monkeypatch):
    def elsewhere(raw):
        # The book carries the same identity, so only the token check can see it names market 124.
        raw["instrument"] = raw["book"]["instrument"] = {**raw["instrument"], "market_id": "124"}

    row = polymarket_row(tmp_path, monkeypatch, elsewhere)
    assert row["reason"] == "invalid_observation" and row["midpoint"] is None and row["trial"] is None


def test_a_tie_on_movement_ranks_the_sooner_close_first_and_an_unknown_close_last(tmp_path):
    from krellbot.application.discovery import feed

    def later(data):
        if data["market_id"] == "KX-0":
            data["observations"][0]["market"]["close_ts_ms"] = NOW + 7200000

    record(tmp_path, NOW, {"KX-0": ("0.40", "0.50"), "KX-1": ("0.40", "0.50")}, later)
    items = [{"provider": "kalshi", "market_id": market} for market in ("ABSENT", "KX-0", "KX-1")]
    ranked = feed(tmp_path, NOW + 1000, items=items)["items"]
    assert [(row["market_id"], row["close_ms"]) for row in ranked] == [
        ("KX-1", NOW + 3600000),
        ("KX-0", NOW + 7200000),
        ("ABSENT", None),
    ]


@pytest.mark.parametrize("no_bids,no_asks", [(["0.31"], ["0.30"]), (["0.315"], [])])
def test_a_crossed_or_off_grid_no_leg_has_no_quote(tmp_path, monkeypatch, no_bids, no_asks):
    def no_leg(raw):
        # Polymarket records its own NO ladder. A Kalshi NO ladder must mirror the YES ladder.
        for side, prices in (("no_bids", no_bids), ("no_asks", no_asks)):
            raw["book"][side] = [{"price": price, "quantity": "1"} for price in prices]

    row = polymarket_row(tmp_path, monkeypatch, no_leg)
    assert row["reason"] == "depth_unknown" and row["midpoint"] is None


@pytest.mark.parametrize("route", ["/trial", "/scan"])
def test_a_post_with_query_parameters_is_a_bad_request(tmp_path, monkeypatch, route):
    from krellbot.predictions import replay

    calls = []
    monkeypatch.setattr(replay, "capture", lambda *args, **kwargs: calls.append(args))
    app, headers = read_pair(tmp_path)
    (row,) = call(app, BASE, headers)[2]["items"]
    body = row["trial"] if route == "/trial" else {"provider": "kalshi", "market_ids": ["KX-0"]}
    raw = json.dumps(body).encode()
    sent = [*headers, ("Content-Type", "application/json"), ("Content-Length", str(len(raw)))]
    assert call(app, BASE + route + "?x=1", sent, "POST", raw)[::2] == (400, {"code": "invalid_request"})
    assert call(app, BASE + route, sent, "POST", raw)[0] == 200 and not calls
