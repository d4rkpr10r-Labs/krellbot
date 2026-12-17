"""Preview the actual grouped sample without freezing it or leaking any outcomes."""

import json
from dataclasses import replace

from krellbot.application.forecast_split import FrozenSplit
from krellbot.application.forecasts import ForecastRegistry
from tests import test_prediction_run_recovery as recovery
from tests.test_forecast_registry import declared
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app
from tests.test_paper_vs_replay_attribution import _tree

fixture = recovery.fixture
URL = "/api/v1/prediction-forecasts/split"


def _sample(tmp_path, fixture):
    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    auth = session(app)
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    plan = {"cutoff_ms": clock.ms + 150, "embargo_ms": 0}
    client.final = True
    for key in ("EARLY", "LATE"):
        registry.declare(declared(market_id=key, as_of_ms=clock.ms))
        clock.ms += 100
        registry.observe(replace(client.get_paper_market(key), event_ticker=key, close_ts_ms=clock.ms))
        clock.ms += 100

    def post(body, action="preview", headers=auth):
        raw = json.dumps(body).encode()
        return call(
            app,
            URL,
            [*headers, ("Content-Type", "application/json"), ("X-Krellbot-Split-Action", action)],
            "POST",
            raw,
        )

    return post, plan, registry, auth, clock


def test_preview_is_read_only_counts_only_and_requires_sparse_acknowledgment(tmp_path, fixture):
    post, plan, registry, auth, _ = _sample(tmp_path, fixture)
    before = _tree(tmp_path)
    assert post(plan, headers=auth[:-1])[0] == 403
    status, headers, body = post(plan)
    assert status == 200 and headers["cache-control"] == "no-store"
    assert set(body) == {"train", "test", "purged", "cutoff_ms", "embargo_ms", "preview_token"}
    assert len(body["preview_token"]) == 64
    assert body["train"] == body["test"] == {"n": 1, "paired": 0, "clusters": 0, "unmatched": 1, "sparse": True}
    assert body["purged"] == 0 and body["cutoff_ms"] == plan["cutoff_ms"] and body["embargo_ms"] == 0
    assert post(plan, "unsupported")[0] == 400
    assert post({**plan, "reveal": "x"})[0] == 400
    assert post(plan, "confirm")[0] == 400
    assert _tree(tmp_path) == before
    assert registry.rows()[1]["outcome"] == "settled"
    confirm = {**plan, "preview_token": body["preview_token"], "acknowledge_sparse": False}
    assert post(confirm, "confirm")[0] == 409
    assert post({**confirm, "acknowledge_sparse": 1}, "confirm")[0] == 409
    assert post({**confirm, "preview_token": None, "acknowledge_sparse": True}, "confirm")[0] == 409
    assert registry.rows()[1]["outcome"] == "settled"
    accepted = {**confirm, "acknowledge_sparse": True}
    assert post(accepted, "confirm", headers=auth[:-1])[0] == 403
    status, _, result = post(accepted, "confirm")
    assert status == 200 and set(result) == {"state", "sha256"} and result["state"] == "locked"
    assert result["sha256"] != body["preview_token"]
    assert registry.rows()[1]["outcome"] == "withheld"
    assert post(plan)[0] == post(accepted, "confirm")[0] == 409


def test_changed_registry_or_boundary_requires_new_review(tmp_path, fixture):
    post, plan, registry, _, clock = _sample(tmp_path, fixture)
    preview = post(plan)[2]
    confirm = {**plan, "preview_token": preview["preview_token"], "acknowledge_sparse": True}
    assert post({**confirm, "embargo_ms": 1}, "confirm")[0] == 409
    assert registry.declare(declared(market_id="PENDING", as_of_ms=clock.ms))
    assert post(confirm, "confirm")[0] == 409
    assert post(plan)[2]["purged"] == 1
    assert registry.rows()[1]["outcome"] == "settled"


def test_no_eligible_split_reports_zero_and_cannot_be_locked(tmp_path, fixture):
    post, plan, *_ = _sample(tmp_path, fixture)
    plan["cutoff_ms"] += 1000
    preview = post(plan)[2]
    assert preview["train"]["n"] == 2 and preview["test"]["n"] == 0
    confirm = {**plan, "preview_token": preview["preview_token"], "acknowledge_sparse": True}
    assert post(confirm, "confirm")[0] == 409


def test_coverage_counts_are_unrounded_and_never_score_either_sample(tmp_path, monkeypatch):
    from krellbot.application import forecast_scores, forecast_split
    from tests.test_forecast_split import event

    registry = ForecastRegistry(tmp_path, clock_ms=lambda: 100)
    registry.declare(declared(market_id="placeholder", as_of_ms=100, expires_at_ms=150))
    rows = []
    for offset, groups, pairs in ((0, 30, 80), (1000, 29, 79)):
        for i in range(100):
            row = event(str(i + offset), 10 + offset, 20 + offset, f"group-{offset}-{i % groups}")
            row["baseline"] = {"midpoint": "0.6"} if i < pairs else None
            rows.append(row)
    monkeypatch.setattr(forecast_split, "_snapshot", lambda db: rows)
    monkeypatch.setattr(forecast_scores, "bind_benchmarks", lambda *_: None)
    monkeypatch.setattr(forecast_scores, "score", lambda *_: 1 / 0)
    data = FrozenSplit(tmp_path).preview(1000, embargo_ms=0)
    assert data["train"] == {"n": 100, "paired": 80, "unmatched": 20, "clusters": 30, "sparse": False}
    assert data["test"] == {"n": 100, "paired": 79, "unmatched": 21, "clusters": 29, "sparse": True}


def test_browser_cannot_drop_the_action_header_and_fall_back_to_a_direct_lock(tmp_path, fixture):
    _, plan, registry, _, _ = _sample(tmp_path, fixture)
    app = _build_app(tmp_path)
    headers = session(app) + [("Content-Type", "application/json"), ("Sec-Fetch-Site", "same-origin")]
    assert call(app, URL, headers, "POST", json.dumps(plan).encode())[0] == 400
    assert registry.rows()[1]["outcome"] == "settled"


def test_another_session_cannot_confirm_a_review(tmp_path, fixture):
    post, plan, registry, _, _ = _sample(tmp_path, fixture)
    token = post(plan)[2]["preview_token"]
    confirm = {**plan, "preview_token": token, "acknowledge_sparse": True}
    app = _build_app(tmp_path)
    headers = session(app) + [("Content-Type", "application/json"), ("X-Krellbot-Split-Action", "confirm")]
    assert call(app, URL, headers, "POST", json.dumps(confirm).encode())[0] == 409
    assert registry.rows()[1]["outcome"] == "settled"
