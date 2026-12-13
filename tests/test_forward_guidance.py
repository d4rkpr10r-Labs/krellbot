"""Validated routes and legacy teaching packs must communicate their own capabilities."""

from pathlib import Path

import pytest

from krellbot import cli
from krellbot.application.strategy import DraftNotRunnable, StrategyDraftService
from krellbot.pack.lint import check
from tests.test_basket import basket
from tests.test_grid_replay import pack as grid
from tests.test_margin_replay import pack as margin
from tests.test_recurring_spot_orders import plan


@pytest.mark.parametrize("factory", [grid, basket, margin])
def test_forward_plan_names_both_workflows_without_scheduled_authority(factory, home, capsys):
    pack = factory()
    drafts = StrategyDraftService(home)
    revision = drafts.create(pack)["revision_id"]
    assert not drafts.validate(revision)["runnable"]
    with pytest.raises(DraftNotRunnable, match="Strategies"):
        drafts.pack_for_arm(revision)
    message = check(pack)[0]["message"]
    assert "1.1" in message and "single-order" in message
    assert "Strategies" in message and "supports inspection only" not in message
    cli._print_dsl_pack(pack)
    text = capsys.readouterr().out
    assert "replay" in text and "Forward paper account" in text
    assert "each" in text and "observation" in text
    assert "Recurring paper buys" not in text


def test_summary_avoids_sending_scheduled_or_unsupported_plans_to_forward(home, capsys):
    scheduled = plan()
    cli._print_dsl_pack(scheduled)
    text = capsys.readouterr().out
    assert "Recurring paper buys" in text and "Forward paper account" not in text
    scheduled["execution"].pop("budget_schedule")
    cli._print_dsl_pack(scheduled)
    text = capsys.readouterr().out
    assert "Inspection only" in text and "Forward paper account" not in text


def test_each_workflow_guide_links_to_current_forward_instructions():
    docs = Path(__file__).resolve().parents[1] / "docs"
    for guide in (
        "paper",
        "trading-modes",
        "pack-format",
        "grid-replay",
        "margin-replay",
        "basket-replay",
        "maker-replay",
    ):
        assert "(forward-paper.md" in (docs / (guide + ".md")).read_text(encoding="utf-8")
    rows = (docs / "trading-modes.md").read_text(encoding="utf-8").splitlines()
    for key in ("execution.grid", "execution.basket", "execution.margin"):
        row = next(line for line in rows if line.startswith("|") and key in line)
        assert "forward paper" in row.lower() and "replay" in row.lower()
