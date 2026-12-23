"""The denominator includes forecasts without trading decisions, pending events and explicit skips."""

import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from decimal import Decimal

import pytest

from krellbot.application.forecasts import ForecastRegistry
from krellbot.storage.database import StoreBusy
from tests import test_prediction_run_recovery as recovery
from tests.test_event_paper_ledger import NOW
from tests.test_markets_read_api import HOST, call, session
from tests.test_ns06_api import _build_app

fixture = recovery.fixture
HOUR = 3_600_000
FAR = NOW + 30 * 86_400_000
FINAL = {"provider_status": "finalized", "lifecycle": "finalized", "result": "yes", "settlement_value": Decimal(1)}
CLOSED = {"provider_status": "closed", "lifecycle": "closed"}
DECLARE = "/api/v1/prediction-forecasts"
OBSERVE = DECLARE + "/observe"
CHECK = {"provider": "kalshi", "market_id": "BINARY"}


def post(app, path, headers, body, *, size=None):
    raw = json.dumps(body).encode()
    raw = raw if size is None else raw.ljust(size)
    extra = [("Content-Length", str(len(raw))), ("Content-Type", "application/json")]
    return call(app, path, [*headers, *extra], "POST", raw)


def provide(monkeypatch, clock, client):
    """The workstation reads the fixture provider on the fixture clock."""
    monkeypatch.setattr("time.time_ns", lambda: clock.ms * 1_000_000)
    monkeypatch.setattr("krellbot.api.predictions.prediction_providers", lambda **kw: {"kalshi": client})


def seen(client, clock, at, **change):
    """The provider's market read at ``at``, trading until FAR unless changed."""
    clock.ms = at
    return replace(client.get_paper_market("BINARY"), **{"close_ts_ms": FAR, **change})


def scored(registry):
    return {row["horizon"]: (row["outcome"], row["target_yes"]) for row in registry.rows()}


def declared(**change):
    return {
        "provider": "kalshi",
        "market_id": "BINARY",
        "horizon": "resolution",
        "source": "declared model",
        "input_version": "fit-1",
        "probability_yes": "0.4",
        "as_of_ms": NOW,
        "expires_at_ms": NOW + 3_600_000,
        **change,
    }


def test_arm_is_predeclared_and_no_fill_or_updates_can_change_sample(tmp_path, fixture):
    svc, clock, client, config = fixture
    svc.command("arm", config)
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    (first,) = registry.rows()
    assert first["probability_yes"] == "0.77" and first["declared_ms"] == clock.ms
    assert first["outcome"] == "pending" and first["run_id"] == "forecast"
    client.down = True
    assert svc.command("tick", {"run_id": "forecast", "request_id": "failed"})["last_decision"]["status"] == "refused"
    clock.ms += 200
    svc.command("arm", {**config, "run_id": "another", "probability_yes": "0.1", "source": "revised"})
    assert not registry.declare(declared(probability_yes="0.22"))
    (row,) = ForecastRegistry(tmp_path).rows()
    assert row == first
    assert registry.declare(declared(horizon="1h"))
    assert registry.declare(declared(provider="polymarket", market_id="123"))
    assert len(registry.rows()) == 3


def test_re_arming_an_existing_run_declares_nothing(tmp_path, fixture):
    svc, clock, _, config = fixture
    svc.command("arm", config)
    # Like a run armed before the registry existed.
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db, db:
        db.execute("DROP TABLE forecast_v1")
    clock.ms += 100
    assert svc.command("arm", config)["state"] == "armed"
    assert ForecastRegistry(tmp_path).rows() == []


def test_no_arm_forecast_skip_and_void_stay_visible_without_claim(tmp_path, fixture):
    svc, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    assert registry.declare(declared())
    assert registry.declare(declared(market_id="SKIP", probability_yes=None, skip_reason="insufficient_history"))
    assert not registry.declare(declared(market_id="SKIP"))
    assert not svc.status()["runs"]
    clock.ms += 100
    market = client.get_paper_market("BINARY")
    registry.observe(replace(market, provider_status="finalized", lifecycle="finalized", result="void"))
    rows = registry.rows()
    assert {row["outcome"] for row in rows} == {"pending", "void"}
    assert sum(row.get("skip_reason") == "insufficient_history" for row in rows) == 1
    assert all(row["target_yes"] is None for row in rows)
    assert not (tmp_path / "run" / "prediction-runs.enabled").exists()


