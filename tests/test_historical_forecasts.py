"""Forecasts made after the fact are scored from one document only, never from or into the local registry."""

import copy
import json
import sqlite3
import time
from contextlib import closing
from decimal import ROUND_DOWN, localcontext

import pytest

from krellbot.application.forecast_scores import frozen_scores
from krellbot.application.forecasts import ForecastRegistry
from krellbot.application.historical_forecasts import historical_scores
from krellbot.application.observation_store import ObservationStore
from krellbot.predictions.replay import _digest, capture
from tests import test_prediction_market_workflow as events
from tests.test_forecast_registry import declared
from tests.test_markets_read_api import call
from tests.test_polymarket_public_binary_markets import NOW
from tests.test_prediction_replay_refusals import tree

workstation = events.workstation
PATH = "/api/v1/prediction-forecasts/history"
DAY = 86_400_000
LATER = NOW + 60 * DAY
MESSAGE = "Check the forecast history: every field, time, outcome and reading."
REFUSED = {"error": {"code": "invalid_history", "message": MESSAGE}}
BASIS = {
    "document_bytes": "sha256",
    "reading_bytes": "sha256",
    "reading_contents": "declared",
    "midpoints": "declared",
    "times": "declared",
    "probabilities": "declared",
    "outcomes": "declared",
    "events": "declared",
}


def clock():
    return LATER


@pytest.fixture
def readings(workstation, tmp_path):
    """One public Kalshi and one public Polymarket reading, as a capture records them."""
    _, _, venues = workstation
    kalshi = capture(tmp_path, "kalshi", events.KALSHI_ID, venues)
    polymarket = capture(tmp_path, "polymarket", "123", venues)
    return {"kalshi": kalshi, "polymarket": polymarket}


def renamed(reading, market_id):
    """The same reading under another Kalshi market ID."""
    reading = copy.deepcopy(reading)
    reading["market_id"] = market_id
    reading["observations"][0]["market"]["id"]["market_ticker"] = market_id
    return reading


def forecast(reading, **changes):
    """A forecast made a second after its reading, settled an hour after its market closed."""
    raw = reading["observations"][0]
    seen, close = raw["captured_at_ms"], raw["market"]["close_ts_ms"]
    return {
        **declared(
            provider=reading["provider"],
            market_id=reading["market_id"],
            probability_yes="0.8",
            as_of_ms=seen,
            expires_at_ms=seen + DAY,
        ),
        "declared_ms": seen + 1000,
        "close_ms": close,
        "event_ticker": raw["market"]["event_ticker"],
        "family": "election",
        "result": "yes",
        "outcome_ms": close + 3_600_000,
        "reading": reading,
        **changes,
    }


def unread(market_id, **changes):
    """A settled Kalshi forecast with no reading."""
    return {
        **declared(market_id=market_id, probability_yes="0.8", as_of_ms=NOW, expires_at_ms=NOW + DAY),
        "declared_ms": NOW + 1000,
        "close_ms": NOW + DAY,
        "event_ticker": market_id + "-EVENT",
        "family": "election",
        "result": "yes",
        "outcome_ms": NOW + DAY + 3_600_000,
        "reading": None,
        **changes,
    }


def history(*rows):
    return {"format": "forecast-history/v1", "rows": list(rows)}


def sample(readings):
    return history(
        forecast(readings["kalshi"]),
        forecast(readings["polymarket"], result="no", probability_yes="0.3"),
        unread("KX-VOID", result="void"),
        unread("KX-PENDING", result="pending", outcome_ms=None),
        unread("KX-SKIP", probability_yes=None, skip_reason="insufficient_history"),
    )


def post(app, headers, raw):
    raw = raw if isinstance(raw, bytes) else json.dumps(raw).encode()
    extra = [("Content-Type", "application/json"), ("Content-Length", str(len(raw)))]
    return call(app, PATH, [*headers, *extra], "POST", raw)


