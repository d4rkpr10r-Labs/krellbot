"""Reconcile next-open research fills with actual local capture sequences."""

import json
from decimal import Decimal

import pytest

from krellbot.application.observation_store import ObservationStore
from krellbot.application.spot_capture import SpotCaptureService
from krellbot.data import spot_books
from tests.test_ns06_jobs import _bootstrap_session, _build_app
from tests.test_research_trace_fills import _get, _read_headers, _submit_entry_candle_stop_job

STAMP = 10_800_000


@pytest.fixture
def study(home, monkeypatch):
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job = _submit_entry_candle_stop_job(home, app, csrf, session)
    path = f"/api/v1/jobs/{job}/recorded-depth/{STAMP}"
    data = {"asks": [["100", "1.5", 1], ["101", "0.5", 1]], "bids": [["99", "8", 1]]}
    wire = json.dumps({"error": [], "result": {"SUIUSD": data}}).encode()
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: wire)
    sample = spot_books.observe("kraken", "SUIUSD")
    assert sample["status"] == "observed"

    def add(ts, *, gap=None, other=False):
        pair = "ETHUSD" if other else "SUIUSD"
        assert ObservationStore(home).append(
            "spot-kraken",
            pair,
            sample=dict(sample, observed_ms=ts, pair=pair) if gap is None else None,
            gap=gap,
            observed_ms=ts,
            next_due_ms=ts + 15_000,
            expires_ms=None,
            rules_digest=None,
        )

    return app, job, path, _read_headers(session), add, sample


def test_selected_research_fill_binds_archive_and_run_costs_without_using_future_depth(home, study):
    app, job, path, headers, add, sample = study
    service = SpotCaptureService(
        home, reader=lambda *_: dict(sample, observed_ms=STAMP - 500), clock_ms=lambda: STAMP - 500
    )
    service.watch("kraken", "SUIUSD", True)
    assert service.run_once({"spot-kraken": 1})["captured"] == 1
    add(STAMP, other=True)
    for i in range(70):
        add(STAMP + 1 + i * 15000)
    assert _get(app, path, headers[:1])[0] == 403
    before = app.state.krellbot.jobs.result_for(job)
    status, response_headers, report = _get(app, path, headers)
    assert status == 200 and response_headers["cache-control"] == "no-store"
    assert (report["venue"], report["pair"], report["bar_ts"]) == ("kraken", "SUIUSD", STAMP)
    assert (report["base"], report["quote"]) == ("SUI", "USD")
    assert report["sequence"] == 1 and report["age_ms"] == 500
    assert report["original"] == app.state.krellbot.jobs.fills_for(job)[str(STAMP)][0]
    assert report["other_legs"] == 1
    assert report["status"] == "partial" and Decimal(report["filled"]) == 2
    assert Decimal(report["remaining"]) == Decimal(report["original"]["qty"]) - 2
    assert report["fee_bps"] == 10 and Decimal(report["fee"]) == Decimal("0.2005")
    assert report["unused"] == "0" and report["fill_model"]["id"] == "depth_constrained"
    assert all(
        len(report[k]) == 64 for k in ("run_id", "receipt_sha256", "book_sha256", "ordered_fill_sha256", "study_sha256")
    )
    assert app.state.krellbot.jobs.result_for(job) == before
    restarted = _build_app(home)
    assert _get(restarted, path, _read_headers(_bootstrap_session(restarted)[1]))[2] == report


@pytest.mark.parametrize("reason", ["missing", "gap", "stale"])
def test_without_a_usable_past_observation_never_substitute_zero_or_later_depth(study, reason):
    app, _job, path, headers, add, _sample = study
    if reason != "missing":
        add(STAMP - 15001)
    if reason == "gap":
        add(STAMP, gap="provider_unavailable")
    add(STAMP + 1)
    status, _, report = _get(app, path, headers)
    assert status == 200 and report["status"] == "unknown" and report["reason"] == reason
    assert "filled" not in report and "fee" not in report


def test_missing_or_replaced_source_fills_are_unavailable(home, study):
    app, job, path, headers, add, _sample = study
    add(STAMP)
    assert _get(app, path, headers)[0] == 200
    side = home / "research-fills" / f"{job}.json"
    doc = json.loads(side.read_bytes())
    doc["fills"][str(STAMP)][0]["qty"] = "123"
    side.write_text(json.dumps(doc))
    assert _get(app, path, headers)[0] == 409
    assert _get(app, path + "?price=123", headers)[0] == 400


def test_exact_boundary_reports_unused_quantity_from_only_the_opposing_side(home, study):
    app, _, path, headers, _, sample = study
    sample["asks"] = [["100", "200"]]
    service = SpotCaptureService(
        home, reader=lambda *_: dict(sample, observed_ms=STAMP - 15000), clock_ms=lambda: STAMP - 15000
    )
    service.watch("kraken", "SUIUSD", True)
    service.run_once({"spot-kraken": 1})
    status, _, result = _get(app, path, headers)
    assert status == 200 and result["status"] == "filled"
    assert Decimal(result["unused"]) == 200 - Decimal(result["original"]["qty"])
    assert Decimal(result["remaining"]) == 0
