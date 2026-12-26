"""The Markets page's observation pass keeps every state-change gate, takes no settings and answers in fixed words."""

import json
import logging
import sqlite3

import pytest

from krellbot.application.observation_scheduler import (
    PAGE_PASS_LOCK,
    TERMINAL_ON_LOCK,
    ObservationScheduler,
    PagePassBusy,
    TerminalWorkerActive,
)
from krellbot.application.observation_store import ObservationStore
from krellbot.application.watchlist import change_watchlist, watch_path
from krellbot.predictions.public_http import PredictionReadError
from krellbot.run.lock import TickLock
from krellbot.storage.database import StoreError
from tests.test_forecast_registry import post
from tests.test_kalshi_public_markets import MARKET as KALSHI_ID
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_market_workflow import VenueFixtures

PASS = "/api/v1/prediction-watchlist/observation-pass"
CANARY = "CANARY-7f3a"
INVALID = {"error": {"code": "invalid_request", "message": "Send an empty JSON object. A pass takes no settings."}}
BUSY = {"error": {"code": "capture_busy", "message": "Another capture pass is still running."}}
TERMINAL = {
    "error": {
        "code": "terminal_worker_active",
        "message": "The terminal observation worker is already capturing in this home, so there is nothing to start here.",
    }
}
RUNNING = {
    "error": {
        "code": "observation_pass_running",
        "message": "Another pass from the Markets page is still running in this home.",
    }
}
WATCHLIST = {"error": {"code": "watchlist_unreadable", "message": "The saved watchlist could not be read."}}
STOPPING = {
    "error": {"code": "workstation_stopping", "message": "The workstation is stopping. Start it again to capture."}
}
OFFLINE = {"error": {"code": "prediction_offline", "message": "Capture requires public provider data."}}
UNAVAILABLE = {
    "error": {"code": "capture_unavailable", "message": "The local capture archive could not be read or written."}
}


@pytest.fixture
def workstation(tmp_path, monkeypatch):
    """A workstation whose public reads go to dated venue fixtures, with one watched Kalshi contract."""
    venues = VenueFixtures()
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    monkeypatch.setattr("time.time", lambda: venues.ms / 1000)
    monkeypatch.setattr("time.time_ns", lambda: venues.ms * 1_000_000)
    change_watchlist(tmp_path, {"action": "save", "provider": "kalshi", "market_id": KALSHI_ID, "title": "Question"})
    app = _build_app(tmp_path)
    app.state.krellbot.prediction_transport = venues
    return app, session(app), venues


def raw(app, headers, data: bytes, query=""):
    extra = [("Content-Length", str(len(data))), ("Content-Type", "application/json")]
    return call(app, PASS + query, [*headers, *extra], "POST", data)


def untouched(home, venues):
    """No provider was asked anything and nothing was archived or budgeted."""
    assert venues.calls == []
    assert not ObservationStore.exists(home)
    assert not list((home / "run").glob("observation-requests-*.json"))


def test_a_pass_without_session_csrf_or_loopback_origin_or_host_is_refused_and_reads_nothing(tmp_path, workstation):
    app, headers, venues = workstation
    host, origin, cookie, csrf = headers
    refused = {
        "csrf required": [[host, origin, cookie], [host, origin, cookie, ("X-Krellbot-CSRF", "wrong")]],
        "session required": [[host, origin, csrf]],
        "origin not loopback": [
            [host, ("Origin", "http://example.com"), cookie, csrf],
            [host, cookie, csrf],
            [host, ("Origin", "null"), cookie, csrf],
        ],
        "loopback only": [[("Host", "evil.example"), origin, cookie, csrf]],
    }
    for detail, variants in refused.items():
        for sent in variants:
            assert post(app, PASS, sent, {})[::2] == (403, {"detail": detail}), (detail, sent)
    untouched(tmp_path, venues)
    status, _, body = post(app, PASS, headers, {})
    assert (status, body["captured"], body["attempts"]) == (200, 1, {"kalshi": 1, "polymarket": 0})
    assert venues.calls


