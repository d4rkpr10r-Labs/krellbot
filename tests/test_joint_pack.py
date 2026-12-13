"""Joint v3 shares explicit research inputs and never grants a deployment action."""

import json
from copy import deepcopy

import pytest

from krellbot import cli
from krellbot.application import strategy_bundle
from krellbot.application.strategy import DraftNotRunnable, StrategyDraftService
from krellbot.pack import check, check_document, evaluate, load_pack, pack_format
from krellbot.research.experiment_manifest import digest
from tests.test_cross_market_study import case


def example():
    item = case()
    market = item["recording"]["observations"][0]["market"]
    pack = {
        "schema_version": 3,
        "asset_class": "joint",
        "id": item["pack"]["id"],
        "model": "btc_threshold_blend_v1",
        "spot_input": item["mapping"],
        "event_contract": item["pack"],
        "rules_sha256": digest([market["rules_primary"], market["rules_secondary"]]),
        "decision_ms": item["decision_ms"],
        "as_of_ms": item["as_of_ms"],
    }
    return pack, {"spot": item["spot"], "recording": item["recording"]}


def test_lint_and_draft_round_trip_can_never_arm(tmp_path):
    pack, _ = example()
    assert pack_format(pack) == "joint" and not check_document(pack)
    assert check(pack)
    path = tmp_path / "joint.json"
    path.write_text(json.dumps(pack))
    assert load_pack(path) == ("joint", pack)
    for action in (evaluate.run, evaluate.run_series):
        with pytest.raises(ValueError, match="joint"):
            action(pack, [])
    drafts = StrategyDraftService(tmp_path)
    revision = drafts.create(pack)["revision_id"]
    snapshot = drafts.validate(revision)
    assert snapshot["state"] == "validated" and not snapshot["runnable"]
    for action in (drafts.pack_for_arm, drafts.mark_deployed):
        with pytest.raises(DraftNotRunnable, match="joint"):
            action(revision)
    raw = strategy_bundle.export_bundle(tmp_path, pack["id"], jobs=None)
    target = tmp_path / "receiver"
    review = strategy_bundle.dry_run(target, raw)
    assert review["counts"]["create"] == 1
    strategy_bundle.commit(target, raw, plan_sha256=review["plan_sha256"])
    imported = StrategyDraftService(target).get(revision)
    assert imported["pack"] == pack and imported["state"] == "draft" and not imported["runnable"]
    assert not (target / "ops.sqlite").exists()


@pytest.mark.parametrize(
    ("field", "invalid"),
    [
        ("model", "exec"),
        ("mode", "live"),
        ("schema_version", 3.0),
        ("event_contract.id", "unbound"),
        ("event_contract.risk.max_open_markets", 2),
        ("event_contract.forecast.input_version", "Bearer DEMO"),
        ("event_contract.forecast.source", "file:///home/demo/input"),
        ("spot_input.reference", "../private.csv"),
        ("spot_input.reference", "private/report.dat"),
        ("spot_input.reference", "api_key=DEMO"),
        ("spot_input.reference", "unknown"),
        ("spot_input.venue", []),
        ("spot_input.pair", "ETHUSD"),
        ("spot_input.strike_usd", "NaN"),
        ("spot_input.timezone", "CET"),
        ("rules_sha256", "wrong"),
        ("decision_ms", 0),
        ("as_of_ms", 0),
    ],
)
def test_no_implicit_mapping_or_private_bundle(tmp_path, field, invalid):
    pack, _ = example()
    node = pack
    *path, leaf = field.split(".")
    for name in path:
        node = node[name]
    node[leaf] = invalid
    issues = check_document(pack)
    assert issues and "DEMO" not in str(issues)
    store = StrategyDraftService(tmp_path)
    assert store.validate(store.create(pack)["revision_id"])["state"] == "draft"
    with pytest.raises(strategy_bundle.BundleRefused):
        strategy_bundle.export_bundle(tmp_path, pack["id"], jobs=None)


def test_joint_paper_replay_binds_all_inputs_and_execution(tmp_path):
    from krellbot.application.joint_paper import replay, verify

    pack, data = example()
    originals = deepcopy((pack, data))
    result = replay(tmp_path, pack, data)
    assert result["pack_sha256"] == digest(pack)
    assert result["spot_sha256"] == digest(data["spot"])
    assert result["recording_sha256"] == digest(data["recording"])
    assert result["probability_yes"] == "0.55"
    execution = result["paper"]
    assert [event["status"] for event in execution["sequence"]] == ["waiting", "filled", "settled"]
    assert execution["sequence"][1]["fills"][0]["fee"] == "0.035"
    assert execution["sequence_sha256"] == digest(execution["sequence"])
    assert len(execution["ledger_sha256"]) == 64
    assert originals == (pack, data)
    assert verify(tmp_path / "receiver", pack, data, result)
    bad = deepcopy(result)
    bad["paper"]["sequence"][1]["fills"][0]["fee"] = "0"
    assert not verify(tmp_path, pack, data, bad)
    data["spot"]["candles"][0]["received_ms"] += 1
    assert not verify(tmp_path, pack, data, result)
    pack["event_contract"]["minimum_edge"] = "0.01"
    assert not verify(tmp_path, pack, originals[1], result)
    assert not (tmp_path / "ops.sqlite").exists()


def test_late_close_or_missing_depth_never_falls_back_to_prior(tmp_path):
    from krellbot.application.joint_paper import replay

    pack, data = example()
    data["spot"]["candles"][0]["received_ms"] = pack["decision_ms"]
    assert replay(tmp_path, pack, data)["paper"] == {"skip": "no_available_close", "sequence": []}
    pack, data = example()
    data["recording"]["observations"][1]["book"] = None
    assert replay(tmp_path, pack, data)["paper"] == {"skip": "missing_later_depth", "sequence": []}
    pack["rules_sha256"] = "0" * 64
    with pytest.raises(ValueError):
        replay(tmp_path, pack, data)


def test_local_cli_uses_no_keys_and_accepts_no_embedded_strategy(tmp_path, monkeypatch, capsys):
    pack, data = example()
    monkeypatch.setattr(cli.kb_secrets, "migrate_legacy", lambda: pytest.fail("touching credentials"))
    paths = [tmp_path / "joint.json", tmp_path / "data.json"]
    for path, payload in zip(paths, [pack, data]):
        path.write_text(json.dumps(payload))
    args = ["krellbot", "joint", *map(str, paths)]
    assert cli.main(args) == 0
    assert json.loads(capsys.readouterr().out)["pack_sha256"] == digest(pack)
    paths[1].write_text(json.dumps({**data, "pack": "DEMO"}))
    assert cli.main(args) == 1
    assert "DEMO" not in str(capsys.readouterr())
    paths[1].write_text('{"spot":null,' + json.dumps(data)[1:])
    assert cli.main(args) == 1


def test_documented_fixture_runs_in_an_empty_home(tmp_path):
    from pathlib import Path

    from krellbot.application.joint_paper import from_files

    root = Path(__file__).resolve().parents[1] / "docs/examples/joint"
    pack, data = example()
    assert json.loads((root / "pack.json").read_bytes()) == pack
    assert json.loads((root / "inputs.json").read_bytes()) == data
    assert from_files(tmp_path, root / "pack.json", root / "inputs.json")["paper"]["sequence"][-1]["payout"] == "2"