def test_settled_observation_once_and_no_retroactive_evidence(tmp_path, fixture):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    registry.declare(declared())
    clock.ms += 1
    registry.observe(client.get_paper_market("BINARY"))
    (proven,) = registry.rows()
    # A close stamped before registration arrives late. It is not evidence.
    clock.ms -= 2
    registry.observe(replace(client.get_paper_market("BINARY"), **CLOSED))
    assert registry.rows() == [proven]
    client.final = True
    clock.ms += 100
    row = client.get_paper_market("BINARY")
    registry.observe(row)
    registry.observe(row)
    (result,) = registry.rows()
    assert result["outcome"] == "settled" and result["target_yes"] == "1"
    assert result["outcome_ms"] == clock.ms
    registry.observe(replace(row, result="no", settlement_value=None))
    (disputed,) = registry.rows()
    assert disputed["outcome"] == "disputed" and disputed["target_yes"] is None


@pytest.mark.parametrize(
    "patch",
    [
        {"probability_yes": None},
        {"probability_yes": "NaN"},
        {"probability_yes": "1.5"},
        {"probability_yes": True},
        {"provider": "foo"},
        {"horizon": "1second"},
        {"as_of_ms": NOW + 200},
        {"expires_at_ms": NOW},
        {"source": "bad\nsource"},
        {"skip_reason": "not_enough_data"},
        {"target_yes": 1},
        {"run_id": "private"},
    ],
)
def test_malformed_or_future_declaration_never_becomes_an_eligible_row(tmp_path, patch):
    registry = ForecastRegistry(tmp_path, clock_ms=lambda: NOW + 100)
    with pytest.raises(ValueError):
        registry.declare(declared(**patch))
    assert registry.rows() == []


def test_registry_uses_guarded_session_without_trading_even_during_freeze(tmp_path, monkeypatch):
    from krellbot.application import live_gate

    app = _build_app(tmp_path)
    headers = session(app)
    monkeypatch.setattr("time.time_ns", lambda: (NOW + 5) * 1_000_000)
    live_gate.engage_kill(tmp_path, reason="test", now=1)
    url = "/api/v1/prediction-forecasts"

    def post(h):
        raw = json.dumps(declared()).encode()
        return call(
            app, url, [*h, ("Content-Length", str(len(raw))), ("Content-Type", "application/json")], "POST", raw
        )

    assert call(app, url, [HOST])[0] == 403
    assert post(headers[:-1])[0] == 403
    assert post(headers)[2] == {"registered": True}
    assert post(headers)[2] == {"registered": False}
    assert len(call(app, url, headers)[2]["forecasts"]) == 1
    assert not (tmp_path / "run" / "prediction-runs.enabled").exists()


def test_refresh_uses_only_independent_observation_and_enforces_lead_time(tmp_path, fixture, monkeypatch):
    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    headers = session(app)
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    registry.declare(declared(horizon="1h"))
    clock.ms += 100
    monkeypatch.setattr("time.time_ns", lambda: clock.ms * 1_000_000)
    monkeypatch.setattr("krellbot.api.predictions.prediction_providers", lambda **kw: {"kalshi": client})
    url = "/api/v1/prediction-forecasts/observe"

    def observe(body):
        raw = json.dumps({"provider": "kalshi", "market_id": "BINARY", **body}).encode()
        return call(
            app, url, [*headers, ("Content-Length", str(len(raw))), ("Content-Type", "application/json")], "POST", raw
        )

    assert observe({"result": "yes"})[0] == 400
    client.final = True
    market = replace(client.get_paper_market("BINARY"), close_ts_ms=clock.ms)
    monkeypatch.setattr(client, "get_paper_market", lambda key: market)
    assert observe({})[0] == 200
    (row,) = registry.rows()
    assert row["outcome"] == "late" and row["target_yes"] is None
    assert not registry.declare(declared(horizon="7d"))