def test_forecasts_made_after_the_fact_are_scored_from_the_document_alone(workstation, readings, tmp_path):
    app, headers, venues = workstation
    data = sample(readings)
    output = historical_scores(data, clock_ms=clock)
    assert output["made"] == "after_the_fact" and output["registry"] == "untouched"
    assert output["basis"] == BASIS
    assert output["excluded"] == {"skipped": 1, "pending": 1, "void": 1}
    scores = output["scores"]
    assert (scores["n"], scores["paired"], scores["unmatched"]) == (2, 2, 0)
    # YES at 0.8 and NO at 0.3, beside midpoints of 0.45 and 0.585.
    assert scores["paired_brier"] == "0.065" and scores["midpoint_brier"] == "0.3223625"
    assert scores["difference"] == "0.2573625"
    # Two providers in one family make one event group, so there is no interval.
    assert scores["clusters"] == 1 and scores["interval"] is None

    def frame(provider):
        reading = readings[provider]
        found = {"provider": provider, "market_id": reading["market_id"], "horizon": "resolution"}
        return {**found, "frame_sha256": _digest(reading["observations"][0])}

    assert output["readings"] == [frame("kalshi"), frame("polymarket")]
    assert output["input_sha256"] == _digest(data)
    assert output["result_sha256"] == _digest({k: v for k, v in output.items() if k != "result_sha256"})
    text = json.dumps(output)
    assert "declared model" not in text and "fit-1" not in text
    assert all(word not in text for word in ("pnl", "profit", "return", "balance", "fill"))

    # A home with a declared forecast on the same contract: the route reads and writes none of it.
    registry = ForecastRegistry(tmp_path, clock_ms=lambda: NOW)
    assert registry.declare(declared(market_id=events.KALSHI_ID, as_of_ms=NOW, expires_at_ms=NOW + DAY))
    before = registry.rows()
    files = tree(tmp_path)
    venues.ms = LATER
    host, origin, cookie, csrf = headers
    for refused in (
        [host, origin, cookie],
        [host, origin, csrf],
        [host, ("Origin", "http://evil.example"), cookie, csrf],
        [("Host", "evil.example"), origin, cookie, csrf],
    ):
        assert post(app, refused, data)[0] == 403
    status, extra, body = post(app, headers, data)
    assert (status, body) == (200, output) and extra["cache-control"] == "no-store"
    assert tree(tmp_path) == files
    assert registry.rows() == before
    assert frozen_scores(tmp_path) == {"state": "unlocked"}


def test_the_route_reads_no_local_record_and_waits_on_no_lock(workstation, readings, tmp_path):
    app, headers, venues = workstation
    data = sample(readings)
    expected = historical_scores(data, clock_ms=clock)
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


def test_no_reading_from_the_decision_or_after_it_supplies_a_midpoint(readings):
    kalshi = readings["kalshi"]
    seen = kalshi["observations"][0]["captured_at_ms"]

    def changed(market_id, edit):
        reading = renamed(kalshi, market_id)
        edit(reading, reading["observations"][0])
        return forecast(reading)

    def crossed(_, raw):
        raw["book"].update(yes_asks=[{"price": "0.4000", "quantity": "20.00"}])
        raw["book"].update(no_bids=[{"price": "0.6000", "quantity": "20.00"}])

    rows = [
        # Captured after the forecast's source time.
        forecast(renamed(kalshi, "KX-A"), as_of_ms=seen - 1),
        # Captured at the decision itself.
        forecast(renamed(kalshi, "KX-B"), declared_ms=seen),
        # More than a minute old at the decision.
        forecast(renamed(kalshi, "KX-C"), declared_ms=seen + 60_001),
        # Fixture data, another event, a crossed book and a settled market.
        changed("KX-D", lambda r, _: r.update(source="Fixture")),
        forecast(renamed(kalshi, "KX-E"), event_ticker="KXOTHER-26DEC"),
        changed("KX-F", crossed),
        changed("KX-G", lambda _, raw: raw["market"].update(result="yes")),
    ]
    output = historical_scores(history(*rows), clock_ms=clock)
    assert output["scores"]["n"] == output["scores"]["unmatched"] == len(rows)
    assert output["scores"]["midpoint_brier"] is None and output["readings"] == []
    # The same reading a second before the decision supplies one.
    assert historical_scores(history(forecast(kalshi)), clock_ms=clock)["scores"]["paired"] == 1


