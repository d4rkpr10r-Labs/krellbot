"""Counterbalancing and scoring contracts exercised with synthetic data only."""

from collections import Counter

import pytest

from scripts import competitive_trial as trial
from scripts.comprehension import CODES


def cohort():
    return [
        {
            "protocol": trial.VERSION,
            "code": code,
            "consented": True,
            "attempts": [
                {"path": path, "elapsed_ms": 750 if "krellbot" in path else 1000, "unaided": True, "parts": [True] * 3}
                for path in trial.order(code)
            ],
        }
        for code in CODES
    ]


def test_balanced_order_and_parallel_forms_for_every_competitor():
    starts = Counter()
    blocks = set()
    for code in CODES:
        rows = trial.order(code)
        assert len(rows) == 6
        blocks.add(tuple(rows[i].split("/")[0] for i in (0, 2, 4)))
        for i in (0, 2, 4):
            peer, who, form = rows[i].split("/")
            assert peer in ("freqtrade", "homerun", "bot-for-kalshi")
            other, second, scenario = rows[i + 1].split("/")
            assert peer == other and {who, second} == {"krellbot", peer}
            assert {form, scenario} == {"A", "B"}
            starts[(peer, who)] += 1
            starts[(peer, "K" + (form if who == "krellbot" else scenario))] += 1
    assert len(blocks) == 6 and len(starts) == 12 and set(starts.values()) == {5}


def target(sessions, peer="homerun", product="krellbot"):
    return [a for s in sessions for a in s["attempts"] if a["path"].startswith(f"{peer}/{product}/")]


def test_at_least_25_percent_by_median_against_each_tool_with_no_accuracy_loss():
    sessions = cohort()
    target(sessions)[0]["elapsed_ms"] = 9_000
    report = trial.score(sessions)
    assert report["passed"] and set(report["comparisons"]) == {"freqtrade", "homerun", "bot-for-kalshi"}
    for a in target(sessions)[:5]:
        a["elapsed_ms"] = 751
    assert not trial.score(sessions)["passed"]
    assert trial.score(sessions)["comparisons"]["homerun"]["krellbot"]["median_ms"] == 750.5


def test_assistance_or_one_incorrect_part_reduces_accuracy_even_if_very_fast():
    sessions = cohort()
    a = target(sessions)[0]
    a["elapsed_ms"] = 1
    a["unaided"] = False
    assert not trial.score(sessions)["passed"]
    a["unaided"] = True
    a["parts"][1] = False
    assert not trial.score(sessions)["passed"]
    b = target(sessions, product="homerun")[1]
    b["parts"][0] = False
    assert not trial.score(sessions)["passed"]
    b["parts"] = a["parts"].copy()
    assert trial.score(sessions)["passed"]


def test_all_failed_or_incomplete_or_reordered_cannot_win_on_speed():
    sessions = cohort()
    for row in sessions:
        for a in row["attempts"]:
            a["unaided"] = False
    assert not trial.score(sessions)["passed"]
    with pytest.raises(ValueError):
        trial.score(sessions[:-1])
    sessions[1]["attempts"].reverse()
    with pytest.raises(ValueError):
        trial.score(sessions)


def test_declining_does_not_begin_a_trial(monkeypatch, tmp_path):
    monkeypatch.setattr("builtins.input", lambda _: "no")
    monkeypatch.setattr(trial, "attempt", lambda *_: pytest.fail("started task"))
    trial.collect("P02", tmp_path / "paper.json")
    assert not list(tmp_path.iterdir())
