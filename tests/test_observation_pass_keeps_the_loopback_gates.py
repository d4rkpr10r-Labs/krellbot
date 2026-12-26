"""The Markets page's observation pass keeps every state-change gate, takes no settings and answers in fixed words."""

import json
import sqlite3

import pytest

from krellbot.application.observation_scheduler import ObservationScheduler
from krellbot.application.observation_store import ObservationStore
from krellbot.application.watchlist import change_watchlist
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


def test_every_answer_of_the_route_says_not_to_store_it(tmp_path, workstation, monkeypatch):
    app, headers, _ = workstation
    answers = [
        post(app, PASS, headers, {}),
        post(app, PASS, headers, {"kalshi": 10}),
        post(app, PASS, headers, {}, size=300),
    ]
    with TickLock(tmp_path, "observation-worker") as locked:
        assert locked
        answers.append(post(app, PASS, headers, {}))
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    answers.append(post(app, PASS, headers, {}))
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE")
    app.state.krellbot.closing.set()
    answers.append(post(app, PASS, headers, {}))
    assert [status for status, _, _ in answers] == [200, 400, 413, 409, 403, 503]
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


def test_a_pass_while_another_holds_the_worker_lock_answers_busy_in_fixed_words(tmp_path, workstation):
    app, headers, venues = workstation
    with TickLock(tmp_path, "observation-worker") as locked:
        assert locked
        status, extra, body = post(app, PASS, headers, {})
    assert (status, body, extra["cache-control"]) == (409, BUSY, "no-store")
    assert "retry-after" not in extra
    untouched(tmp_path, venues)


def test_a_damaged_archive_answers_in_fixed_words_and_the_pass_reads_no_provider(tmp_path, workstation):
    app, headers, venues = workstation
    (tmp_path / "markets").mkdir(exist_ok=True)
    (tmp_path / "markets" / "observations-v1.sqlite3").write_bytes(b"not an archive " + CANARY.encode())
    status, extra, body = post(app, PASS, headers, {})
    assert (status, body, extra["cache-control"]) == (503, UNAVAILABLE, "no-store")
    assert venues.calls == []


def stopped(error):
    def step(self, **budgets):
        raise error

    return step


def reported(report):
    def step(self, **budgets):
        assert budgets == {"check_budgets": {"kalshi": 0, "polymarket": 0}}
        return report

    return step


@pytest.mark.parametrize(
    ("step", "expected"),
    [
        (stopped(OSError(CANARY)), (503, UNAVAILABLE)),
        (stopped(sqlite3.OperationalError(CANARY)), (503, UNAVAILABLE)),
        (stopped(StoreError(CANARY)), (503, UNAVAILABLE)),
        (stopped(ValueError(CANARY)), (503, UNAVAILABLE)),
        (stopped(PredictionReadError(502, "prediction_bad_response", CANARY)), (503, UNAVAILABLE)),
        (stopped(PredictionReadError(403, "prediction_offline", CANARY)), (403, OFFLINE)),
        (reported({"runs": [], "offline": True}), (403, OFFLINE)),
        (reported({"runs": [], "failed": {}, "paused": [], "capture_error": "BlockingIOError"}), (409, BUSY)),
        (reported({"runs": [], "failed": {}, "paused": [], "capture_error": "DatabaseError"}), (503, UNAVAILABLE)),
        (
            reported({"runs": [], "failed": {CANARY: "KeyError"}, "capture_error": "PermissionError"}),
            (503, UNAVAILABLE),
        ),
    ],
)
def test_a_pass_that_cannot_capture_answers_in_fixed_words_that_echo_nothing(workstation, monkeypatch, step, expected):
    app, headers, _ = workstation
    monkeypatch.setattr(ObservationScheduler, "step", step)
    status, extra, body = post(app, PASS, headers, {})
    assert ((status, body), extra["cache-control"]) == (expected, "no-store")
    assert CANARY not in json.dumps(body)


def test_a_pass_whose_age_report_failed_still_answers_what_it_captured(workstation, monkeypatch):
    app, headers, _ = workstation
    capture = {
        "attempts": {"kalshi": 1, "polymarket": 0},
        "captured": 1,
        "gaps": 0,
        "backlog": {"kalshi": 0, "polymarket": 0},
    }
    report = {
        "runs": [],
        "failed": {CANARY: "KeyError"},
        "paused": [],
        "capture": capture,
        "capture_error": "ValueError",
    }
    monkeypatch.setattr(ObservationScheduler, "step", reported(report))
    status, extra, body = post(app, PASS, headers, {})
    assert (status, body, extra["cache-control"]) == (200, {**capture, "paused": []}, "no-store")