def test_a_book_typed_into_the_document_pairs_so_reading_contents_count_as_declared(readings):
    typed = copy.deepcopy(readings["kalshi"])
    raw = typed["observations"][0]
    raw["book"].update(
        yes_bids=[{"price": "0.9000", "quantity": "20.00"}],
        yes_asks=[{"price": "0.9200", "quantity": "20.00"}],
        no_bids=[{"price": "0.0800", "quantity": "20.00"}],
        no_asks=[{"price": "0.1000", "quantity": "20.00"}],
    )
    captured = historical_scores(history(forecast(readings["kalshi"])), clock_ms=clock)
    output = historical_scores(history(forecast(typed)), clock_ms=clock)
    # YES at 0.8 beside the captured midpoint of 0.45, then beside a typed-in one of 0.91.
    assert captured["scores"]["difference"] == "0.2625"
    assert output["scores"]["paired"] == 1 and output["scores"]["difference"] == "-0.0319"
    # The digest only identifies the bytes that were read. Prices, times, the source label and midpoints are declared.
    assert output["readings"][0]["frame_sha256"] == _digest(raw)
    assert output["basis"]["reading_bytes"] == "sha256"
    assert output["basis"]["reading_contents"] == output["basis"]["midpoints"] == "declared"


def refusals(readings):
    kalshi, polymarket = readings["kalshi"], readings["polymarket"]
    good = forecast(kalshi)
    seen = good["as_of_ms"]

    def reading(edit):
        changed = copy.deepcopy(kalshi)
        edit(changed, changed["observations"][0])
        return history(forecast(changed))

    swapped = copy.deepcopy(polymarket)
    raw = swapped["observations"][0]
    for part in (raw, raw["book"]):
        part["instrument"]["no_asset_id"] = part["instrument"]["yes_asset_id"]
    return {
        "no rows": history(),
        "too many rows": history(*[unread(f"KX-{n}") for n in range(2001)]),
        "another format": {"format": "forecast-history/v2", "rows": [good]},
        "an extra document field": {**history(good), "notes": "CANARY"},
        "rows not a list": {"format": "forecast-history/v1", "rows": {"0": good}},
        "a repeated forecast": history(good, good),
        "one contract, two outcomes": history(good, {**good, "horizon": "1h", "result": "no"}),
        "one contract, two events": history(good, {**good, "horizon": "1h", "event_ticker": "KXOTHER-26DEC"}),
        "one contract, two families": history(good, {**good, "horizon": "1h", "family": "other"}),
        "an extra row field": history({**good, "code": "CANARY"}),
        "a missing row field": history({k: v for k, v in good.items() if k != "family"}),
        "decided before its source": history({**good, "declared_ms": seen - 1}),
        "decided at its close": history({**good, "declared_ms": good["close_ms"]}),
        "decided at its expiry": history({**good, "declared_ms": good["expires_at_ms"]}),
        "a lead time past the close": history({**good, "horizon": "24h"}),
        "closed in the future": history({**good, "close_ms": LATER + 1, "outcome_ms": LATER + 2}),
        "an outcome before the close": history({**good, "outcome_ms": good["close_ms"] - 1}),
        "an outcome in the future": history({**good, "outcome_ms": LATER + 1}),
        "pending with an outcome time": history({**good, "result": "pending"}),
        "settled without an outcome time": history({**good, "outcome_ms": None}),
        "an unknown result": history({**good, "result": "unresolved"}),
        "a boolean as a time": history({**good, "declared_ms": True}),
        "a float as a time": history({**good, "declared_ms": float(good["declared_ms"])}),
        "a float as a close time": history({**good, "close_ms": float(good["close_ms"])}),
        "a float as an outcome time": history({**good, "outcome_ms": float(good["outcome_ms"])}),
        "an infinite time": history({**good, "outcome_ms": float("inf")}),
        "a time past year 9999": history({**good, "outcome_ms": 10**20}),
        "a probability as a number": history({**good, "probability_yes": 0.8}),
        "a probability of NaN": history({**good, "probability_yes": "NaN"}),
        "a probability in exponent form": history({**good, "probability_yes": "8e-1"}),
        "an unprintable source": history({**good, "source": "model \ud800"}),
        "a bad family": history({**good, "family": "a family"}),
        "a bad event": history({**good, "event_ticker": "../event"}),
        "a reading of another market": history({**good, "reading": polymarket}),
        "a reading in another format": reading(lambda r, _: r.update(format="CANARY")),
        "a reading with two observations": reading(lambda r, raw: r["observations"].append(raw)),
        "a reading with an extra field": reading(lambda r, _: r.update(notes="CANARY")),
        "an observation with an extra field": reading(lambda _, raw: raw.update(notes="CANARY")),
        "an unreadable price": reading(lambda _, raw: raw["book"]["yes_bids"][0].update(price="0.4x")),
        "a NaN in provider text": reading(lambda _, raw: raw["market"].update(extra=float("nan"))),
        "a lone surrogate in provider text": reading(lambda _, raw: raw["market"].update(title="\udc00")),
        "a reading that is text": history({**good, "reading": "CANARY"}),
        "coincident Polymarket tokens": history(forecast(swapped)),
    }