def test_every_answer_past_the_shared_gate_says_not_to_store_it(tmp_path, workstation, monkeypatch):
    # The shared state-change gate's own 403 refusals are main's, sent before this route reads anything.
    app, headers, _ = workstation
    answers = [
        post(app, PASS, headers, {}),
        post(app, PASS, headers, {"kalshi": 10}),
        post(app, PASS, headers, {}, size=300),
    ]
    for lock in (TERMINAL_ON_LOCK, PAGE_PASS_LOCK, "observation-capture"):
        with TickLock(tmp_path, lock) as locked:
            assert locked
            answers.append(post(app, PASS, headers, {}))
    watch_path(tmp_path).write_bytes(b"{")
    answers.append(post(app, PASS, headers, {}))
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    answers.append(post(app, PASS, headers, {}))
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE")
    app.state.krellbot.closing.set()
    answers.append(post(app, PASS, headers, {}))
    assert [status for status, _, _ in answers] == [200, 400, 413, 409, 409, 409, 409, 403, 503]
    for _, extra, _ in answers:
        assert extra["cache-control"] == "no-store"


def test_the_route_takes_a_body_up_to_256_bytes_and_refuses_a_larger_one(tmp_path, workstation):
    app, headers, venues = workstation
    status, extra, body = post(app, PASS, headers, {}, size=257)
    assert (status, body["error"]["code"], extra["cache-control"]) == (413, "payload_too_large", "no-store")
    untouched(tmp_path, venues)
    status, _, body = post(app, PASS, headers, {}, size=256)
    assert (status, body["captured"]) == (200, 1)


def test_a_body_other_than_an_empty_object_or_any_query_is_refused_before_anything_is_read(tmp_path, workstation):
    app, headers, venues = workstation
    # A budget, a provider, a market off the watchlist, a host or any other setting, and malformed JSON.
    for data in (
        b"[]",
        b"null",
        b"{",
        b'{"kalshi": 1, "kalshi": 1}',
        json.dumps({"kalshi": 10, "polymarket": 10}).encode(),
        json.dumps({"capture_budgets": {"kalshi": 10}, "limits": {"kalshi": 100}}).encode(),
        json.dumps({"check_budgets": {"kalshi": 2}}).encode(),
        json.dumps({"provider": "polymarket", "market_id": CANARY}).encode(),
        json.dumps({"host": "https://" + CANARY + ".example"}).encode(),
        json.dumps({CANARY: 1}).encode(),
    ):
        status, extra, body = raw(app, headers, data)
        assert (status, body, extra["cache-control"]) == (400, INVALID, "no-store"), data
        assert CANARY not in json.dumps(body)
    for query in ("?kalshi=10", "?market_id=" + CANARY, "?limits=100&limits=100"):
        status, extra, body = raw(app, headers, b"{}", query)
        assert (status, body, extra["cache-control"]) == (400, INVALID, "no-store"), query
        assert CANARY not in json.dumps(body)
    untouched(tmp_path, venues)


def test_a_stopping_workstation_or_offline_mode_refuses_a_pass_and_reads_nothing(tmp_path, workstation, monkeypatch):
    app, headers, venues = workstation
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    status, extra, body = post(app, PASS, headers, {})
    assert (status, body, extra["cache-control"]) == (403, OFFLINE, "no-store")
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE")
    app.state.krellbot.closing.set()
    status, extra, body = post(app, PASS, headers, {})
    assert (status, body, extra["cache-control"]) == (503, STOPPING, "no-store")
    untouched(tmp_path, venues)


