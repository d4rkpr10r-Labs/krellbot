"""A forecast history gets the coverage floors for display but never a verdict, and its route keeps no record (ADR 1207)."""

import copy
import json
import sqlite3
import time
from contextlib import closing

import pytest

from krellbot.application.forecast_assessment import assess_history
from krellbot.application.forecast_scores import frozen_scores, score
from krellbot.application.forecasts import ForecastRegistry
from krellbot.application.historical_forecasts import historical_scores
from krellbot.application.observation_store import ObservationStore
from tests import test_historical_forecasts as histories
from tests.test_forecast_assessment import ASSESSMENT, COMPARISON, floor
from tests.test_forecast_assessment import rows as frozen_rows
from tests.test_forecast_registry import declared
from tests.test_forecast_scores import SCORES, sealed
from tests.test_forecast_split import holdout
from tests.test_historical_forecasts import LATER, REFUSED, clock, forecast, history, refusals, renamed, sample, unread
from tests.test_markets_read_api import call
from tests.test_polymarket_public_binary_markets import NOW
from tests.test_prediction_replay_refusals import tree

workstation = histories.workstation
readings = histories.readings
ROUTE = "/api/v1/prediction-forecasts/assessment/history"
FORMAT = "forecast-history-assessment/v1"
# What the assessment keeps of the scored document. Everything but the scores and the digest of the full answer.
FRAME = ("made", "registry", "basis", "input_sha256", "excluded", "readings")
DAY = 86_400_000


def document(readings, n, pairs, groups):
    """``n`` settled forecasts. The first ``pairs`` have a qualifying reading and fall in ``groups`` event groups."""
    rows = []
    for i in range(pairs):
        reading = renamed(readings["kalshi"], f"KX-P{i}")
        event = f"KXEV{i % groups}-26DEC"
        reading["observations"][0]["market"]["event_ticker"] = event
        rows.append(forecast(reading, event_ticker=event, family=f"f{i % groups}"))
    # Each unread forecast is its own family, so it joins no group with a midpoint.
    rows += [unread(f"KX-U{i}", family=f"u{i}") for i in range(n - pairs)]
    return history(*rows)


def post(app, headers, raw, path=ROUTE):
    raw = raw if isinstance(raw, bytes) else json.dumps(raw).encode()
    extra = [("Content-Type", "application/json"), ("Content-Length", str(len(raw)))]
    return call(app, path, [*headers, *extra], "POST", raw)


def test_a_history_at_every_floor_shows_its_figures_and_never_a_comparison(readings):
    raw = historical_scores(document(readings, 100, 80, 30), clock_ms=clock)
    assert (raw["scores"]["n"], raw["scores"]["paired"], raw["scores"]["clusters"]) == (100, 80, 30)
    # Every forecast beat its midpoint, so a revealed test sample this decisive would read lower_error.
    assert raw["scores"]["difference"] == "0.2625" and raw["scores"]["interval"] == ["0.2625", "0.2625"]
    report = assess_history(raw)
    assert list(report) == ["format", *FRAME, "scores"] and report["format"] == FORMAT
    assert all(report[key] == raw[key] for key in FRAME)
    assert report["scores"] == {**raw["scores"], "coverage_only": False}
    assert "comparison" not in json.dumps(report) and "result_sha256" not in report


BELOW = {
    "one forecast short": ((99, 80, 30), [floor("scored_forecasts", 100, 1)]),
    "one midpoint short": ((100, 79, 30), [floor("paired_midpoints", 80, 1)]),
    "one event group short": ((100, 80, 29), [floor("event_groups", 30, 1)]),
    # 199 of 250 is 79.6%, which rounds to 80%. Each floor is tested before any rounding.
    "short only before rounding": ((250, 199, 30), [floor("paired_midpoints", 200, 1)]),
    "no midpoints": (
        (3, 0, 1),
        [floor("scored_forecasts", 100, 97), floor("paired_midpoints", 3, 3), floor("event_groups", 30, 30)],
    ),
}


@pytest.mark.parametrize("size,missed", BELOW.values(), ids=BELOW)
def test_a_history_below_any_floor_gives_its_counts_and_missed_floors_only(readings, size, missed):
    raw = historical_scores(document(readings, *size), clock_ms=clock)
    report = assess_history(raw)
    counts = {key: raw["scores"][key] for key in ("n", "paired", "unmatched", "clusters")}
    assert report["scores"] == {"coverage_only": True, **counts, "missed": missed}
    assert not COMPARISON & set(report["scores"]) and "comparison" not in report["scores"]
    # What the scores rest on stays: one listed reading for each forecast with a midpoint.
    assert all(report[key] == raw[key] for key in FRAME) and len(report["readings"]) == counts["paired"]


