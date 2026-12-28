"""Your own BTC study cases compared on one common sample, with scores only where main's coverage floors allow.

The comparison keeps what the study shows about each case's forecasts and nothing else of the case. Its common scores
are the study's own, checked by main's coverage policy exactly as the forecast split's are (ADR 1206), and it never
gives a verdict (ADR 1308).
"""

import json
from decimal import ROUND_UP, Inexact, Rounded, localcontext

import pytest

from krellbot.application import forecast_assessment, study_comparison
from krellbot.application.cross_market_study import ALTERNATIVES, study
from krellbot.research import experiment_manifest as manifest
from tests.test_btc_events import AS_OF, DECISION, NOW
from tests.test_cross_market_study import case
from tests.test_forecast_split import locked_registry
from tests.test_joint_paper_replay import files
from tests.test_prediction_run_recovery import fixture as recovery_fixture
from tests.test_study_transfer import PACK_ID, PRIVATE, inputs, lock
from tests.test_study_withholds_event_families import named

fixture = recovery_fixture

# Main's floors, read from the policy itself: a common sample of this many cases across this many cutoffs.
CASES = forecast_assessment.SCORED_FORECASTS
GROUPS = forecast_assessment.EVENT_GROUPS
PRIORS = ("0.50", "0.40", "0.65")


def sample(count, groups):
    """``count`` contracts across ``groups`` cutoffs, decided as `case()` decides one, with varied priors and outcomes.

    The later reading has no book, so no alternative replays and the study stays quick. The forecasts are unchanged.
    """
    cases = []
    for index in range(count):
        item = case(
            "no" if index % 4 == 3 else "yes",
            prior=PRIORS[index % len(PRIORS)],
            market=f"KXBTC-{index}",
            cutoff_ms=NOW + 1800 - index % groups,
        )
        item["recording"]["observations"][1]["book"] = None
        cases.append(item)
    return cases


def without_tables(report):
    """A coverage report without the calibration and spread tables, which the comparison does not show."""
    return {key: value for key, value in report.items() if key not in ("deciles", "spreads")}


def test_each_case_keeps_only_what_the_study_shows_about_its_forecasts(tmp_path):
    cases = inputs()
    before = files(tmp_path)
    compared = study_comparison.compare(tmp_path / "home", cases)
    report = study(tmp_path / "again", cases)
    assert set(compared) == {"format", "study_sha256", "decisions", "coverage", "common"}
    assert compared["format"] == "krellbot.btc-study-comparison.v1"
    assert compared["study_sha256"] == report["study_sha256"]
    one, two, three = compared["decisions"]
    assert one == {
        "input_sha256": manifest.digest(cases[0]),
        "decision_ms": DECISION,
        "as_of_ms": AS_OF,
        "cutoff_ms": NOW + 1800,
        "outcome": "settled",
        "target_yes": "1",
        "effect": "helped",
        "reason": None,
        "alternatives": {
            "market": {"probability_yes": "0.45", "skip": None},
            "spot": {"probability_yes": "0.55", "skip": None},
            "removed": {"probability_yes": "0.50", "skip": None},
        },
    }
    # No spot close, so the spot blend has no forecast and names why. The other two still forecast.
    assert (two["effect"], two["reason"], two["outcome"], two["target_yes"]) == (
        "skipped",
        "no_available_close",
        "settled",
        "0",
    )
    assert two["alternatives"] == {
        "market": {"probability_yes": "0.45", "skip": None},
        "spot": {"probability_yes": None, "skip": "no_available_close"},
        "removed": {"probability_yes": "0.50", "skip": None},
    }
    assert (three["effect"], three["reason"], three["outcome"], three["target_yes"]) == (
        "unknown",
        "no_final",
        "no_final",
        None,
    )
    # The study's own counts for each alternative, without its paper replays.
    assert compared["coverage"] == {
        mode: {key: report["coverage"][mode][key] for key in ("decisions", "forecasts", "resolved", "no_forecast")}
        for mode in ALTERNATIVES
    }
    # One case judged with all three forecasts is far below the floors: counts and each floor missed, never a score.
    assert compared["common"] == {
        mode: forecast_assessment._report(report["common"]["scores"][mode], held_out=False) for mode in ALTERNATIVES
    }
    assert compared["common"]["spot"] == {
        "coverage_only": True,
        "n": 1,
        "paired": 1,
        "unmatched": 0,
        "clusters": 1,
        "missed": [
            {"floor": "scored_forecasts", "required": CASES, "short": CASES - 1},
            {"floor": "event_groups", "required": GROUPS, "short": GROUPS - 1},
        ],
    }
    shown = json.dumps(compared)
    assert not any(text in shown for text in PRIVATE) and str(tmp_path) not in shown
    # No market name, contract term, pack, recording, spot row or paper replay leaves the study.
    for row in compared["decisions"]:
        assert set(row) == {
            "input_sha256",
            "decision_ms",
            "as_of_ms",
            "cutoff_ms",
            "outcome",
            "target_yes",
            "effect",
            "reason",
            "alternatives",
        }
    assert files(tmp_path) == before


