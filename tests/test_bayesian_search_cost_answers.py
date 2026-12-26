"""The frontend reader's Bayesian search answers at a setup's own costs are the server's (ADR 0712).

``frontend/src/features/research/bayesianSearchCostAnswers.json`` holds two
real ``GET /api/v1/jobs/{id}/sweep`` answers for a search sent without cost
scenarios, so its one scenario is the request's own costs: none at all (the
engine's default, ``null`` in the scenario and in every trial), and a fee
with no slippage. ``bayesianSearchAnswers.json`` covers how a search ends,
always with two explicit cost scenarios; the reader checks each trial's
costs against its scenario, so these two shapes must read too. This module
captures them afresh through the real API and job manager and checks the
file still holds them, apart from job ids and what a release changes.

After a deliberate change to what the server answers, rebuild the file with
``KRELLBOT_HOME=$(mktemp -d) uv run --no-sync python -c "from
tests.test_bayesian_search_cost_answers import regenerate; regenerate()"``.

Every candle is synthetic local data and every figure a simulated backtest
figure, never market performance.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from tests.test_bayesian_search_recorded_answers import SEARCH, _Home, _stable
from tests.test_research_sweep_trial_ledger import _run, _sweep

ANSWERS = Path(__file__).parents[1] / "frontend/src/features/research/bayesianSearchCostAnswers.json"


def _search(at: _Home, **costs) -> dict:
    payload = _sweep(at.pack, at.csv, at.stamps, optimizer=SEARCH, cost_scenarios=None, **costs)
    return at.answer(_run(at.app, at.csrf, at.session, payload))


def capture(root: Path) -> dict[str, dict]:
    """Both answers, captured afresh under ``root``."""

    # A lock past the window (bars 22 and 23), which no trial's bars reach.
    return {"default_costs": _search(_Home(root, (22, 23))), "fee_only": _search(_Home(root), fee_bps=10)}


def regenerate() -> None:
    with tempfile.TemporaryDirectory() as root:
        answers = capture(Path(root))
    ANSWERS.write_text(json.dumps(answers, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def test_the_readers_answers_at_a_setups_own_costs_are_what_the_server_answers(tmp_path: Path) -> None:
    recorded = json.loads(ANSWERS.read_text(encoding="utf-8"))
    fresh = capture(tmp_path)
    assert sorted(recorded) == sorted(fresh)
    for name in fresh:
        assert _stable(recorded[name]) == _stable(fresh[name]), name
    # One scenario, the request's own costs, named the same in every trial.
    scenarios = {name: body["sweep"]["cost_scenarios"] for name, body in recorded.items()}
    assert scenarios == {
        "default_costs": [{"index": 0, "fee_bps": None, "slippage_bps": None}],
        "fee_only": [{"index": 0, "fee_bps": 10, "slippage_bps": None}],
    }
    for name, body in recorded.items():
        (scenario,) = scenarios[name]
        assert body["sweep"]["complete"] is True and len(body["sweep"]["trials"]) == SEARCH["budget"]
        assert all(
            (trial["fee_bps"], trial["slippage_bps"]) == (scenario["fee_bps"], scenario["slippage_bps"])
            for trial in body["sweep"]["trials"]
        )