def test_inconsistent_history_counts_are_refused_as_the_frozen_assessment_refuses_them():
    answer = {key: None for key in FRAME}
    scores = score(frozen_rows(100, 80, 30))
    assert assess_history({**answer, "scores": scores})["scores"] == {**scores, "coverage_only": False}
    for broken in ({**scores, "unmatched": 21}, {**scores, "clusters": 81}, {**scores, "n": True}):
        with pytest.raises(ValueError):
            assess_history({**answer, "scores": broken})


def test_the_route_scores_the_document_alone_and_keeps_no_record(workstation, readings, tmp_path):
    app, headers, venues = workstation
    data = sample(readings)
    expected = assess_history(historical_scores(data, clock_ms=clock))
    assert expected["scores"]["coverage_only"] is True
    # A declared forecast and a locked split in this home: the route reads and changes neither.
    registry = ForecastRegistry(tmp_path, clock_ms=lambda: NOW)
    assert registry.declare(declared(market_id="KX-OWN", as_of_ms=NOW, expires_at_ms=NOW + DAY))
    holdout(tmp_path, json.dumps(sealed(frozen_rows(3, 2, 2, name="T"))))
    reads = headers[:3]
    before = registry.rows(), call(app, SCORES, reads)[2], call(app, ASSESSMENT, reads)[2], frozen_scores(tmp_path)
    files = tree(tmp_path)
    venues.ms = LATER
    host, origin, cookie, csrf = headers
    for refused in (
        [host, origin, cookie],
        [host, origin, csrf],
        [host, cookie, csrf],
        [host, ("Origin", "http://evil.example"), cookie, csrf],
        [("Host", "evil.example"), origin, cookie, csrf],
    ):
        assert post(app, refused, data)[0] == 403
    status, extra, body = post(app, headers, data)
    assert (status, body) == (200, expected) and extra["cache-control"] == "no-store"
    full = document(readings, 100, 80, 30)
    assert post(app, headers, full)[0:3:2] == (200, assess_history(historical_scores(full, clock_ms=clock)))
    assert tree(tmp_path) == files
    after = registry.rows(), call(app, SCORES, reads)[2], call(app, ASSESSMENT, reads)[2], frozen_scores(tmp_path)
    assert after == before and before[1]["state"] == before[2]["state"] == "locked" and before[3]["train"]["n"] == 3


def test_the_route_reads_no_local_record_and_waits_on_no_lock(workstation, readings, tmp_path):
    app, headers, venues = workstation
    data = sample(readings)
    expected = assess_history(historical_scores(data, clock_ms=clock))
    assert ForecastRegistry(tmp_path, clock_ms=lambda: NOW).declare(declared(as_of_ms=NOW, expires_at_ms=NOW + DAY))
    archive = ObservationStore(tmp_path)
    venues.ms = LATER
    with (
        closing(sqlite3.connect(tmp_path / "ops.sqlite", isolation_level=None)) as ops,
        closing(sqlite3.connect(archive.path, isolation_level=None)) as captures,
    ):
        ops.execute("BEGIN EXCLUSIVE")
        captures.execute("BEGIN EXCLUSIVE")
        started = time.monotonic()
        try:
            status, _, body = post(app, headers, data)
        finally:
            waited = time.monotonic() - started
            ops.execute("ROLLBACK")
            captures.execute("ROLLBACK")
    assert (status, body) == (200, expected) and waited < 2.5
    # Damaged local records change nothing either.
    (tmp_path / "ops.sqlite").write_bytes(b"not a store")
    archive.path.write_bytes(b"not an archive")
    assert post(app, headers, data)[0:3:2] == (200, expected)


def test_the_route_refuses_in_the_shared_shape_without_echoing_input(workstation, readings):
    app, headers, venues = workstation
    venues.ms = LATER
    for name, data in refusals(readings).items():
        status, extra, body = post(app, headers, data)
        assert (status, body) == (400, REFUSED), name
        assert extra["cache-control"] == "no-store"
    good = json.dumps(history(forecast(readings["kalshi"]))).encode()
    assert post(app, headers, good)[0] == 200
    for raw in (
        good.replace(b'"format"', b'"format": "CANARY", "format"', 1),
        good.replace(b'"declared_ms": ', b'"declared_ms": NaN, "CANARY": ', 1),
        good.replace(b'"declared_ms": ', b'"declared_ms": Infinity, "CANARY": ', 1),
        good.replace(b'"declared_ms": ', b'"declared_ms": 1e999, "CANARY": ', 1),
        good.replace(b'"source": "declared model"', b'"source": "CANARY \\ud800"', 1),
        b"[" * 100_000,
        b'["CANARY"]',
        b"\xff\xfeCANARY",
        b"",
        # The largest body the route reads.
        b" " * (2 * 1024 * 1024),
    ):
        status, extra, body = post(app, headers, raw)
        assert status == 400 and set(body) == {"error"} and set(body["error"]) == {"code", "message"}
        assert "CANARY" not in json.dumps(body) and extra["cache-control"] == "no-store"
    status, _, body = post(app, headers, b" " * (2 * 1024 * 1024 + 1))
    assert (status, body["error"]["code"]) == (413, "payload_too_large")


