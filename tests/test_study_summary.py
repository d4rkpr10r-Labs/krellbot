"""The workstation exposes comparable cases, aggregate uncertainty and skips separately."""

from copy import deepcopy

import pytest

from krellbot.application.cross_market_study import study
from krellbot.research.experiment_manifest import canonical
from tests.test_study_transfer import inputs
from tests.test_study_workstation import workstation


def test_compare_local_cases_never_returns_private_data_or_mixes_unmatched_scores(tmp_path):
    action = workstation(tmp_path)
    cases = canonical(inputs())
    assert action("compare", cases=cases, csrf=False)[0] == 403
    status, _, summary = action("compare", cases=cases)
    assert status == 200 and summary["status"] == "compared"
    assert summary["study_sha256"] == action("export", cases=cases)[2]["study_sha256"]
    assert "secret_token" not in str(summary) and "/home/" not in str(summary)
    assert "recording" not in str(summary) and "pack" not in str(summary)
    assert summary["common"] == 1 and summary["clusters"] == 1
    report = study(tmp_path, inputs())
    assert report["common_scores"]["spot"]["brier"] == "0.2025"
    assert report["common_scores"]["spot"]["difference"] == "0.1"
    assert report["common_scores"]["removed"]["brier"] == "0.25"
    assert summary["coverage_only"] is True
    assert summary["scores"] == {"spot": {"available": 1}, "market": {"available": 2}, "removed": {"available": 2}}
    first, second = summary["decisions"]
    assert first["cutoff_ms"] == inputs()[0]["mapping"]["cutoff_ms"]
    assert first["effect"] == "helped" and second["effect"] == "unavailable"
    assert first["probabilities"] == {"market": "0.45", "spot": "0.55", "removed": "0.50"}
    assert first["target_yes"] == "1" and second["target_yes"] == "0"
    assert second["skips"]["spot"] == "no_available_close"
    assert second["probabilities"]["spot"] is None
    assert not (tmp_path / "ops.sqlite").exists()


def test_compare_unknown_outcome_and_no_depth_do_not_become_zero_scores(tmp_path):
    item = inputs()[0]
    item["recording"]["observations"].pop()
    item["recording"]["observations"][1]["book"] = None
    status, _, summary = workstation(tmp_path)("compare", cases=canonical([item]))
    assert status == 200 and summary["common"] == 0
    row = summary["decisions"][0]
    assert row["target_yes"] is None and row["effect"] == "unknown"
    for mode in ("market", "spot", "removed"):
        assert row["skips"][mode] == "missing_later_depth"
        assert summary["scores"][mode] == {"available": 0}
    assert summary["coverage_only"] is True


def test_intervals_resample_distinct_btc_cutoffs_only(tmp_path):
    request = workstation(tmp_path)
    cases = inputs()
    cases[1]["spot"] = cases[0]["spot"]
    assert request("compare", draft=b"{}", cases=canonical(cases))[0] == 400
    same = request("compare", cases=canonical(cases))[2]
    assert same["common"] == 2 and same["clusters"] == 1
    assert study(tmp_path, cases)["common_scores"]["spot"]["interval"] is None
    assert same["scores"]["spot"] == {"available": 2}
    cases[1]["mapping"]["cutoff_ms"] -= 1
    separate = request("compare", cases=canonical(cases))[2]
    assert separate["common"] == 2 and separate["clusters"] == 2
    values = study(tmp_path, cases)["common_scores"]["spot"]
    assert values["brier"] == "0.2525" and values["difference"] == "0" and values["interval"] == ["-0.1", "0.1"]
    assert separate["scores"]["spot"] == {"available": 2}


def test_local_comparison_cannot_unmask_withheld_outcome(tmp_path, monkeypatch):
    from krellbot.application.forecasts import ForecastRegistry

    item = inputs()[0]
    monkeypatch.setattr(ForecastRegistry, "rows", lambda _: [{**item["pack"]["market"], "outcome": "withheld"}])
    status, _, reply = workstation(tmp_path)("compare", cases=canonical([item]))
    assert status == 400 and reply == {"status": "unverifiable"}


@pytest.mark.parametrize(
    ("common", "total", "groups", "blocked"),
    [(99, 99, 30, True), (100, 100, 29, True), (100, 126, 30, True), (100, 125, 30, False)],
)
def test_comparison_floor_before_rounding(tmp_path, common, total, groups, blocked):
    item = inputs()[0]
    item["recording"]["observations"][1]["book"] = None
    cases = []
    for index in range(total):
        row = deepcopy(item)
        ticker = f"KXBTC-{index}"
        row["pack"]["market"]["market_id"] = row["recording"]["market_id"] = ticker
        for frame in row["recording"]["observations"]:
            frame["market"]["id"]["market_ticker"] = ticker
        row["mapping"]["cutoff_ms"] -= index % groups
        if index >= common:
            row["spot"]["candles"] = []
        cases.append(row)
    status, _, result = workstation(tmp_path)("compare", cases=canonical(cases))
    assert status == 200 and result["common"] == common and result["clusters"] == groups
    assert result["coverage_only"] is blocked
    assert result["scores"]["removed"]["available"] == total
    if blocked:
        assert all(set(row) == {"available"} for row in result["scores"].values())
    else:
        assert result["scores"]["spot"] == {
            "available": 100,
            "brier": "0.2025",
            "difference": "0.1",
            "interval": ["0.1", "0.1"],
        }
        assert result["scores"]["market"]["difference"] == "0"
        assert result["scores"]["removed"]["brier"] == "0.25"
