"""Imported research must be isolated even in a home with declared forecasts."""

import json

import pytest

from krellbot.application.forecasts import ForecastRegistry
from krellbot.application.historical_forecasts import historical_scores
from tests.test_forecast_registry import declared
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app


def row(**changes):
    return {
        **declared(as_of_ms=1000, expires_at_ms=1500, probability_yes="0.8"),
        "declared_ms": 1100,
        "close_ms": 2000,
        "outcome_ms": 3000,
        "result": "yes",
        "family": "election",
        "quote": {"at_ms": 900, "yes_bid": "0.49", "yes_ask": "0.51"},
        **changes,
    }


def batch(*rows):
    return {"format": "forecast-history/v1", "rows": list(rows)}


def test_scores_imports_without_a_trusted_source_or_any_ledger_write(tmp_path):
    data = batch(
        row(),
        row(provider="polymarket", market_id="231", result="no", probability_yes="0.3"),
        row(market_id="VOID", result="void"),
        row(market_id="PENDING", result="pending", outcome_ms=None),
    )
    output = historical_scores(data)
    assert output["origin"] == "unverified_history"
    assert len(output["input_sha256"]) == 64
    assert output["scores"]["paired_brier"] == "0.065"
    assert output["scores"]["midpoint_brier"] == "0.25"
    assert output["scores"]["excluded"] == 2
    assert output["scores"]["clusters"] == 1
    assert "declared model" not in json.dumps(output)
    app = _build_app(tmp_path)
    headers = session(app)
    url = "/api/v1/prediction-forecasts/history"
    registry = ForecastRegistry(tmp_path, clock_ms=lambda: 1100)
    assert registry.declare(declared(as_of_ms=1000, expires_at_ms=1500))
    before = registry.rows()

    def post(h, payload):
        raw = json.dumps(payload).encode()
        return call(
            app, url, [*h, ("Content-Length", str(len(raw))), ("Content-Type", "application/json")], "POST", raw
        )

    assert post(headers[:-1], data)[0] == 403
    assert post(headers, data)[2] == output
    assert post(headers, batch(row(code="raise Exception()")))[0] == 400
    assert registry.rows() == before
    assert call(app, "/api/v1/prediction-forecasts/scores", headers)[2] == {"state": "unlocked"}


@pytest.mark.parametrize(
    "data",
    [
        batch(),
        batch(row(), row()),
        batch(row(declared_ms=2000)),
        batch(row(outcome_ms=1999)),
        batch(row(horizon="1h")),
        batch(row(result="yes", outcome_ms=None)),
        batch(row(declared_ms=False)),
        batch(row(source=None)),
        batch(row(result=[])),
        batch(row(quote={"path": "/tmp/foo"})),
        batch(row(code="run")),
        batch(row(quote={"at_ms": 900, "yes_bid": "NaN", "yes_ask": "0.5"})),
        batch(row(probability_yes="1e99")),
        batch(row(), row(horizon="1h", close_ms=4000000, outcome_ms=5000000, result="no")),
        batch(*([row()] * 2001)),
        {"format": "v2", "rows": [row()]},
    ],
)
def test_inconsistent_or_unbounded_data_never_scores(data):
    with pytest.raises(ValueError):
        historical_scores(data)


def test_late_or_crossed_quote_cannot_supply_a_midpoint():
    result = historical_scores(
        batch(
            row(quote={**row()["quote"], "at_ms": 1001}),
            row(market_id="EMPTY", quote=None),
            row(market_id="CROSSED", quote={**row()["quote"], "yes_bid": "0.6"}),
        )
    )
    assert result["scores"]["unmatched"] == result["scores"]["n"] == 3
    assert result["scores"]["midpoint_brier"] is None


def test_digest_and_imported_errors_ignore_the_callers_decimal_context():
    from decimal import localcontext

    data = batch(row(quote={"at_ms": 900, "yes_bid": "0.4236", "yes_ask": "0.5299"}))
    expected = historical_scores(data)
    with localcontext() as ctx:
        ctx.prec = 3
        assert historical_scores(data) == expected