def test_outcome_check_refuses_a_request_without_session_csrf_or_loopback_origin(tmp_path, fixture, monkeypatch):
    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    host, origin, cookie, csrf = session(app)
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    registry.declare(declared())
    clock.ms += 5
    reads = []
    monkeypatch.setattr("time.time_ns", lambda: clock.ms * 1_000_000)
    monkeypatch.setattr(
        "krellbot.api.predictions.prediction_providers", lambda **kw: reads.append(kw) or {"kalshi": client}
    )
    refused = {
        "csrf required": [host, origin, cookie],
        "session required": [host, origin, csrf],
        "origin not loopback": [host, ("Origin", "http://example.com"), cookie, csrf],
    }
    for detail, headers in refused.items():
        assert post(app, OBSERVE, headers, CHECK)[::2] == (403, {"detail": detail})
    assert reads == [] and registry.rows()[0]["undecided_ms"] is None
    assert post(app, OBSERVE, [host, origin, cookie, csrf], CHECK)[::2] == (200, {"checked": True})
    assert registry.rows()[0]["undecided_ms"] == clock.ms


@pytest.mark.parametrize(("path", "limit"), [(DECLARE, 8192), (OBSERVE, 1024)])
def test_forecast_routes_take_a_body_up_to_their_limit_and_refuse_a_larger_one(
    tmp_path, fixture, monkeypatch, path, limit
):
    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    headers = session(app)
    provide(monkeypatch, clock, client)
    if path == OBSERVE:
        ForecastRegistry(tmp_path, clock_ms=clock).declare(declared())
    body, reply = (CHECK, {"checked": True}) if path == OBSERVE else (declared(), {"registered": True})
    status, _, refused = post(app, path, headers, body, size=limit + 1)
    assert status == 413 and refused["error"]["code"] == "payload_too_large"
    assert post(app, path, headers, body, size=limit)[::2] == (200, reply)


@pytest.mark.parametrize("reply", ["malformed", "another contract"])
def test_unusable_provider_reply_to_an_outcome_check_is_a_provider_error(tmp_path, fixture, monkeypatch, reply):
    from krellbot.data.kalshi_public import MalformedKalshiData

    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    headers = session(app)
    ForecastRegistry(tmp_path, clock_ms=clock).declare(declared())
    clock.ms += 5
    read = client.get_paper_market

    def unusable(market_id):
        if reply == "malformed":
            raise MalformedKalshiData("Malformed Kalshi response from /markets/BINARY")
        return read("OTHER")

    monkeypatch.setattr(client, "get_paper_market", unusable)
    provide(monkeypatch, clock, client)
    status, _, body = post(app, OBSERVE, headers, CHECK)
    assert (status, body["error"]["code"]) == (502, "prediction_bad_response")


def test_outcome_check_stamped_before_a_new_declaration_skips_only_that_record(tmp_path, fixture, monkeypatch):
    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    headers = session(app)
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    declared_at = clock.ms
    registry.declare(declared())
    clock.ms += 1000
    registry.declare(declared(horizon="1h"))
    clock.ms += 5
    # Kalshi's Date header has whole seconds, so a reading made after the
    # one-hour declaration can carry an earlier stamp.
    market = client.get_paper_market("BINARY")
    readings = iter(
        [
            replace(market, observed_at_ms=declared_at + 500),
            replace(market, observed_at_ms=declared_at + 999, **FINAL),
            replace(market, **FINAL),
        ]
    )
    monkeypatch.setattr(client, "get_paper_market", lambda market_id: next(readings))
    provide(monkeypatch, clock, client)
    assert post(app, OBSERVE, headers, CHECK)[::2] == (200, {"checked": True})
    rows = {row["horizon"]: row for row in registry.rows()}
    assert rows["resolution"]["undecided_ms"] == declared_at + 500 and rows["1h"]["undecided_ms"] is None
    assert post(app, OBSERVE, headers, CHECK)[::2] == (200, {"checked": True})
    assert scored(registry) == {"resolution": ("settled", "1"), "1h": ("pending", None)}
    assert post(app, OBSERVE, headers, CHECK)[::2] == (200, {"checked": True})
    assert scored(registry) == {"resolution": ("settled", "1"), "1h": ("late", None)}


def test_registry_write_failure_rolls_back_new_arm(tmp_path, fixture, monkeypatch):
    svc, _, _, config = fixture

    def fail(*args):
        raise ValueError("invalid declaration")

    monkeypatch.setattr("krellbot.application.forecasts.declare_arm", fail)
    with pytest.raises(ValueError, match="invalid declaration"):
        svc.command("arm", config)
    assert not svc.status()["runs"]


