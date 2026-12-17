"""Only timely provider evidence can turn a reviewed forecast into a paired score."""

import json
from dataclasses import replace

import pytest

from krellbot.application.forecasts import ForecastRegistry
from krellbot.application.local_model import evaluate
from krellbot.application.observation_store import ObservationStore
from krellbot.domain.event_contract import EventContractMarket
from tests import test_prediction_run_recovery as recovery
from tests.test_event_paper_ledger import NOW
from tests.test_forecast_registry import declared
from tests.test_local_model import counts
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app
from tests.test_observation_capture import NOW as SAMPLE_TIME
from tests.test_observation_capture import sample

fixture = recovery.fixture


def test_expiry_during_writer_wait_prevents_registration(tmp_path):
    times = iter([NOW, NOW + 60_000])
    registry = ForecastRegistry(tmp_path, clock_ms=lambda: next(times))
    with pytest.raises(ValueError):
        registry.declare(declared(expires_at_ms=NOW + 60_000))
    assert registry.rows() == []


def test_only_confirmed_model_route_records_the_review_digest(tmp_path):
    registry = ForecastRegistry(tmp_path, clock_ms=lambda: NOW)
    body = {"inputs": counts()}
    review = evaluate(registry, body)
    assert registry.declare({**review["forecast"], "market_id": "CLAIM"})
    with pytest.raises(ValueError):
        registry.declare({**review["forecast"], "model_review_sha256": review["sha256"]})
    assert evaluate(registry, {**body, "confirm": review["sha256"]})["registered"]
    verified, manual = registry.rows()
    assert verified.get("model_review_sha256") == review["sha256"]
    assert "model_review_sha256" not in manual


def test_stale_and_future_finalizations_cannot_label_a_forecast(tmp_path, fixture, monkeypatch):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    registry.declare(declared())
    client.final = True
    clock.ms += 10
    final = client.get_paper_market("BINARY")
    with pytest.raises(ValueError):
        registry.observe(replace(final, settled_ts_ms=clock.ms + 1))
    clock.ms += 60_001
    monkeypatch.setattr(client, "get_paper_market", lambda name: final)
    with pytest.raises(ValueError):
        registry.refresh({"kalshi": client}, {"provider": "kalshi", "market_id": "BINARY"})
    assert registry.rows()[0]["outcome"] == "pending"


@pytest.mark.parametrize("change", [{"event_ticker": "REVISED"}, {"close_ts_ms": NOW + 500}])
def test_out_of_order_labels_are_refused_and_identity_revisions_disputed(tmp_path, fixture, change):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    registry.declare(declared())
    client.final = True
    clock.ms += 50
    final = client.get_paper_market("BINARY")
    registry.observe(final)
    with pytest.raises(ValueError):
        registry.observe(replace(final, observed_at_ms=clock.ms - 1, result="no", settlement_value=None))
    assert registry.rows()[0]["outcome"] == "settled"
    clock.ms += 20
    registry.observe(replace(final, observed_at_ms=clock.ms, **change))
    (disputed,) = registry.rows()
    assert disputed["outcome"] == "disputed" and disputed["target_yes"] is None


def test_model_registration_public_observation_and_paired_assessment(tmp_path, monkeypatch, fixture):
    svc, clock, client, _ = fixture
    app = _build_app(tmp_path)
    auth = session(app)
    store = ObservationStore(tmp_path)
    url = "/api/v1/prediction-forecasts"
    monkeypatch.setattr("time.time_ns", lambda: clock.ms * 1_000_000)
    monkeypatch.setattr("krellbot.api.predictions.prediction_providers", lambda **kw: {"kalshi": client})

    def request(path, body=None, action=None):
        headers = auth + ([("X-Krellbot-Split-Action", action)] if action else [])
        args = ("POST", json.dumps(body).encode()) if body else ()
        status, _, result = call(app, url + path, headers, *args)
        assert status == 200, result
        return result

    for n, key in enumerate(("KX-0", "KX-1")):
        at = SAMPLE_TIME + n * 500
        data = sample(key, at)
        raw = data["observations"][0]["market"]
        raw["event_ticker"] = key
        market = EventContractMarket.from_dict(raw)
        store.append(
            "kalshi", key, sample=data, observed_ms=at, next_due_ms=at + 100, expires_ms=None, rules_digest=None
        )
        clock.ms = at + 10
        body = {"inputs": counts(market_id=key, as_of_ms=at, expires_at_ms=at + 50)}
        review = request("/local-model", body)
        assert request("/local-model", {**body, "confirm": review["sha256"]}) == {"registered": True}
        clock.ms = at + 80
        final = replace(
            market,
            provider_status="finalized",
            lifecycle="finalized",
            result="yes",
            observed_at_ms=clock.ms,
            close_ts_ms=at + 70,
        )
        monkeypatch.setattr(client, "get_paper_market", lambda name, row=final: row)
        assert request("/observe", {"provider": "kalshi", "market_id": key}) == {"checked": True}

    plan = {"cutoff_ms": SAMPLE_TIME + 250, "embargo_ms": 0}
    preview = request("/split", plan, "preview")
    assert preview["train"]["paired"] == preview["test"]["paired"] == 1
    request("/split", {**plan, "preview_token": preview["preview_token"], "acknowledge_sparse": True}, "confirm")
    locked = request("/assessment/scores")
    assert "test" not in locked and locked["train"]["coverage_only"]
    assert request("")["forecasts"][1]["outcome"] == "withheld"
    request("/split", {"reveal": locked["sha256"]})
    report = request("/assessment/scores")
    assert (
        report["test"] == report["train"] == {"coverage_only": True, "n": 1, "paired": 1, "unmatched": 0, "clusters": 1}
    )
    audit = request("/scores")["test"]
    assert audit["paired_brier"] == "0.0625" and audit["midpoint_brier"] == "0.3025"
    assert not svc.status()["runs"]


def test_provider_reopens_a_previously_final_contract(tmp_path, fixture):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    registry.declare(declared())
    client.final = True
    clock.ms += 50
    registry.observe(client.get_paper_market("BINARY"))
    client.final = False
    clock.ms += 1
    registry.observe(client.get_paper_market("BINARY"))
    (row,) = registry.rows()
    assert row["outcome"] == "disputed" and row["target_yes"] is None
