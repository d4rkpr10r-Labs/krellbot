"""A reviewed local model declaration must take the ordinary registry and score path."""

import json
from decimal import Context, localcontext

import pytest

from krellbot.application.forecast_scores import score
from krellbot.application.forecasts import ForecastRegistry
from tests import test_prediction_run_recovery as recovery
from tests.test_event_paper_ledger import NOW
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app

fixture = recovery.fixture
PATH = "/api/v1/prediction-forecasts/local-model"


def counts(**changes):
    return {
        "provider": "kalshi",
        "market_id": "BINARY",
        "as_of_ms": NOW,
        "expires_at_ms": NOW + 60_000,
        "yes": 8,
        "total": 10,
        **changes,
    }


def post(app, headers, **body):
    return call(app, PATH, headers, "POST", json.dumps(body).encode())


def test_review_and_score_independent_forecast_after_expiry(tmp_path, monkeypatch, fixture):
    svc, clock, client, _ = fixture
    app = _build_app(tmp_path)
    headers = session(app)
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    monkeypatch.setattr("time.time_ns", lambda: clock.ms * 1_000_000)
    assert post(app, headers[:-1], inputs=counts())[0] == 403
    status, _, preview = post(app, headers, inputs=counts())
    assert status == 200
    assert preview["forecast"]["probability_yes"] == "0.750000000000"
    assert not registry.rows()
    confirm = preview["sha256"]
    assert post(app, headers, inputs=counts(yes=7), confirm=confirm)[0] == 400
    assert not registry.rows()
    for expected in (True, False):
        assert post(app, headers, inputs=counts(), confirm=confirm)[2] == {"registered": expected}
    (row,) = registry.rows()
    assert row["source"] == "Local Beta-Bernoulli v1"
    assert row["input_version"] == "operator-counts-v1/8/10"
    assert row["expires_at_ms"] == NOW + 60_000 and row["run_id"] is None
    assert score([row])["n"] == 0
    clock.ms += 60_000
    assert post(app, headers, inputs=counts(), confirm=confirm)[0] == 400
    client.final = True
    registry.observe(client.get_paper_market("BINARY"))
    assert score(registry.rows())["brier"] == "0.0625"
    assert svc.status()["runs"] == []


@pytest.mark.parametrize(
    "changes",
    [
        {"total": 0},
        {"total": 1_000_001},
        {"yes": True},
        {"yes": -1},
        {"yes": 11},
        {"yes": "2"},
        {"as_of_ms": NOW + 1},
        {"expires_at_ms": NOW},
        {"expires_at_ms": NOW + 31 * 86_400_000},
        {"provider": "other"},
        {"target_yes": 1},
        {"source": "override"},
        {"run_id": "a"},
        {"probability_yes": "0.99"},
    ],
)
def test_reject_invalid_evidence_without_declaring(tmp_path, changes):
    from krellbot.application.local_model import evaluate

    registry = ForecastRegistry(tmp_path, clock_ms=lambda: NOW)
    with pytest.raises(ValueError):
        evaluate(registry, {"inputs": counts(**changes)})
    assert registry.rows() == []


def test_polymarket_probability_independent_of_callers_context(tmp_path):
    from krellbot.application.local_model import evaluate

    registry = ForecastRegistry(tmp_path, clock_ms=lambda: NOW)
    body = {"inputs": counts(provider="polymarket", market_id="123", yes=1, total=1)}
    with localcontext(Context(prec=3)):
        review = evaluate(registry, body)
    assert review["forecast"]["probability_yes"] == "0.666666666667"
    assert evaluate(registry, {**body, "confirm": review["sha256"]})["registered"]
    assert registry.rows()[0]["provider"] == "polymarket"


def test_confirmation_after_split_freeze_cannot_add_a_new_forecast(tmp_path, fixture):
    from dataclasses import replace

    from krellbot.application.forecast_split import FrozenSplit
    from krellbot.application.local_model import evaluate

    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    client.final = True
    first = clock.ms
    for market in ("A", "B"):
        body = {"inputs": counts(market_id=market, as_of_ms=clock.ms)}
        review = evaluate(registry, body)
        assert evaluate(registry, {**body, "confirm": review["sha256"]})["registered"]
        clock.ms += 100
        registry.observe(replace(client.get_paper_market(market), event_ticker=market, close_ts_ms=clock.ms))
        clock.ms += 100
    body = {"inputs": counts()}
    review = evaluate(registry, body)
    split = FrozenSplit(tmp_path).lock(first + 150, embargo_ms=0)
    assert split["counts"] == {"train": 1, "test": 1, "purged": 0}
    with pytest.raises(ValueError, match="frozen"):
        evaluate(registry, {**body, "confirm": review["sha256"]})
    assert len(registry.rows()) == 2
    assert registry.rows()[1]["outcome"] == "withheld"


def test_review_digest_survives_changed_decimal_defaults(tmp_path, monkeypatch):
    from decimal import ROUND_DOWN, DefaultContext, Inexact

    from krellbot.application.local_model import evaluate

    registry = ForecastRegistry(tmp_path, clock_ms=lambda: NOW)
    body = {"inputs": counts(yes=1, total=1)}
    review = evaluate(registry, body)
    assert review["forecast"]["probability_yes"] == "0.666666666667"
    monkeypatch.setattr(DefaultContext, "rounding", ROUND_DOWN)
    assert evaluate(registry, body) == review
    monkeypatch.setitem(DefaultContext.traps, Inexact, True)
    assert evaluate(registry, body) == review
    assert evaluate(registry, {**body, "confirm": review["sha256"]})["registered"]