def test_early_finalization_without_provider_settlement_time_cannot_create_lead_time(tmp_path, fixture):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    registry.declare(declared(horizon="1h"))
    clock.ms += 100
    client.final = True
    row = replace(client.get_paper_market("BINARY"), settled_ts_ms=None, close_ts_ms=clock.ms + 7_200_000)
    registry.observe(row)
    (only,) = registry.rows()
    assert only["outcome"] == "late" and only["target_yes"] is None


@pytest.mark.parametrize("settled_after_ms", [None, 50])
def test_result_already_public_at_registration_is_never_scored_without_undecided_evidence(
    tmp_path, fixture, settled_after_ms
):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    declared_at = clock.ms
    assert registry.declare(declared())
    # The market finalized early, before registration. The provider gives no
    # settlement time, or one after registration because settling took time.
    settled = None if settled_after_ms is None else declared_at + settled_after_ms
    registry.observe(seen(client, clock, declared_at + 100, settled_ts_ms=settled, **FINAL))
    assert scored(registry) == {"resolution": ("late", None)}


@pytest.mark.parametrize(("open_after_ms", "expected"), [(0, ("late", None)), (1, ("settled", "1"))])
def test_resolution_forecast_needs_an_open_market_reading_after_registration(
    tmp_path, fixture, open_after_ms, expected
):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    declared_at = clock.ms
    registry.declare(declared())
    registry.observe(seen(client, clock, declared_at + open_after_ms))
    (pending,) = registry.rows()
    assert pending["outcome"] == "pending" and pending["target_yes"] is None
    registry.observe(seen(client, clock, declared_at + 100, **FINAL))
    assert scored(registry) == {"resolution": expected}


@pytest.mark.parametrize(("last_open_ms", "one_hour"), [(HOUR - 1, ("late", None)), (HOUR, ("settled", "1"))])
def test_each_horizon_needs_undecided_evidence_covering_its_full_lead_time(tmp_path, fixture, last_open_ms, one_hour):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    declared_at = clock.ms
    for horizon in ("resolution", "1h", "24h", "7d"):
        assert registry.declare(declared(horizon=horizon))
    registry.observe(seen(client, clock, declared_at + last_open_ms))
    (row, *_) = registry.rows()
    assert row["undecided_ms"] == declared_at + last_open_ms
    registry.observe(seen(client, clock, declared_at + 2 * HOUR, **FINAL))
    assert scored(registry) == {
        "resolution": ("settled", "1"),
        "1h": one_hour,
        "24h": ("late", None),
        "7d": ("late", None),
    }


@pytest.mark.parametrize(
    "state",
    [
        {"provider_status": "inactive", "lifecycle": "paused"},
        CLOSED,
        {"provider_status": "determined", "lifecycle": "determined", "result": "yes"},
        {"result": "yes"},
        {"settlement_value": Decimal(1)},
        {"settled_ts_ms": NOW + 50},
        {"close_ts_ms": NOW + 50},
        {"provider_status": "mystery", "lifecycle": "unknown"},
    ],
)
def test_market_not_plainly_open_with_no_result_is_no_proof_the_event_was_undecided(tmp_path, fixture, state):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    declared_at = clock.ms
    registry.declare(declared())
    registry.observe(seen(client, clock, declared_at + 100, **state))
    (pending,) = registry.rows()
    assert pending["undecided_ms"] is None and pending["not_open_ms"] == declared_at + 100
    registry.observe(seen(client, clock, declared_at + 200, **FINAL))
    assert scored(registry) == {"resolution": ("late", None)}


def test_open_reading_after_any_other_state_never_extends_proof(tmp_path, fixture):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    declared_at = clock.ms
    registry.declare(declared())
    registry.declare(declared(horizon="1h"))
    registry.observe(seen(client, clock, declared_at + 10))
    registry.observe(seen(client, clock, declared_at + 20, **CLOSED))
    registry.observe(seen(client, clock, declared_at + 2 * HOUR))
    assert {(row["undecided_ms"], row["not_open_ms"]) for row in registry.rows()} == {
        (declared_at + 10, declared_at + 20)
    }
    registry.observe(seen(client, clock, declared_at + 3 * HOUR, **FINAL))
    assert scored(registry) == {"resolution": ("settled", "1"), "1h": ("late", None)}