def test_inconsistent_unbounded_or_malformed_documents_never_score(readings):
    for name, data in refusals(readings).items():
        try:
            historical_scores(data, clock_ms=clock)
        except ValueError:
            continue
        pytest.fail(f"Scored a document with {name}.")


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
    ):
        status, extra, body = post(app, headers, raw)
        assert status == 400 and set(body) == {"error"} and set(body["error"]) == {"code", "message"}
        assert "CANARY" not in json.dumps(body) and extra["cache-control"] == "no-store"
    status, _, body = post(app, headers, b" " * (2 * 1024 * 1024 + 1))
    assert (status, body["error"]["code"]) == (413, "payload_too_large")


def test_scores_and_digests_ignore_row_order_and_the_callers_decimal_context(readings):
    data = history(
        forecast(readings["kalshi"]),
        forecast(readings["polymarket"], result="no", probability_yes="0.3", family="weather"),
        unread("KX-VOID", result="void"),
    )
    expected = historical_scores(data, clock_ms=clock)
    assert expected == historical_scores(copy.deepcopy(data), clock_ms=clock)
    assert expected["scores"]["clusters"] == 2 and expected["scores"]["interval"] is not None
    reordered = historical_scores(history(*data["rows"][::-1]), clock_ms=clock)
    assert reordered["input_sha256"] != expected["input_sha256"]
    assert all(reordered[key] == expected[key] for key in ("scores", "readings", "excluded"))
    with localcontext() as ctx:
        ctx.prec = 1
        ctx.rounding = ROUND_DOWN
        assert historical_scores(data, clock_ms=clock) == expected


def test_a_shared_event_joins_two_families_into_one_group(readings):
    kalshi = forecast(readings["kalshi"], family="a")
    polymarket = forecast(readings["polymarket"], family="b")
    assert historical_scores(history(kalshi, polymarket), clock_ms=clock)["scores"]["clusters"] == 2
    # Another market in the Kalshi event, in the Polymarket family, links the two.
    bridge = forecast(renamed(readings["kalshi"], "KX-BRIDGE"), family="b")
    assert historical_scores(history(kalshi, polymarket, bridge), clock_ms=clock)["scores"]["clusters"] == 1


def test_a_read_only_tailscale_session_is_refused_like_the_other_research_posts(tmp_path):
    from krellbot.api.tailnet import write_remote_scope
    from tests.test_tailnet_session_read_only_scope import _code, _serve, _tailnet_session

    home = tmp_path / "home"
    with _serve(tmp_path, home, tailnet=True) as server:
        remote = _tailnet_session(server)
        for path in (PATH, "/api/v1/research/paired-simulation", "/api/v1/prediction-replay"):
            status, _, body = remote.send("POST", path, history())
            assert (status, _code(body)) == (403, "remote_read_only"), path
        write_remote_scope(home, "full")
        status, _, body = remote.send("POST", PATH, history())
        assert (status, json.loads(body)) == (400, REFUSED)
