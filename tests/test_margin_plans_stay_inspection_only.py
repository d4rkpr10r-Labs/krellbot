"""A 1.1 margin plan validates for inspection and its own replay only. Nothing arms, runs or backtests it."""

import json
from pathlib import Path

import pytest

from krellbot import cli
from krellbot.application.experiment_verifier import record
from krellbot.application.research import ResearchRequest, ResearchService
from krellbot.application.strategy import DraftNotRunnable, StrategyDraftService
from krellbot.pack import evaluate
from krellbot.pack.formats import PLAN_ARM_REFUSAL
from krellbot.pack.lint import check, check_document
from krellbot.pack.spot_plan import recurring_plan
from krellbot.run import arm_terms_from_pack
from tests.test_margin_replay import plan, recording, run


@pytest.mark.parametrize("product", ["linear_perpetual", "spot_margin_short"])
def test_every_engine_gate_refuses_a_margin_plan(tmp_path, capsys, product):
    margin = plan(product=product)
    assert check_document(margin) == [] and not recurring_plan(margin)
    # Arming, backtests, research runs, sweeps, walk-forward, portfolios and replay comparisons all run check().
    assert check(margin) == [{"field": "execution", "message": PLAN_ARM_REFUSAL}]
    for venue in ("binance", "kraken"):
        for mode in ("paper", "live"):
            assert arm_terms_from_pack(margin, venue=venue, mode=mode) == 2
            assert capsys.readouterr().out == f"execution: {PLAN_ARM_REFUSAL}\n"
    for engine in (evaluate.run, evaluate.run_series):
        with pytest.raises(ValueError, match=f"^{PLAN_ARM_REFUSAL}$"):
            engine(margin, [])
    refused = ResearchService(home=tmp_path).run(
        ResearchRequest(
            pack_path=tmp_path / "margin.json", venue="binance", dataset_csv=tmp_path / "x.csv", pack=margin
        )
    )
    assert not refused.ok and refused.refusal["code"] == "invalid_pack"
    with pytest.raises(ValueError, match=r"^Unsupported experiment pack\.$"):
        record(tmp_path, margin, {})
    cli._print_dsl_pack(margin)
    summary = capsys.readouterr().out
    assert "  Isolated margin plan 1.1. Inspection only. Cannot arm or backtest.\n" in summary
    assert "Spot execution plan" not in summary
    assert list(tmp_path.iterdir()) == []


def test_a_margin_draft_validates_but_never_arms_deploys_or_opens_in_run(tmp_path):
    drafts = StrategyDraftService(tmp_path)
    saved = drafts.validate(drafts.create(plan())["revision_id"])
    assert (saved["state"], saved["runnable"], saved["pack_format"]) == ("validated", False, "spot_plan")
    for action in (drafts.pack_for_arm, drafts.mark_deployed):
        with pytest.raises(DraftNotRunnable) as caught:
            action(saved["revision_id"])
        assert caught.value.reason == PLAN_ARM_REFUSAL
    assert not drafts.is_runnable(saved["revision_id"])


def test_the_spot_grid_and_basket_replays_refuse_a_margin_plan(home):
    from krellbot.application.basket import replay_basket
    from krellbot.execution.grid import replay_grid
    from tests.test_basket_replay import recording as basket_recording
    from tests.test_grid_api import _post_json, _session, _validated
    from tests.test_grid_replay import recording as grid_recording

    with pytest.raises(ValueError, match="^expected a validated spot grid$"):
        replay_grid(plan(), grid_recording())
    with pytest.raises(ValueError, match="^expected a validated basket$"):
        replay_basket(plan(), basket_recording())
    _, revision = _validated(home, plan())
    app, headers = _session(home)
    for kind, tape in (("grid", grid_recording()), ("basket", basket_recording())):
        path = f"/api/v1/strategies/drafts/{revision}/{kind}-replay"
        status, _, body, _ = _post_json(app, path, tape, headers=headers)
        assert (status, json.loads(body)["error"]["code"]) == (409, f"{kind}_not_validated")
    assert not list((Path(home) / "run").glob("paper-*.json"))


def test_a_margin_replay_writes_nothing_to_the_krellbot_home(tmp_path, monkeypatch):
    monkeypatch.setenv("KRELLBOT_HOME", str(tmp_path))
    run(plan(), recording())
    assert list(tmp_path.iterdir()) == []


def test_a_validator_from_before_the_margin_field_refuses_a_margin_plan():
    from importlib import resources

    from jsonschema import Draft202012Validator

    schema = json.loads(resources.files("krellbot.pack").joinpath("schema-execution-v1.1.json").read_text())
    del schema["properties"]["margin"]
    errors = list(Draft202012Validator(schema).iter_errors(plan()["execution"]))
    assert [error.validator for error in errors] == ["additionalProperties"]