def test_older_reading_never_extends_proof_and_a_conflicting_one_discards_it(tmp_path, fixture):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    declared_at = clock.ms
    registry.declare(declared(horizon="1h"))
    registry.observe(seen(client, clock, declared_at + 2 * HOUR))
    registry.observe(seen(client, clock, declared_at + 2 * HOUR))
    registry.observe(seen(client, clock, declared_at + HOUR))
    (row,) = registry.rows()
    assert row["undecided_ms"] == declared_at + 2 * HOUR and row["not_open_ms"] is None
    # A reading stamped before the proof shows the market closed. The two disagree.
    registry.observe(seen(client, clock, declared_at + HOUR // 2, **CLOSED))
    registry.observe(seen(client, clock, declared_at + 3 * HOUR))
    (row,) = registry.rows()
    assert row["undecided_ms"] is None and row["not_open_ms"] == declared_at + HOUR // 2
    registry.observe(seen(client, clock, declared_at + 4 * HOUR, **FINAL))
    assert scored(registry) == {"1h": ("late", None)}


@pytest.mark.parametrize("final_time", ["close_ts_ms", "settled_ts_ms"])
def test_provider_close_or_settlement_before_the_proof_withdraws_it(tmp_path, fixture, final_time):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    declared_at = clock.ms
    registry.declare(declared(horizon="1h"))
    registry.observe(seen(client, clock, declared_at + 2 * HOUR))
    final = seen(client, clock, declared_at + 3 * HOUR, **FINAL, **{final_time: declared_at + 90 * 60_000})
    registry.observe(final)
    assert scored(registry) == {"1h": ("late", None)}


@pytest.mark.parametrize(
    "outcome",
    [
        {"provider_status": "determined", "lifecycle": "determined"},
        {"provider_status": "disputed", "lifecycle": "disputed"},
        {"provider_status": "amended", "lifecycle": "amended"},
        {"result": "yes"},
        {"settlement_value": Decimal(1)},
        {"settled_ts_ms": NOW + 20},
    ],
)
def test_forecast_declared_after_a_stored_outcome_reading_never_gets_a_target(tmp_path, fixture, outcome):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    declared_at = clock.ms
    assert registry.declare(declared())
    registry.observe(seen(client, clock, declared_at + 10, **outcome))
    clock.ms = declared_at + 20
    assert registry.declare(declared(horizon="1h"))
    # The provider shows the market open again, as after a reset Polymarket proposal.
    registry.observe(seen(client, clock, declared_at + 20 + HOUR))
    rows = {row["horizon"]: row for row in registry.rows()}
    assert rows["1h"]["outcome"] == "pending" and rows["1h"]["decided_ms"] == declared_at + 10
    registry.observe(seen(client, clock, declared_at + 3 * HOUR, **FINAL))
    assert scored(registry) == {"resolution": ("late", None), "1h": ("late", None)}


def test_clock_stepping_back_cannot_place_a_stored_outcome_after_a_later_declaration(tmp_path, fixture):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    declared_at = clock.ms
    assert registry.declare(declared())
    registry.observe(seen(client, clock, declared_at + 50, provider_status="determined", lifecycle="determined"))
    clock.ms = declared_at + 20
    assert registry.declare(declared(horizon="1h"))
    registry.observe(seen(client, clock, declared_at + 20 + HOUR))
    registry.observe(seen(client, clock, declared_at + 3 * HOUR, **FINAL))
    assert scored(registry) == {"resolution": ("late", None), "1h": ("late", None)}


@pytest.mark.parametrize("stop", [{"provider_status": "inactive", "lifecycle": "paused"}, CLOSED])
def test_pause_or_close_before_a_declaration_leaves_it_eligible(tmp_path, fixture, stop):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    declared_at = clock.ms
    assert registry.declare(declared())
    registry.observe(seen(client, clock, declared_at + 10, **stop))
    clock.ms = declared_at + 20
    assert registry.declare(declared(horizon="1h"))
    registry.observe(seen(client, clock, declared_at + 20 + HOUR))
    registry.observe(seen(client, clock, declared_at + 3 * HOUR, **FINAL))
    # The earlier record saw the stop after its registration, so its proof stayed frozen.
    assert scored(registry) == {"resolution": ("late", None), "1h": ("settled", "1")}


def test_reading_stamped_before_a_declaration_counts_only_if_it_shows_an_outcome(tmp_path, fixture):
    from krellbot.application.forecasts import note_market
    from krellbot.storage.database import OperationalStore

    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    declared_at = clock.ms
    assert registry.declare(declared())
    clock.ms = declared_at + 1000
    assert registry.declare(declared(horizon="1h"))
    clock.ms += 5

    def stamped(at, **change):
        return replace(client.get_paper_market("BINARY"), observed_at_ms=at, close_ts_ms=FAR, **change)

    # Readings stamped before the one-hour declaration arrive after it.
    registry.observe(stamped(declared_at + 500))
    registry.observe(stamped(declared_at + 600, **CLOSED))
    store = OperationalStore(tmp_path / "ops.sqlite")
    with closing(store.connect()):
        finalized = {"provider_status": "finalized", "lifecycle": "finalized"}
        note_market(store, stamped(declared_at + 900, **finalized), clock.ms)
        note_market(store, stamped(declared_at + 950, **finalized), clock.ms)
    rows = {row["horizon"]: row for row in registry.rows()}
    assert rows["resolution"]["undecided_ms"] == declared_at + 500
    assert (rows["1h"]["undecided_ms"], rows["1h"]["not_open_ms"], rows["1h"]["decided_ms"]) == (
        None,
        None,
        declared_at + 900,
    )
    registry.observe(seen(client, clock, declared_at + 1000 + 2 * HOUR))
    registry.observe(seen(client, clock, declared_at + 3 * HOUR, **FINAL))
    assert scored(registry) == {"resolution": ("settled", "1"), "1h": ("late", None)}


def test_paper_arm_after_a_stored_outcome_reading_never_gets_a_target(tmp_path, fixture):
    svc, clock, client, config = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    declared_at = clock.ms
    assert registry.declare(declared(horizon="1h"))
    registry.observe(seen(client, clock, declared_at + 10, provider_status="determined", lifecycle="determined"))
    clock.ms = declared_at + 20
    svc.command("arm", config)
    clock.ms += 1
    client.frozen = True
    assert svc.command("tick", {"run_id": "forecast", "request_id": "first"})["last_decision"]["status"] == "waiting"
    rows = {row["horizon"]: row for row in registry.rows()}
    assert (rows["resolution"]["undecided_ms"], rows["resolution"]["decided_ms"]) == (clock.ms, declared_at + 10)
    client.final = True
    clock.ms += 100
    registry.observe(client.get_paper_market("BINARY"))
    assert scored(registry) == {"resolution": ("late", None), "1h": ("late", None)}


def test_record_stored_without_decided_ms_counts_its_first_stop_as_an_outcome(tmp_path, fixture):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    declared_at = clock.ms
    assert registry.declare(declared())
    registry.observe(seen(client, clock, declared_at + 10, provider_status="inactive", lifecycle="paused"))
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db, db:
        (stored,) = db.execute("SELECT outcome FROM forecast_v1").fetchone()
        older = {key: value for key, value in json.loads(stored).items() if key != "decided_ms"}
        db.execute("UPDATE forecast_v1 SET outcome=?", (json.dumps(older),))
    (row,) = registry.rows()
    assert row["decided_ms"] == row["not_open_ms"] == declared_at + 10
    clock.ms = declared_at + 20
    assert registry.declare(declared(horizon="1h"))
    registry.observe(seen(client, clock, declared_at + 20 + HOUR))
    registry.observe(seen(client, clock, declared_at + 3 * HOUR, **FINAL))
    assert scored(registry) == {"resolution": ("late", None), "1h": ("late", None)}


def test_row_without_recorded_evidence_reads_as_unproven(tmp_path, fixture):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    declared_at = clock.ms
    registry.declare(declared())
    registry.declare(declared(horizon="1h"))
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db, db:
        db.execute(
            "UPDATE forecast_v1 SET outcome=?",
            (json.dumps({"outcome": "pending", "outcome_ms": None, "target_yes": None}),),
        )
    assert {row["undecided_ms"] for row in registry.rows()} == {None}
    registry.observe(seen(client, clock, declared_at + 100, **FINAL))
    assert scored(registry) == {"resolution": ("late", None), "1h": ("late", None)}


def test_paper_ticks_record_that_the_market_was_still_open(tmp_path, fixture):
    svc, clock, client, config = fixture
    svc.command("arm", config)
    declared_at = clock.ms
    clock.ms += 1
    client.frozen = True
    assert svc.command("tick", {"run_id": "forecast", "request_id": "first"})["last_decision"]["status"] == "waiting"
    (row,) = ForecastRegistry(tmp_path).rows()
    assert row["outcome"] == "pending" and row["undecided_ms"] == declared_at + 1
    client.final = True
    clock.ms += 100
    ForecastRegistry(tmp_path, clock_ms=clock).observe(client.get_paper_market("BINARY"))
    (row,) = ForecastRegistry(tmp_path).rows()
    assert (row["outcome"], row["target_yes"]) == ("settled", "1")


def test_failed_evidence_write_leaves_the_tick_decision_unchanged(tmp_path, fixture, monkeypatch):
    svc, clock, client, config = fixture

    def busy(*args):
        raise StoreBusy("store busy")

    monkeypatch.setattr("krellbot.application.forecasts._evidence", busy)
    svc.command("arm", config)
    clock.ms += 1
    client.frozen = True
    assert svc.command("tick", {"run_id": "forecast", "request_id": "first"})["last_decision"]["status"] == "waiting"
    (row,) = ForecastRegistry(tmp_path).rows()
    assert row["outcome"] == "pending" and row["undecided_ms"] is None


def test_busy_evidence_commit_leaves_the_tick_decision_unchanged(tmp_path, fixture, monkeypatch):
    from krellbot.application import forecasts

    class CommitStaysOpen(sqlite3.Connection):
        """SQLite keeps the transaction open when COMMIT reports busy."""

        fail_next = False

        def execute(self, sql, *args):
            if sql == "COMMIT" and CommitStaysOpen.fail_next:
                CommitStaysOpen.fail_next = False
                raise sqlite3.OperationalError("database is locked")
            return super().execute(sql, *args)

    svc, clock, client, config = fixture
    svc.command("arm", config)
    clock.ms += 1
    client.frozen = True
    connect, pending = sqlite3.connect, forecasts._pending_updates

    def fail_the_evidence_commit(*args):
        CommitStaysOpen.fail_next = True
        return pending(*args)

    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: connect(*a, factory=CommitStaysOpen, **k))
    monkeypatch.setattr(forecasts, "_pending_updates", fail_the_evidence_commit)
    assert svc.command("tick", {"run_id": "forecast", "request_id": "first"})["last_decision"]["status"] == "waiting"
    monkeypatch.undo()
    (row,) = ForecastRegistry(tmp_path).rows()
    assert row["outcome"] == "pending" and row["undecided_ms"] is None


@pytest.mark.parametrize("outcome", ["[" * 100_000 + "]" * 100_000, "[]", "{"], ids=["nested", "list", "truncated"])
def test_unreadable_evidence_rows_leave_the_tick_decision_unchanged(tmp_path, fixture, outcome):
    svc, clock, client, config = fixture
    svc.command("arm", config)
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db, db:
        db.execute("UPDATE forecast_v1 SET outcome=?", (outcome,))
    clock.ms += 1
    client.frozen = True
    assert svc.command("tick", {"run_id": "forecast", "request_id": "first"})["last_decision"]["status"] == "waiting"


def test_evidence_is_never_written_inside_a_transaction_it_did_not_open(tmp_path, fixture):
    from krellbot.application.forecasts import note_market
    from krellbot.storage.database import OperationalStore

    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    registry.declare(declared())
    store = OperationalStore(tmp_path / "ops.sqlite")
    with closing(store.connect()) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE caller AS SELECT 1 AS x")
        note_market(store, seen(client, clock, clock.ms + 1), clock.ms)
        assert db.in_transaction
        db.execute("COMMIT")
        assert db.execute("SELECT x FROM caller").fetchone()[0] == 1
    (row,) = registry.rows()
    assert row["undecided_ms"] is None


def test_checking_an_open_market_through_the_api_records_undecided_evidence(tmp_path, fixture, monkeypatch):
    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    headers = session(app)
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    declared_at = clock.ms
    registry.declare(declared())
    clock.ms += 5
    monkeypatch.setattr("time.time_ns", lambda: clock.ms * 1_000_000)
    monkeypatch.setattr("krellbot.api.predictions.prediction_providers", lambda **kw: {"kalshi": client})
    raw = json.dumps({"provider": "kalshi", "market_id": "BINARY"}).encode()
    extra = [("Content-Length", str(len(raw))), ("Content-Type", "application/json")]
    assert call(app, "/api/v1/prediction-forecasts/observe", [*headers, *extra], "POST", raw)[0] == 200
    (row,) = registry.rows()
    assert row["outcome"] == "pending" and row["undecided_ms"] == declared_at + 5
