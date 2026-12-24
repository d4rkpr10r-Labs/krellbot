"""Below a coverage floor the assessment gives counts and the missed floors, never a comparison (ADR 1206)."""

import json
import sqlite3
from contextlib import closing

import pytest

from krellbot.application.forecast_assessment import assess
from krellbot.application.forecast_scores import score
from tests.test_forecast_scores import UNREADABLE, prediction, sealed
from tests.test_forecast_split import holdout
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app

ASSESSMENT = "/api/v1/prediction-forecasts/assessment/scores"
COMPARISON = {"brier", "paired_brier", "midpoint_brier", "difference", "interval", "seed", "deciles", "spreads"}


def rows(n=100, pairs=80, groups=30, *, name="F", probability="0.9"):
    """``n`` settled YES forecasts. The first ``pairs`` have a midpoint of 0.5 and fall in ``groups`` event groups."""
    return [
        prediction(f"{name}{i}", probability, "1", "0.5" if i < pairs else None, "0.02", f"{name}{i % groups}")
        for i in range(n)
    ]


def revealed(train, test):
    return {
        "state": "revealed",
        "sha256": "e" * 64,
        "cutoff_ms": 9000,
        "embargo_ms": 500,
        "counts": {"train": train["n"], "held": test["n"] + 2, "test": test["n"], "purged": 2},
        "train": train,
        "test": test,
    }


def floor(name, required, short):
    return {"floor": name, "required": required, "short": short}


def test_every_floor_is_met_exactly_at_its_threshold():
    s = score(rows(100, 80, 30))
    report = assess(revealed(s, s))
    assert (s["n"], s["paired"], s["clusters"]) == (100, 80, 30)
    assert report["train"] == {**s, "coverage_only": False}
    assert report["test"] == {**s, "coverage_only": False, "comparison": "lower_error"}


BELOW = {
    "one forecast short": ((99, 80, 30), [floor("scored_forecasts", 100, 1)]),
    "one midpoint short": ((100, 79, 30), [floor("paired_midpoints", 80, 1)]),
    "one event group short": ((100, 80, 29), [floor("event_groups", 30, 1)]),
    # 199 of 250 is 79.6%, which rounds to 80%. Each floor is tested before any rounding.
    "short only before rounding": ((250, 199, 30), [floor("paired_midpoints", 200, 1)]),
    "no pairs": ((100, 0, 1), [floor("paired_midpoints", 80, 80), floor("event_groups", 30, 30)]),
    "every event in one group": ((100, 100, 1), [floor("event_groups", 30, 29)]),
    "a handful": (
        (3, 2, 2),
        [floor("scored_forecasts", 100, 97), floor("paired_midpoints", 3, 1), floor("event_groups", 30, 28)],
    ),
}


@pytest.mark.parametrize("sample,missed", BELOW.values(), ids=BELOW)
def test_below_any_floor_gives_counts_and_each_missed_floor_with_its_shortfall(sample, missed):
    s = score(rows(*sample))
    report = assess(revealed(s, s))
    counts = {"n": s["n"], "paired": s["paired"], "unmatched": s["unmatched"], "clusters": s["clusters"]}
    for part in ("train", "test"):
        assert report[part] == {"coverage_only": True, **counts, "missed": missed}
        assert not COMPARISON & set(report[part]) and "comparison" not in report[part]


def test_a_verdict_needs_a_revealed_test_sample_and_a_whole_interval_on_one_side_of_zero():
    better, worse = score(rows()), score(rows(probability="0.1"))
    assert "comparison" not in assess(revealed(better, better))["train"]
    assert assess(revealed(better, worse))["test"]["comparison"] == "higher_error"
    for interval in (None, ["0", "0.5"], ["-0.1", "0.5"], ["-0.5", "0"]):
        test = assess(revealed(better, {**better, "interval": interval}))["test"]
        assert test["comparison"] == "inconclusive" and test["interval"] == interval
    # The point estimate must agree with the interval's side.
    for scores in (better, worse):
        assert assess(revealed(better, {**scores, "difference": "0"}))["test"]["comparison"] == "inconclusive"
    # An interval that only touches zero is not below it.
    touching = {**worse, "interval": [worse["interval"][0], "0"]}
    assert assess(revealed(better, touching))["test"]["comparison"] == "inconclusive"


