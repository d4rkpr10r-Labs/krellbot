"""Discovery compares locally observed, matching, current contract terms only."""

import json
from decimal import Decimal, localcontext

import pytest

from krellbot.application import live_gate
from krellbot.application.capture import CaptureService
from krellbot.application.watchlist import change_watchlist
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
    assert row["change_points"] == "-16" and row["midpoint"] == "0.29"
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
    with TickLock(tmp_path, "observation-capture") as acquired:
        assert acquired
        assert scan()[::2] == (409, {"code": "capture_busy"})
    assert not calls