@pytest.mark.parametrize("path", [ROUTE, histories.PATH], ids=["assessment", "raw"])
def test_the_gate_refuses_a_caller_before_any_body_is_read(workstation, path):
    """A refused caller gets the gate's 403 whatever it sends, and none of its body is taken from the connection."""
    served, headers, _ = workstation
    taken = []

    async def app(scope, receive, send):
        async def counted():
            message = await receive()
            taken.append(message["type"])
            return message

        await served(scope, counted, send)

    host, origin, cookie, csrf = headers
    callers = {
        "no CSRF token": [host, origin, cookie],
        "no session": [host, origin, csrf],
        "no origin": [host, cookie, csrf],
        "another origin": [host, ("Origin", "http://evil.example"), cookie, csrf],
        "another host": [("Host", "evil.example"), origin, cookie, csrf],
    }
    bodies = {
        "over 2 MiB": b" " * (2 * 1024 * 1024 + 1),
        "not JSON": b"{",
        "a repeated key": b'{"rows": [], "rows": []}',
    }
    for caller, sent in callers.items():
        for kind, raw in bodies.items():
            status, _, body = post(app, sent, raw, path)
            assert (status, set(body)) == (403, {"detail"}), (caller, kind)
            assert "http.request" not in taken, (caller, kind)
    # Let in, the same bodies meet their own checks.
    assert [post(app, headers, raw, path)[0] for raw in bodies.values()] == [413, 400, 400]
    assert "http.request" in taken


HOSTILE = (None, True, -1, 0, 10**30, 1.5, "", "CANARY" * 1000, [], {}, ["CANARY"], {"CANARY": 1}, "NaN", "\x00")


def test_a_hostile_value_in_any_field_is_scored_or_refused_with_the_fixed_answer(workstation, readings):
    app, headers, venues = workstation
    venues.ms = LATER
    good = forecast(readings["kalshi"])
    edits = [("document", key, value) for key in ("format", "rows") for value in HOSTILE]
    edits += [("row", key, value) for key in good for value in HOSTILE]
    edits += [("reading", key, value) for key in good["reading"] for value in HOSTILE]
    # One removal of each field too.
    edits += [(part, key, ...) for part, key, _ in edits[:: len(HOSTILE)]]
    statuses = set()
    for part, key, value in edits:
        data = history(copy.deepcopy(good))
        target = {"document": data, "row": data["rows"][0], "reading": data["rows"][0]["reading"]}[part]
        if value is ...:
            del target[key]
        else:
            target[key] = value
        status, _, body = post(app, headers, data)
        statuses.add(status)
        if status == 200:
            assert body["format"] == FORMAT and body["scores"]["coverage_only"] is True, (part, key, value)
        else:
            assert (status, body) == (400, REFUSED), (part, key, value)
            assert "CANARY" not in json.dumps(body)
    # Some values are valid, such as a null reading or NaN as the text of a source.
    assert statuses == {200, 400}


def test_the_raw_route_still_gives_every_figure_where_the_assessment_withholds_them(workstation, readings):
    app, headers, venues = workstation
    venues.ms = LATER
    data = sample(readings)
    raw = post(app, headers, data, histories.PATH)[2]
    assessed = post(app, headers, data)[2]
    assert raw == historical_scores(data, clock_ms=clock) and raw["scores"]["brier"] is not None
    assert set(assessed["scores"]) == {"coverage_only", "n", "paired", "unmatched", "clusters", "missed"}
    assert assessed["input_sha256"] == raw["input_sha256"] and assessed["readings"] == raw["readings"]


def test_a_read_only_tailscale_session_cannot_score_a_history(tmp_path):
    from krellbot.api.tailnet import write_remote_scope
    from tests.test_tailnet_session_read_only_scope import _code, _serve, _tailnet_session

    home = tmp_path / "home"
    with _serve(tmp_path, home, tailnet=True) as server:
        remote = _tailnet_session(server)
        status, _, body = remote.send("POST", ROUTE, history())
        assert (status, _code(body)) == (403, "remote_read_only")
        write_remote_scope(home, "full")
        status, _, body = remote.send("POST", ROUTE, history())
        assert (status, json.loads(body)) == (400, REFUSED)
