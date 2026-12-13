"""User-visible names should describe behavior even when a pack's stored label is historical."""

import pytest

from krellbot.cli import _print_dsl_pack
from krellbot.packs.mode_packs import load_mode_pack


@pytest.mark.parametrize(
    ("kind", "label"),
    [("dca", "Buy and hold with a stop"), ("grid", "Range entry and exit"), ("rebalance", "Moving average switch")],
)
def test_cli_built_in_names_match_studio_without_relabeling_a_user_fork(kind, label, capsys):
    pack = load_mode_pack(kind)
    before = load_mode_pack(kind)
    _print_dsl_pack(pack)
    displayed = capsys.readouterr().out
    assert displayed.splitlines()[0] == label
    assert "Stored label" in displayed and pack["label"] in displayed
    assert pack == before
    _print_dsl_pack({**pack, "label": "My own rule"})
    assert capsys.readouterr().out.splitlines()[0] == "My own rule"


@pytest.mark.parametrize("execution", [None, 42, {"entries": [], "grid": {}}, {"entries": [], "budget_schedule": {}}])
def test_bad_execution_block_has_no_capability_claim(capsys, execution):
    pack = {**load_mode_pack("dca"), "schema_version": 1.1, "execution": execution}
    _print_dsl_pack(pack)
    displayed = capsys.readouterr().out.lower()
    assert "invalid" in displayed and "cannot run" in displayed
    assert "recurring" not in displayed and "replay" not in displayed


def test_recurring_cli_label_requires_actual_instructions(capsys):
    pack = {
        **load_mode_pack("dca"),
        "schema_version": 1.1,
        "execution": {
            "entries": [{"order_type": "market", "time_in_force": "ioc", "weight_bps": 10000}],
            "budget_schedule": {"every_bars": 3, "installment_quote": "20", "cap_quote": "100"},
        },
    }
    _print_dsl_pack(pack)
    displayed = capsys.readouterr().out.lower()
    assert "recurring paper buys" in displayed and "every 3 bars" in displayed
    assert "20" in displayed and "100" in displayed
    assert "take-profit" not in displayed and "trailing" not in displayed