def test_inconsistent_counts_or_interval_are_refused():
    s = score(rows())
    for broken in ({**s, "unmatched": 21}, {**s, "clusters": 81}, {**s, "n": True}, {**s, "interval": ["0.2", "0.1"]}):
        with pytest.raises(ValueError):
            assess(revealed(s, broken))


def assessed(app, headers):
    status, _, body = call(app, ASSESSMENT, headers)
    return status, body


def test_each_side_of_the_split_is_checked_from_its_stored_records(tmp_path):
    app = _build_app(tmp_path)
    reads = session(app)[:3]
    enough, sparse = rows(100, 80, 30, name="T"), rows(100, 80, 29, name="H")
    holdout(tmp_path, json.dumps(sealed(enough, sparse)), revealed=1)
    status, body = assessed(app, reads)
    assert status == 200 and body["counts"] == {"train": 100, "held": 100, "test": 100, "purged": 0}
    assert body["train"]["coverage_only"] is False and body["train"]["difference"] == "0.24"
    assert body["test"]["missed"] == [floor("event_groups", 30, 1)] and not COMPARISON & set(body["test"])
    holdout(tmp_path, json.dumps(sealed(sparse, enough)), revealed=1)
    status, body = assessed(app, reads)
    assert body["train"]["missed"] == [floor("event_groups", 30, 1)] and not COMPARISON & set(body["train"])
    assert body["test"]["comparison"] == "lower_error"


def test_before_the_reveal_nothing_shows_whether_the_held_back_set_would_meet_a_floor(tmp_path):
    app = _build_app(tmp_path)
    reads = session(app)[:3]
    train = rows(3, 2, 2, name="T")
    answers = []
    for held in (rows(100, 80, 30, name="H"), rows(100, 0, 1, name="H")):
        holdout(tmp_path, json.dumps(sealed(train, held)))
        status, body = assessed(app, reads)
        assert status == 200 and body.pop("sha256")
        answers.append(body)
    assert answers[0] == answers[1]
    assert answers[0] == {
        "state": "locked",
        "cutoff_ms": 150,
        "embargo_ms": 0,
        "counts": {"train": 3, "held": 100},
        "train": answers[0]["train"],
    }
    assert answers[0]["train"]["coverage_only"] is True and "H0" not in json.dumps(answers[0])


def test_a_split_saved_before_midpoints_still_loads_with_counts_only_and_stays_unchanged(tmp_path):
    app = _build_app(tmp_path)
    reads = session(app)[:3]
    old = rows(3, 0, 1)
    for row in old:
        del row["baseline"]
    holdout(tmp_path, json.dumps(sealed(old)))
    path = tmp_path / "ops.sqlite"
    with closing(sqlite3.connect(path)) as db:
        stored = db.execute("SELECT * FROM forecast_holdout_v1").fetchall()
    status, body = assessed(app, reads)
    assert status == 200 and body["train"] == {
        "coverage_only": True,
        "n": 3,
        "paired": 0,
        "unmatched": 3,
        "clusters": 0,
        "missed": [floor("scored_forecasts", 100, 97), floor("paired_midpoints", 3, 3), floor("event_groups", 30, 30)],
    }
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT * FROM forecast_holdout_v1").fetchall() == stored


def test_assessment_route_keeps_the_session_checks_and_the_coded_refusal(tmp_path):
    app = _build_app(tmp_path)
    host, origin, cookie, _ = session(app)
    assert assessed(app, [host, origin, cookie]) == (200, {"state": "unlocked"})
    for refused in ([host, origin], [host, ("Origin", "http://evil.example"), cookie]):
        assert assessed(app, refused)[0] == 403
    assert assessed(app, [("Host", "evil.example"), cookie]) == (403, {"detail": "loopback only"})
    holdout(tmp_path, json.dumps(sealed(rows(3, 2, 2))))
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db, db:
        db.execute("UPDATE forecast_holdout_v1 SET digest='0'")
    assert assessed(app, [host, origin, cookie]) == (503, UNREADABLE)
    damaged = {**prediction("B", "0.8", "1", "0.5", "0.02", "b"), "probability_yes": "NaN"}
    holdout(tmp_path, json.dumps(sealed(rows(3, 2, 2), [damaged])), revealed=1)
    assert assessed(app, [host, origin, cookie]) == (503, UNREADABLE)
