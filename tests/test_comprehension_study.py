"""Synthetic scoring and consent tests only. No real user timings."""

import json

import pytest

from scripts import comprehension as study


def cohort():
    return [
        {
            "protocol": study.VERSION,
            "code": code,
            "consented": True,
            "attempts": [
                {"path": path, "elapsed_ms": 299_999, "unaided": True, "parts": [True] * 3}
                for path in study.order(code)
            ],
        }
        for code in study.CODES
    ]


def test_one_full_score_requires_all_three_parts_unaided_under_five_minutes_per_path():
    sessions = cohort()
    for path in study.PATHS:
        trials = [a for session in sessions for a in session["attempts"] if a["path"] == path]
        trials[0]["elapsed_ms"] = 300_000
        trials[1]["unaided"] = False
    assert study.score(sessions) == {"passed": True, "counts": dict.fromkeys(study.PATHS, 8)}
    for part in range(3):
        attempt = sessions[2]["attempts"][part]
        attempt["parts"][part] = False
        assert study.score(sessions)["counts"][attempt["path"]] == 7
        assert not study.score(sessions)["passed"]


def test_incomplete_or_duplicate_sessions_cannot_hide_a_failed_path():
    sessions = cohort()
    assert {a["path"] for a in sessions[0]["attempts"]} == {"spot", "kalshi", "polymarket"}
    assert len({session["attempts"][0]["path"] for session in sessions}) == 3
    for bad in [sessions[:-1], sessions + sessions[:1], sessions[1:] + sessions[1:2]]:
        with pytest.raises(ValueError):
            study.score(bad)


@pytest.mark.parametrize(
    "bad",
    [
        {"protocol": "changed"},
        {"code": "real name"},
        {"consented": False},
        {"consented": 1},
        {"notes": ""},
        {"attempts": []},
        {"attempts": {}},
    ],
)
def test_only_valid_consented_sessions_are_scored(bad):
    sessions = cohort()
    sessions[0].update(bad)
    with pytest.raises(ValueError):
        study.score(sessions)


@pytest.mark.parametrize(
    "bad",
    [
        {"elapsed_ms": 0},
        {"elapsed_ms": True},
        {"elapsed_ms": float("nan")},
        {"unaided": 1},
        {"parts": [1, 1, 1]},
        {"parts": [True]},
        {"path": "kalshi"},
        {"note": "test"},
    ],
)
def test_wrong_path_malformed_or_extra_fields_are_rejected(bad):
    sessions = cohort()
    sessions[0]["attempts"][0].update(bad)
    with pytest.raises(ValueError):
        study.score(sessions)


def test_no_clock_or_persistence_on_decline(monkeypatch, tmp_path):
    monkeypatch.setattr(study, "clock", lambda: pytest.fail("started timing"))
    monkeypatch.setattr("builtins.input", lambda _: "no")
    study.collect("P01", tmp_path / "session.json")
    assert not list(tmp_path.iterdir())


def test_times_task_only_then_waits_for_explicit_save(monkeypatch, tmp_path):
    dest = tmp_path / "session.json"
    for choice in ("withdraw", "save"):
        ticks = iter([1_000_000, 1_000_001] * 3)
        monkeypatch.setattr(study, "clock", lambda ticks=ticks: next(ticks))
        responses = iter(["consent"] + ["", "", "yes", "yes", "no", "yes"] * 3 + [choice])
        monkeypatch.setattr("builtins.input", lambda _, responses=responses: next(responses))
        study.collect("P01", dest)
        if choice == "withdraw":
            assert not dest.exists()
    row = json.loads(dest.read_text())
    assert row["attempts"][0] == {"path": "spot", "elapsed_ms": 1, "unaided": True, "parts": [True, False, True]}


def test_ambiguous_json_answers_refused(tmp_path):
    file = tmp_path / "session.json"
    file.write_text('{"consented":false,"consented":true}')
    with pytest.raises(ValueError):
        study.read(file)
