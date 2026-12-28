"""Compare your own BTC study cases on one common sample, in this home (ADR 1308).

Only the Markets study routes `compare` and `joint/compare` (`api/studies.py`) call it, never a run or command. It
runs `cross_market_study.study` on the caller's cases and keeps, for each decision, what the study shows about its
forecasts: the case digest, the decision and source times, the cutoff the contract was bound to, the outcome, the
effect and each alternative's probability or the reason it has none. A decision the home blocks keeps only its block.
Nothing else of a case is kept: no market name, contract term, pack, recording, spot row or paper replay.

The common sample is the study's own `common`: the decisions judged on a settled outcome, in time, on which all three
alternatives forecast. Its scores are checked by main's coverage policy (`forecast_assessment`, ADR 1206) exactly as
the forecast split's are, so below any floor they give their counts and each floor missed, never a score, and they
never give a verdict. Nothing is written to the home. Malformed input raises ValueError, and a refusal raises
`ExperimentRefused`, as `study` does. An optional ``check`` is called with the study's report before anything is kept,
and whatever it raises stops the comparison: `joint/compare` checks a fresh joint receipt this way (ADR 1309). A
comparison is research on recorded data, never market performance.
"""

from krellbot.application import forecast_assessment
from krellbot.application.cross_market_study import ALTERNATIVES, study

FORMAT = "krellbot.btc-study-comparison.v1"
# The study's counts for each alternative. Its counts of paper replays are not about forecasts.
_COUNTED = ("decisions", "forecasts", "resolved", "no_forecast")
# The calibration and spread tables of a score, which the comparison does not show.
_TABLES = ("deciles", "spreads")


def _decision(row):
    """A decision's forecasts. An alternative with no probability names why, as the study does."""
    contract = row["contract"]
    return {
        "input_sha256": row["input_sha256"],
        "decision_ms": row["decision_ms"],
        "as_of_ms": row["as_of_ms"],
        # Only a decision the study binds to its contract has one. A blocked, too late or unbound decision has none.
        "cutoff_ms": None if contract is None else contract["cutoff_ms"],
        "outcome": row["outcome"],
        "target_yes": row["target_yes"],
        "effect": row["effect"],
        "reason": row["reason"],
        "alternatives": {
            mode: {
                "probability_yes": row["probabilities"][mode],
                "skip": row["executions"][mode]["reason"] if row["probabilities"][mode] is None else None,
            }
            for mode in ALTERNATIVES
        },
    }


def _common(scores):
    """One alternative's common score as main's coverage policy reports it, without a verdict."""
    report = forecast_assessment._report(scores, held_out=False)
    return {key: value for key, value in report.items() if key not in _TABLES}


def compare(home, cases, *, check=None):
    """The decisions of ``cases`` in ``home``, their counts and their common sample, scored only above every floor."""
    report = study(home, cases)
    if check is not None:
        check(report)
    return {
        "format": FORMAT,
        "study_sha256": report["study_sha256"],
        "decisions": [_decision(row) for row in report["decisions"]],
        "coverage": {mode: {key: report["coverage"][mode][key] for key in _COUNTED} for mode in ALTERNATIVES},
        "common": {mode: _common(report["common"]["scores"][mode]) for mode in ALTERNATIVES},
    }
