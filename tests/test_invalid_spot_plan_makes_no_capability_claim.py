"""A pack summary names what a spot plan can do only when the plan validates."""

import json
from pathlib import Path

import pytest

from krellbot.cli import _print_dsl_pack
from krellbot.pack.lint import check_document
from krellbot.pack.spot_plan import recurring_plan

FIXTURES = Path(__file__).parent / "fixtures"
MARKET = {"order_type": "market", "time_in_force": "ioc", "weight_bps": 10000}
SCHEDULE = {"every_bars": 3, "installment_quote": "20", "cap_quote": "100"}


def _plan(execution):
    pack = json.loads((FIXTURES / "packs/valid.json").read_bytes())
    return {**pack, "schema_version": 1.1, "execution": execution}


@pytest.mark.parametrize(
    "execution",
    [
        None,
        42,
        {"entries": [], "grid": {}},
        # The capability check alone passes these two: it runs after linting.
        {"entries": [MARKET], "budget_schedule": {}},
        {"entries": [{**MARKET, "weight_bps": 4000}, {**MARKET, "weight_bps": 4000}], "budget_schedule": SCHEDULE},
    ],
)
def test_an_invalid_execution_block_is_listed_as_invalid_without_a_capability(capsys, execution):
    pack = _plan(execution)
    assert check_document(pack)
    _print_dsl_pack(pack)
    summary = capsys.readouterr().out
    assert "  Spot execution plan 1.1. Invalid. Check the file with krellbot lint.\n" in summary
    assert "Recurring" not in summary and "Inspection only" not in summary


def test_a_valid_recurring_plan_keeps_its_scheduled_summary(capsys):
    pack = _plan({"entries": [MARKET], "budget_schedule": SCHEDULE})
    assert check_document(pack) == [] and recurring_plan(pack)
    _print_dsl_pack(pack)
    summary = capsys.readouterr().out
    assert "  Spot execution plan 1.1. Recurring paper buys. See Operations for installment receipts.\n" in summary
    assert "Invalid" not in summary
