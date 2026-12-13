"""The denominator includes forecasts without trading decisions, pending events and explicit skips."""

import json
from dataclasses import replace

import pytest

from krellbot.application.forecasts import ForecastRegistry
from tests import test_prediction_run_recovery as recovery
from tests.test_event_paper_ledger import NOW
from tests.test_markets_read_api import HOST, call, session
from tests.test_ns06_api import _build_app

fixture = recovery.fixture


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
    client.final = True
    clock.ms -= 1
    with pytest.raises(ValueError):
        registry.observe(client.get_paper_market("BINARY"))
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