@pytest.mark.parametrize(
    ("count", "groups", "missed"),
    [
        (CASES - 1, GROUPS, [{"floor": "scored_forecasts", "required": CASES, "short": 1}]),
        (CASES, GROUPS - 1, [{"floor": "event_groups", "required": GROUPS, "short": 1}]),
        (CASES, GROUPS, []),
    ],
    ids=["one case short", "one cutoff group short", "every floor met"],
)
def test_scores_appear_only_once_the_common_sample_meets_every_coverage_floor(tmp_path, count, groups, missed):
    cases = sample(count, groups)
    compared = study_comparison.compare(tmp_path / "home", cases)
    scores = study(tmp_path / "again", cases)["common"]["scores"]
    for mode in ALTERNATIVES:
        common = compared["common"][mode]
        # Every case in the common sample has a saved midpoint, so the 80% midpoint floor is always met here.
        assert (common["n"], common["paired"], common["unmatched"], common["clusters"]) == (count, count, 0, groups)
        report = forecast_assessment._report(scores[mode], held_out=False)
        if missed:
            counts = {"n": count, "paired": count, "unmatched": 0, "clusters": groups}
            assert common == report == {"coverage_only": True, **counts, "missed": missed}
        else:
            # The scorer's own figures, checked by the policy, and never a verdict.
            assert common == without_tables(report)
            assert common["coverage_only"] is False and "comparison" not in common
            assert common["interval"] is not None
    if not missed:
        # The market alternative is the midpoint itself. Each alternative is paired with it on every common case.
        market = compared["common"]["market"]
        assert (market["difference"], market["interval"]) == ("0", ["0", "0"])
        for mode in ALTERNATIVES:
            figures = compared["common"][mode]
            assert figures["paired_brier"] == figures["brier"] and figures["midpoint_brier"] == market["brier"]
        assert compared["common"]["spot"]["difference"] != "0"


def test_a_case_this_home_blocks_shows_only_its_block_and_moves_no_other_case_or_score(tmp_path):
    cases = sample(CASES, GROUPS)
    # A case whose prior, spot blend and cutoff appear nowhere else.
    hidden = case(prior="0.123456", market="KXBTC-HIDDEN", cutoff_ms=NOW + 1500)
    hidden["pack"]["id"] = PACK_ID
    lock(tmp_path / "locked", PACK_ID)
    plain = study_comparison.compare(tmp_path / "plain", cases)
    locked = study_comparison.compare(tmp_path / "locked", [*cases, hidden])
    *rows, block = locked["decisions"]
    assert rows == plain["decisions"]
    assert locked["common"] == plain["common"] and locked["common"]["spot"]["coverage_only"] is False
    assert block == {
        "input_sha256": manifest.digest(hidden),
        "decision_ms": DECISION,
        "as_of_ms": AS_OF,
        "cutoff_ms": None,
        "outcome": None,
        "target_yes": None,
        "effect": "blocked",
        "reason": "holdout_overlap",
        "alternatives": {mode: {"probability_yes": None, "skip": "holdout_overlap"} for mode in ALTERNATIVES},
    }
    shown = json.dumps(locked)
    assert "0.123456" not in shown and "0.361728" not in shown and str(NOW + 1500) not in shown
    # The block counts as a decision with no forecast, for its reason, and nowhere else.
    for mode in ALTERNATIVES:
        counts = plain["coverage"][mode]
        assert locked["coverage"][mode] == {
            **counts,
            "decisions": CASES + 1,
            "no_forecast": {**counts["no_forecast"], "holdout_overlap": 1},
        }


def test_a_withheld_contract_and_a_sibling_in_its_event_family_compare_alike(tmp_path, fixture):
    _, clock, client, _ = fixture
    locked_registry(tmp_path, client, clock)
    before = (tmp_path / "ops.sqlite").read_bytes()
    withheld, sibling, trained = study_comparison.compare(
        tmp_path, [case(market="TEST"), named("TEST"), case(market="TRAIN")]
    )["decisions"]
    # Neither the row nor what it holds tells the sibling from the contract the split withholds.
    assert {**withheld, "input_sha256": None} == {**sibling, "input_sha256": None}
    assert (withheld["effect"], withheld["reason"], withheld["cutoff_ms"], withheld["outcome"]) == (
        "blocked",
        "forecast_withheld",
        None,
        None,
    )
    assert withheld["alternatives"] == {
        mode: {"probability_yes": None, "skip": "forecast_withheld"} for mode in ALTERNATIVES
    }
    assert trained["effect"] == "helped"
    assert (tmp_path / "ops.sqlite").read_bytes() == before


def test_the_comparison_does_not_depend_on_the_callers_decimal_context(tmp_path):
    cases = sample(CASES, GROUPS)
    expected = study_comparison.compare(tmp_path / "a", cases)
    with localcontext() as context:
        context.prec, context.rounding = 3, ROUND_UP
        context.traps[Inexact] = context.traps[Rounded] = True
        assert study_comparison.compare(tmp_path / "b", cases) == expected
