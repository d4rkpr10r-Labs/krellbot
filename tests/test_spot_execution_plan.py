"""Spot plan documents take part in inspection and byte-bound distribution."""

import json
from pathlib import Path

import pytest

from krellbot.application import pack_evidence, strategy_bundle
from krellbot.application.strategy import DraftNotRunnable, StrategyDraftService
from krellbot.backtest.receipt import pack_sha256
from krellbot.pack import check, evaluate, lint_pack, load_pack, pack_format

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def plan():
    pack = json.loads((FIXTURES / "packs/valid.json").read_bytes())
    pack["schema_version"] = 1.1
    pack["execution"] = {
        "entries": [
            {"order_type": "market", "time_in_force": "ioc", "weight_bps": 6000},
            {
                "order_type": "limit",
                "time_in_force": "gtd",
                "timeout_bars": 4,
                "limit_price": "35.1",
                "weight_bps": 4000,
            },
        ],
        "take_profits": [{"gain_bps": 500, "weight_bps": 3000}, {"gain_bps": 1000, "weight_bps": 7000}],
        "trailing_stop_bps": 120,
        "budget_schedule": {"every_bars": 6, "installment_quote": "12.50", "cap_quote": "100"},
    }
    return pack


def test_legacy_spot_receipt_identities_are_unchanged():
    expected = json.loads((FIXTURES / "spot_v1_digests.json").read_bytes())
    for name, digest in expected.items():
        kind, pack = load_pack(FIXTURES.parents[1] / name)
        assert kind == "dsl"
        assert pack_sha256(pack) == digest


def test_execution_plan_is_a_closed_lintable_document(tmp_path, plan):
    path = tmp_path / "pack.json"
    path.write_text(json.dumps(plan))
    assert lint_pack(path) == []
    assert pack_format(plan) == "spot_plan"
    assert load_pack(path) == ("spot_plan", plan)
    assert check(plan)  # Existing one-order executor must never silently discard the plan.
    with pytest.raises(ValueError, match="1.1"):
        evaluate.run_series(plan, [])
    with pytest.raises(ValueError, match="1.1"):
        evaluate.run(plan, [])
    assert check({**plan, "schema_version": 1})
    assert check({**plan, "schema_version": "1.1"})


@pytest.mark.parametrize(
    ("path", "bad"),
    [
        ("entries.0.weight_bps", 7000),
        ("entries.0.order_type", "python"),
        ("entries.0.time_in_force", "gtc"),
        ("entries.0.limit_price", "0.5"),
        ("entries.1.time_in_force", "gtc"),
        ("entries.1.limit_price", "NaN"),
        ("entries.1.timeout_bars", 1.5),
        ("entries", []),
        ("take_profits.1.gain_bps", 500),
        ("take_profits.0.weight_bps", 4000),
        ("trailing_stop_bps", True),
        ("trailing_stop_bps", 10000),
        ("budget_schedule.every_bars", 0),
        ("budget_schedule.cap_quote", "12.49"),
        ("budget_schedule.installment_quote", "0"),
        ("budget_schedule.installment_quote", "1e999"),
        ("budget_schedule.private_notes", "secret-value"),
    ],
)
def test_invalid_execution_plan_cannot_validate(tmp_path, plan, path, bad):
    node = plan["execution"]
    *keys, field = path.split(".")
    for key in keys:
        node = node[int(key) if key.isdigit() else key]
    node[field] = bad
    service = StrategyDraftService(tmp_path)
    snapshot = service.validate(service.create(plan)["revision_id"])
    assert not snapshot["runnable"] and snapshot["state"] == "draft"
    assert snapshot["errors"][0]["field"].startswith("execution")
    assert "secret-value" not in str(snapshot["errors"])


def test_import_and_validation_preserve_the_plan_without_arming(tmp_path, plan):
    store = StrategyDraftService(tmp_path)
    revision = store.create(plan)["revision_id"]
    checked = store.validate(revision)
    assert checked["state"] == "validated" and not checked["runnable"]
    with pytest.raises(DraftNotRunnable, match="1.1"):
        store.pack_for_arm(revision)
    raw = strategy_bundle.export_bundle(tmp_path, plan["id"], jobs=None)
    target = tmp_path / "other"
    review = strategy_bundle.dry_run(target, raw)
    assert review["counts"]["create"] == 1
    strategy_bundle.commit(target, raw, plan_sha256=review["plan_sha256"])
    imported = StrategyDraftService(target).get(revision)
    assert imported["pack"] == plan and imported["state"] == "draft" and not imported["runnable"]
    assert not (target / "ops.sqlite").exists()


def test_changed_budget_cannot_reuse_evidence(home, plan):
    packs = home / "packs"
    packs.mkdir(exist_ok=True)
    (packs / (plan["id"] + ".json")).write_text(json.dumps(plan))
    record = pack_evidence.build_pack_evidence(home, plan["id"], read_runs=lambda **_: [])
    assert record["pack_sha256"] == pack_sha256(plan)
    plan["execution"]["budget_schedule"]["cap_quote"] = "101"
    with pytest.raises(pack_evidence.EvidenceRefused):
        pack_evidence.bind(record, local_pack_sha256=pack_sha256(plan))


@pytest.mark.parametrize(
    "value",
    [
        "/home/test/key",
        r"C:\devices\key",
        "api_key=PRIVATE",
        "~/private/file.csv",
        "file:///home/demo/test.csv",
        "source=/home/demo/test.csv",
        "../private/file.csv",
        "bearer DEMO",
    ],
)
def test_nonportable_plans_never_export(tmp_path, plan, value):
    plan["origin"] = value
    StrategyDraftService(tmp_path).create(plan)
    with pytest.raises(strategy_bundle.BundleRefused) as refused:
        strategy_bundle.export_bundle(tmp_path, plan["id"], jobs=None)
    assert refused.value.code == "unsafe_spot_plan"


def test_v11_cannot_bypass_indicator_or_mode_validation(tmp_path, plan):
    plan["entry"] = ["unset", ">", "close"]
    plan["id"] = "mode-dca"
    service = StrategyDraftService(tmp_path)
    snapshot = service.validate(service.create(plan)["revision_id"])
    fields = [row["field"] for row in snapshot["errors"]]
    assert "mode" in fields
    assert any(field.startswith("entry") for field in fields)


def test_malformed_plan_mode_fails_closed(tmp_path, plan):
    plan["mode"] = {"kind": ["grid"]}
    service = StrategyDraftService(tmp_path)
    snapshot = service.validate(service.create(plan)["revision_id"])
    assert any(error["field"] == "mode.kind" for error in snapshot["errors"])


def test_minimal_plan_and_sweep_variants(tmp_path, plan):
    from krellbot.pack import check_document

    plan["execution"] = {"entries": [{"weight_bps": 10000, "order_type": "market", "time_in_force": "ioc"}]}
    assert check_document(plan) == []
    plan["parameters"] = [{"path": "risk.stop.pct", "type": "number", "values": [3, -1]}]
    assert check_document(plan)


def test_cli_marks_plan_inspection_only(capsys, plan):
    from krellbot.cli import _print_dsl_pack

    _print_dsl_pack(plan)
    assert "inspection only" in capsys.readouterr().out.lower()
