"""A 1.1 basket validates for inspection and its own replay only. Nothing else runs it."""

import json
from pathlib import Path

import pytest

from krellbot import cli
from krellbot.application import strategy_bundle
from krellbot.application.experiment_verifier import record
from krellbot.application.research import ResearchRequest, ResearchService
from krellbot.application.strategy import DraftNotRunnable, StrategyDraftService
from krellbot.pack import evaluate
from krellbot.pack.formats import PLAN_ARM_REFUSAL
from krellbot.pack.lint import check, check_document
from krellbot.pack.spot_plan import recurring_plan
from krellbot.run import arm_terms_from_pack
from tests.test_basket_replay import basket, recording


def test_every_engine_gate_refuses_a_basket_plan(tmp_path, capsys):
    plan = basket()
    assert check_document(plan) == [] and not recurring_plan(plan)
    # Arming, backtests, research runs, sweeps, walk-forward, portfolios and replay comparisons all run check().
    assert check(plan) == check(plan, expand_parameters=False) == [{"field": "execution", "message": PLAN_ARM_REFUSAL}]
    for mode in ("paper", "live"):
        assert arm_terms_from_pack(plan, venue="kraken", mode=mode) == 2
        assert capsys.readouterr().out == f"execution: {PLAN_ARM_REFUSAL}\n"
    for engine in (evaluate.run, evaluate.run_series):
        with pytest.raises(ValueError, match=f"^{PLAN_ARM_REFUSAL}$"):
            engine(plan, [])
    refused = ResearchService(home=tmp_path).run(
        ResearchRequest(pack_path=tmp_path / "basket.json", venue="kraken", dataset_csv=tmp_path / "x.csv", pack=plan)
    )
    assert not refused.ok and refused.refusal["code"] == "invalid_pack"
    with pytest.raises(ValueError, match=r"^Unsupported experiment pack\.$"):
        record(tmp_path, plan, {})
    cli._print_dsl_pack(plan)
    assert "Inspection only. Cannot arm or backtest." in capsys.readouterr().out
    assert list(tmp_path.iterdir()) == []


def test_a_basket_draft_validates_and_travels_in_a_bundle_but_never_arms_or_deploys(tmp_path):
    plan = basket()
    drafts = StrategyDraftService(tmp_path)
    saved = drafts.validate(drafts.create(plan)["revision_id"])
    assert (saved["state"], saved["runnable"], saved["pack_format"]) == ("validated", False, "spot_plan")
    for action in (drafts.pack_for_arm, drafts.mark_deployed):
        with pytest.raises(DraftNotRunnable) as caught:
            action(saved["revision_id"])
        assert caught.value.reason == PLAN_ARM_REFUSAL
    raw = strategy_bundle.export_bundle(tmp_path, plan["id"], jobs=None)
    target = tmp_path / "other"
    review = strategy_bundle.dry_run(target, raw)
    strategy_bundle.commit(target, raw, plan_sha256=review["plan_sha256"])
    imported = StrategyDraftService(target).get(saved["revision_id"])
    assert imported["pack"] == plan and imported["state"] == "draft" and not imported["runnable"]


def test_the_grid_replay_route_refuses_a_basket_revision(home):
    from tests.test_grid_api import _post_json, _session, _validated

    _, revision = _validated(home, basket())
    app, headers = _session(home)
    path = f"/api/v1/strategies/drafts/{revision}/grid-replay"
    status, _, body, _ = _post_json(app, path, recording(), headers=headers)
    assert (status, json.loads(body)["error"]["code"]) == (409, "grid_not_validated")
    assert not (Path(home) / "run" / "paper-kraken.json").exists()


def test_a_validator_from_before_the_basket_field_refuses_a_basket_plan():
    from importlib import resources

    from jsonschema import Draft202012Validator

    schema = json.loads(resources.files("krellbot.pack").joinpath("schema-execution-v1.1.json").read_text())
    del schema["properties"]["basket"]
    errors = list(Draft202012Validator(schema).iter_errors(basket()["execution"]))
    assert [error.validator for error in errors] == ["additionalProperties"]
