"""Both the historical rotation and the separate-depth workload must preserve actual evidence."""

import json
from copy import deepcopy

import pytest

from bench import prediction
from krellbot.application.prediction_runs import _book


def test_combined_depth_never_replaces_fresh_entry_books_or_accepts_unknown_times(tmp_path):
    feed = prediction.CombinedFeed()
    prediction.FixtureLoop(tmp_path, feed, combined=True)
    market = "KXTEST-26DEC-T5"
    run = {"provider": "kalshi", "market_id": market}
    stamp = feed.get_paper_market(market).observed_at_ms
    trace = {"provider": "kalshi", "books": []}
    assert _book(feed, run, lambda: feed.now, trace, holding_at=stamp)[1] == stamp
    assert feed.reads == 1
    assert _book(feed, run, lambda: feed.now)[1] > stamp
    assert feed.reads == 2
    with pytest.raises(ValueError):
        _book(feed, run, lambda: feed.now, holding_at=stamp + 1)
    with pytest.raises(ValueError):
        _book(feed, run, lambda: stamp + 60001, holding_at=stamp)
    with pytest.raises(ValueError):
        _book(feed, dict(run, market_id="UNKNOWN"), lambda: feed.now, holding_at=stamp)


def test_both_rotation_representations_retain_decisions_and_marks(monkeypatch):
    from bench import prediction_marks

    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    monkeypatch.setattr("urllib.request.build_opener", lambda *a, **kw: pytest.fail("unexpected network"))
    report = prediction_marks.document("fixture", clock=iter(range(4)).__next__)
    prediction_marks.validate(report)
    bundled, separate = report["runs"]
    original = json.loads((prediction.FIXTURES / "reference.json").read_bytes())["rotation"]
    assert all(bundled[k] == v for k, v in original.items())
    assert bundled["request_count"] == 110 and separate["request_count"] == 120
    assert bundled["workload_sha256"] != separate["workload_sha256"]
    for row in report["runs"]:
        assert row["marks"] == 10 and row["comparisons"] == 20
        assert row["age_count"] == 810 and row["gaps"] == 0 and row["order_count"] == 10
    for field in (
        "comparison_sha256",
        "marks_sha256",
        "ordered_event_sha256",
        "workload_sha256",
        "final_ledger_sha256",
        "elapsed_ns",
    ):
        for index in (0, 1):
            bad = deepcopy(report)
            bad["runs"][index][field] = "0" * 64 if field != "elapsed_ns" else True
            with pytest.raises(ValueError):
                prediction_marks.validate(bad)


def test_published_mark_evidence_contains_both_complete_modes():
    from bench.prediction_marks import validate

    report = json.loads((prediction.FIXTURES / "marks-report.json").read_bytes())
    validate(report)
    assert report["revision"] == "c6b0491d79dea790152eeba428d991ef17bd4eeb"
    assert all(row["elapsed_ns"] > 0 for row in report["runs"])
