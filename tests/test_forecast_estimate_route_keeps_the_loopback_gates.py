"""The estimate route keeps every gate of its sibling forecast routes, and refuses in plain, fixed words."""

import json
import sqlite3
from contextlib import closing

import pytest

from krellbot.application.forecasts import ForecastRegistry
from tests import test_prediction_run_recovery as recovery
from tests.test_forecast_registry import post
from tests.test_forecast_split import damage
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app

fixture = recovery.fixture
ESTIMATE = "/api/v1/prediction-forecasts/estimate"
CANARY = "CANARY-7f3a"
INVALID = {
    "error": {"code": "invalid_estimate", "message": "Check the contract, the counts, the source and both times."}
}
UNREADABLE = {"error": {"code": "forecasts_unavailable", "message": "The local forecast records could not be read."}}
UNUSABLE = {
    "error": {"code": "forecasts_unavailable", "message": "The local forecast records could not be read or written."}
}


def inputs(clock, **change):
    return {
        "provider": "polymarket",
        "market_id": "123",
        "cases": 4,
        "yes": 1,
        "source": "Four earlier rulings I listed",
        "as_of_ms": clock.ms,
        "expires_at_ms": clock.ms + 60_000,
        **change,
    }


def raw(app, headers, data: bytes):
    extra = [("Content-Length", str(len(data))), ("Content-Type", "application/json")]
    return call(app, ESTIMATE, [*headers, *extra], "POST", data)


@pytest.fixture
def workstation(tmp_path, fixture, monkeypatch):
    _, clock, _, _ = fixture
    monkeypatch.setattr("time.time_ns", lambda: clock.ms * 1_000_000)
    app = _build_app(tmp_path)
    return app, session(app), clock


def test_preview_and_confirmation_refuse_a_request_without_session_csrf_or_loopback_origin(tmp_path, workstation):
    app, headers, clock = workstation
    host, origin, cookie, csrf = headers
    shown = post(app, ESTIMATE, headers, {"inputs": inputs(clock)})[2]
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
    for body in ({"inputs": inputs(clock)}, {"inputs": inputs(clock), "confirm": shown["sha256"]}):
        for detail, variants in refused.items():
            for sent in variants:
                assert post(app, ESTIMATE, sent, body)[::2] == (403, {"detail": detail}), (detail, sent)
    assert ForecastRegistry(tmp_path).rows() == []
    confirm = {"inputs": inputs(clock), "confirm": shown["sha256"]}
    assert post(app, ESTIMATE, headers, confirm)[::2] == (200, {"registered": True})


def test_every_answer_of_the_route_says_not_to_store_it(tmp_path, workstation):
    app, headers, clock = workstation
    preview = post(app, ESTIMATE, headers, {"inputs": inputs(clock)})
    confirm = {"inputs": inputs(clock), "confirm": preview[2]["sha256"]}
    answers = [
        preview,
        post(app, ESTIMATE, headers, confirm),
        post(app, ESTIMATE, headers, confirm),
        post(app, ESTIMATE, headers, {**confirm, "inputs": inputs(clock, yes=2)}),
        post(app, ESTIMATE, headers, {"inputs": inputs(clock, cases=0)}),
    ]
    assert [status for status, _, _ in answers] == [200, 200, 200, 409, 400]
    assert [body.get("registered") for _, _, body in answers[1:3]] == [True, False]
    for _, extra, _ in answers:
        assert extra["cache-control"] == "no-store"


def test_the_route_takes_a_body_up_to_8192_bytes_and_refuses_a_larger_one(tmp_path, workstation):
    app, headers, clock = workstation
    shown = post(app, ESTIMATE, headers, {"inputs": inputs(clock)})[2]
    confirm = {"inputs": inputs(clock), "confirm": shown["sha256"]}
    status, extra, body = post(app, ESTIMATE, headers, confirm, size=8193)
    assert (status, body["error"]["code"], extra["cache-control"]) == (413, "payload_too_large", "no-store")
    assert ForecastRegistry(tmp_path).rows() == []
    assert post(app, ESTIMATE, headers, confirm, size=8192)[::2] == (200, {"registered": True})


def test_a_repeated_key_or_a_body_that_is_not_an_object_is_refused_before_anything(tmp_path, workstation):
    app, headers, clock = workstation
    good = json.dumps(inputs(clock))
    # The same key twice inside the inputs object.
    nested = good.replace('"cases": 4', '"cases": 4, "cases": 40', 1)
    assert nested != good
    for data in (
        b"[]",
        b"null",
        b"{",
        f'{{"inputs": {good}, "inputs": {good}}}'.encode(),
        f'{{"inputs": {nested}}}'.encode(),
    ):
        status, extra, body = raw(app, headers, data)
        assert (status, body["error"]["code"], extra["cache-control"]) == (400, "invalid_request", "no-store")
    assert ForecastRegistry(tmp_path).rows() == []


def test_a_refused_estimate_answers_fixed_words_and_never_echoes_what_was_sent(tmp_path, workstation):
    app, headers, clock = workstation
    sent = [
        {"inputs": inputs(clock, source=CANARY + "\x00")},
        {"inputs": inputs(clock, market_id=CANARY)},
        {"inputs": inputs(clock, cases=CANARY)},
        {"inputs": {**inputs(clock), CANARY: 1}},
        {"inputs": inputs(clock), "probability_yes": CANARY},
        {"inputs": inputs(clock), "confirm": CANARY},
        {"forecast": {"probability_yes": "0.99"}},
        {},
    ]
    for body in sent:
        status, extra, answer = post(app, ESTIMATE, headers, body)
        assert (status, answer, extra["cache-control"]) == (400, INVALID, "no-store"), body
        assert CANARY not in json.dumps(answer)
    assert ForecastRegistry(tmp_path).rows() == []


def test_unreadable_or_unusable_records_refuse_plainly_and_register_nothing(tmp_path, workstation):
    app, headers, clock = workstation
    shown = post(app, ESTIMATE, headers, {"inputs": inputs(clock)})[2]
    confirm = {"inputs": inputs(clock), "confirm": shown["sha256"]}
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    assert registry.declare({**shown["forecast"], "horizon": "1h", "source": "typed"})
    # A damaged record of the same contract.
    damage(tmp_path, "UPDATE forecast_v1 SET outcome='{' WHERE market='123'")
    status, extra, body = post(app, ESTIMATE, headers, confirm)
    assert (status, body, extra["cache-control"]) == (503, UNREADABLE, "no-store")
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db:
        assert db.execute("SELECT horizon FROM forecast_v1").fetchall() == [("1h",)]
    # A store that is not a database at all.
    (tmp_path / "ops.sqlite").write_bytes(b"not a database, " * 8)
    status, extra, body = post(app, ESTIMATE, headers, confirm)
    assert (status, body, extra["cache-control"]) == (503, UNUSABLE, "no-store")
    assert (tmp_path / "ops.sqlite").read_bytes() == b"not a database, " * 8
