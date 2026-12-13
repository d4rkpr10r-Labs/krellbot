"""Exercise the actual versioned examples shipped in the workstation, without a venue."""

import json
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot.application.strategy import StrategyDraftService
from krellbot.backtest.receipt import pack_sha256
from krellbot.pack.lint import check_document
from tests import test_basket as basket
from tests import test_grid_replay as grid
from tests import test_margin_replay as margin
from tests import test_recurring_spot_orders as paper

pytestmark = pytest.mark.usefixtures("fresh_keyring")
PLANS = Path(__file__).resolve().parents[1] / "frontend/src/features/strategies/paperPlanExamples.json"
SCHEDULED = {"recurring", "scaled", "timed"}
MANUAL = {"grid", "depth", "basket", "short", "perpetualLong", "perpetualShort"}


def examples():
    return json.loads(PLANS.read_bytes())


def test_every_example_is_a_complete_unsaved_plan_with_the_correct_validation_route(home):
    drafts = StrategyDraftService(home)
    plans = examples()
    assert set(plans) == SCHEDULED | MANUAL
    for key, plan in plans.items():
        assert plan["schema_version"] == 1.1 and check_document(plan) == []
        assert plan["author"] == "krellbot" and plan["origin"].startswith("Shipped starter example.")
        saved = drafts.create(plan)
        assert saved["state"] == "draft" and not saved["runnable"]
        revision = saved["revision_id"]
        assert revision == pack_sha256(plan)
        validated = drafts.validate(revision)
        assert validated["state"] == "validated" and validated["runnable"] is (key in SCHEDULED)
        assert validated["pack"] == plan
    assert not (home / "config.json").exists()
    assert not (home / "run" / "forward-v1").exists()


@pytest.mark.parametrize(
    ("key", "prices", "expected"),
    [
        ("recurring", ["10"] * 4, ["filled", "filled", "filled", "cap_reached"]),
        ("scaled", ["10", "10", "10.6", "11.3"], ["filled", "filled", "take_profit", "take_profit"]),
        ("timed", ["11"] * 3, ["limit_waiting", "limit_waiting", "limit_expired"]),
        ("timed", ["9"] * 7, ["filled", "not_due", "not_due", "not_due", "not_due", "filled", "time_exit"]),
    ],
)
def test_scheduled_examples_through_the_real_paper_dispatch(home, monkeypatch, key, prices, expected):
    paper.arm(home, examples()[key])
    slots = [paper.step(home, monkeypatch, *prices[:n]) for n in range(1, len(prices) + 1)]
    assert [s["reason"] for s in slots] == expected
    wallet = paper.fixture._wallet(home, "kraken")
    if key == "recurring":
        assert [s["allocated"] for s in slots] == ["25", "50", "60", "60"]
        (stop,) = wallet["open_orders"]
        assert Decimal(stop["qty"]) == Decimal(wallet["balances"]["SUI"])
    elif key == "scaled":
        assert [s["budget"] for s in slots[:2]] == ["40", "60"]
        assert [row["side"] for row in wallet["recent_fills"]] == ["buy", "buy", "sell", "sell"]
    else:
        assert not wallet["open_orders"]
        assert len(wallet["recent_fills"]) == (0 if expected[-1] == "limit_expired" else 3)


@pytest.mark.parametrize("key", sorted(MANUAL))
def test_each_manual_example_accepts_its_recording_and_can_open_a_position(key):
    document = examples()[key]
    if key == "basket":
        result = basket.run(document, basket.recording())
        assert result["within_tolerance"]
        assert {row["symbol"] for row in result["fills"]} == {"BTC", "ETH"}
    elif key in {"depth", "grid"}:
        tape = grid.recording()
        if key == "depth":
            for bar in tape["frames"]:
                bar["book"] = {"observed_at_ms": bar["ts_ms"] + 3600000, "asks": [], "bids": []}
            tape["frames"][3]["book"]["asks"] = [["8", "5"]]
        result = grid.simulate(document, tape)
        assert result["model"]["id"] == ("depth_constrained" if key == "depth" else "grid_cross")
        assert result["fills"][0]["side"] == "buy"
    else:
        product = "spot_margin_short" if key == "short" else "linear_perpetual"
        result = margin.replay(document, margin.tape(product))
        assert result["product"] == product and result["funding"]
        assert result["side"] == ("long" if key == "perpetualLong" else "short")
    assert result["sha256"]["pack"] == pack_sha256(document)
