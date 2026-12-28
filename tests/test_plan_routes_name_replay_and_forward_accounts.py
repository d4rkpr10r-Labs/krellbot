"""A grid, basket or margin plan runs two ways: a replay or a forward paper account. The words say so."""

import re
from pathlib import Path

import pytest

from krellbot.application.strategy import DraftNotRunnable, StrategyDraftService
from krellbot.pack.formats import PLAN_ARM_REFUSAL
from krellbot.pack.lint import check
from tests.test_basket_replay import basket
from tests.test_grid_replay import pack as grid
from tests.test_margin_replay import plan as margin
from tests.test_recurring_spot_orders import plan as scheduled

DOCS = Path(__file__).resolve().parents[1] / "docs"


def _doc(name):
    return (DOCS / name).read_text(encoding="utf-8")


def _anchors(name):
    headings = re.findall(r"^#+ (.+)$", _doc(name), flags=re.MULTILINE)
    return {re.sub(r"[^a-z0-9 -]", "", heading.lower()).replace(" ", "-") for heading in headings}


@pytest.mark.parametrize("factory", [grid, basket, margin], ids=["grid", "basket", "margin"])
def test_the_single_order_refusal_points_a_validated_plan_to_replay_or_a_forward_account(factory, home):
    plan = factory()
    assert check(plan) == [{"field": "execution", "message": PLAN_ARM_REFUSAL}]
    drafts = StrategyDraftService(home)
    revision = drafts.validate(drafts.create(plan)["revision_id"])["revision_id"]
    with pytest.raises(DraftNotRunnable) as refused:
        drafts.pack_for_arm(revision)
    message = refused.value.reason
    assert "spot plan 1.1" in message and "Validate it in Strategies" in message
    assert "a grid, basket or margin plan runs in a replay or a forward paper account" in message
    assert "supports inspection only" not in message


def test_the_refusal_still_names_scheduled_plans_and_inspection_only_plans():
    assert check(scheduled())[0]["message"] == PLAN_ARM_REFUSAL
    assert "a supported scheduled plan opens in Run" in PLAN_ARM_REFUSAL
    assert PLAN_ARM_REFUSAL.endswith("Any other plan is for inspection only.")


def test_the_guides_offer_both_ways_and_the_maker_pair_in_run():
    modes = _doc("trading-modes.md")
    assert "A\nreplay runs one recording from start to finish." in modes
    assert "Nothing steps it for you, even while it closes" in modes
    grid_section = modes.split('### Grid (`kind: "grid"`)', 1)[1].split("###", 1)[0]
    assert "(forward-paper.md)" in grid_section
    paper = _doc("paper.md")
    assert "## Paper accounts outside Run" in paper
    for guide, text in (("trading-modes.md", modes), ("paper.md", paper), ("backtest.md", _doc("backtest.md"))):
        assert "(forward-paper.md#maker-accounts)" in text, guide
        assert "Forward quotes" not in text, guide
    assert "(maker-replay.md)" in modes and "(maker-replay.md)" in paper
    assert "Step on the newest book" in modes and "Step on the newest book" in paper


def test_the_new_guide_links_land_on_headings_that_exist():
    assert "maker-accounts" in _anchors("forward-paper.md")
    assert "paper-exposure-by-capital-pool" in _anchors("paper.md")
