"""The reporting boundary cannot imply an advantage from inadequate held-out coverage."""

import pytest

from krellbot.application.forecast_assessment import assess
from krellbot.application.forecast_scores import score
from tests.test_forecast_scores import prediction
from tests.test_markets_read_api import HOST, call, session
from tests.test_ns06_api import _build_app


def cohort(n=100, pairs=80, groups=30):
    return score(
        [prediction(str(i), "0.9", "1", "0.5" if i < pairs else None, "0.02", str(i % groups)) for i in range(n)]
    )


def split(train, test):
    return {
        "state": "revealed",
        "train": train,
        "test": test,
        "purged": 9,
        "test_count": test["n"],
        "sha256": "e" * 64,
        "cutoff_ms": 9000,
        "embargo_ms": 500,
    }


@pytest.mark.parametrize("n,pairs,groups", [(0, 0, 1), (3, 2, 2), (100, 80, 29), (100, 79, 35), (99, 80, 35)])
def test_below_any_gate_has_counts_only(n, pairs, groups):
    s = cohort(n, pairs, groups)
    report = assess(split(s, s))
    for key in ("train", "test"):
        assert report[key] == {
            "coverage_only": True,
            "n": n,
            "paired": pairs,
            "unmatched": n - pairs,
            "clusters": min(pairs, groups),
        }


def test_direction_requires_reveal_and_a_group_interval_strictly_above_zero():
    s = cohort()
    report = assess(split(s, s))
    assert report["test"]["comparison"] == "lower_error"
    assert "comparison" not in report["train"]
    for interval in (None, ["0", "0.5"], ["-0.1", "0.5"]):
        assert assess(split(s, {**s, "interval": interval}))["test"]["comparison"] == "inconclusive"
    assert "test" not in assess({**split(s, s), "state": "locked"})
    assert assess({"state": "unlocked"}) == {"state": "unlocked"}


def test_panel_api_keeps_an_unverified_or_sparse_sample_out_of_the_report(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    url = "/api/v1/prediction-forecasts/assessment/scores"
    s = cohort(5, 5, 2)
    snapshot = split(s, s)
    monkeypatch.setattr("krellbot.application.forecast_scores.frozen_scores", lambda home: snapshot)
    assert call(app, url, [HOST])[0] == 403
    h = session(app)
    data = call(app, url, h)[2]
    assert data["test"]["coverage_only"] is True
    assert "brier" not in str(data)
    snapshot["state"] = "locked"
    assert "test" not in call(app, url, h)[2]