@pytest.mark.parametrize(
    ("lock", "refusal"),
    [(TERMINAL_ON_LOCK, TERMINAL), (PAGE_PASS_LOCK, RUNNING), ("observation-capture", BUSY)],
    ids=["terminal worker", "another page pass", "another capture"],
)
def test_a_pass_while_another_collector_holds_its_lock_answers_in_its_own_words(tmp_path, workstation, lock, refusal):
    app, headers, venues = workstation
    with TickLock(tmp_path, lock) as locked:
        assert locked
        status, extra, body = post(app, PASS, headers, {})
    assert (status, body, extra["cache-control"]) == (409, refusal, "no-store")
    assert "retry-after" not in extra
    # Nothing was read, budgeted or archived. A capture service makes an empty archive before it tries the lock.
    assert venues.calls == []
    assert not list((tmp_path / "run").glob("observation-requests-*.json"))
    assert not ObservationStore.exists(tmp_path) or ObservationStore(tmp_path).history("kalshi", KALSHI_ID) == []


def test_a_damaged_watchlist_answers_in_its_own_words_and_the_pass_reads_no_provider(tmp_path, workstation):
    app, headers, venues = workstation
    watch_path(tmp_path).write_bytes(b'{"version": 1, "items": "' + CANARY.encode() + b'"}')
    status, extra, body = post(app, PASS, headers, {})
    assert (status, body, extra["cache-control"]) == (409, WATCHLIST, "no-store")
    assert venues.calls == []


def test_a_damaged_archive_answers_in_fixed_words_and_the_pass_reads_no_provider(tmp_path, workstation):
    app, headers, venues = workstation
    (tmp_path / "markets").mkdir(exist_ok=True)
    (tmp_path / "markets" / "observations-v1.sqlite3").write_bytes(b"not an archive " + CANARY.encode())
    status, extra, body = post(app, PASS, headers, {})
    assert (status, body, extra["cache-control"]) == (503, UNAVAILABLE, "no-store")
    assert venues.calls == []


def test_a_damaged_due_time_answers_in_fixed_words_and_logs_only_the_failure_class(tmp_path, workstation, caplog):
    app, headers, venues = workstation
    assert post(app, PASS, headers, {})[0] == 200
    # A due time the archive's column affinity cannot make a number stays text, and comparing it raises TypeError.
    archive = sqlite3.connect(tmp_path / "markets" / "observations-v1.sqlite3")
    try:
        with archive:
            archive.execute("UPDATE observation_v1 SET next_due_ms=?", (CANARY,))
    finally:
        archive.close()
    asked = len(venues.calls)
    with caplog.at_level(logging.WARNING, logger="krellbot.api"):
        status, extra, body = post(app, PASS, headers, {})
    assert (status, body, extra["cache-control"]) == (503, UNAVAILABLE, "no-store")
    assert len(venues.calls) == asked
    assert [record.getMessage() for record in caplog.records] == ["observation pass failed: TypeError"]
    assert CANARY not in caplog.text


def raises(error):
    def page_pass(self):
        raise error

    return page_pass


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (TerminalWorkerActive(CANARY), (409, TERMINAL)),
        (PagePassBusy(CANARY), (409, RUNNING)),
        (BlockingIOError(CANARY), (409, BUSY)),
        (PredictionReadError(409, "watchlist_unreadable", CANARY), (409, WATCHLIST)),
        (PredictionReadError(403, "prediction_offline", CANARY), (403, OFFLINE)),
        (PredictionReadError(502, "prediction_bad_response", CANARY), (503, UNAVAILABLE)),
        (OSError(CANARY), (503, UNAVAILABLE)),
        (sqlite3.OperationalError(CANARY), (503, UNAVAILABLE)),
        (StoreError(CANARY), (503, UNAVAILABLE)),
        (ValueError(CANARY), (503, UNAVAILABLE)),
        (TypeError(CANARY), (503, UNAVAILABLE)),
        (KeyError(CANARY), (503, UNAVAILABLE)),
    ],
)
def test_a_pass_that_cannot_capture_answers_in_fixed_words_that_echo_nothing(workstation, monkeypatch, error, expected):
    app, headers, _ = workstation
    monkeypatch.setattr(ObservationScheduler, "page_pass", raises(error))
    status, extra, body = post(app, PASS, headers, {})
    assert ((status, body), extra["cache-control"]) == (expected, "no-store")
    assert CANARY not in json.dumps(body)
