"""Report carried limits only when wallet and journal agree on the prior arm."""

import json

import pytest

from krellbot import config, run
from tests import test_recurring_spot_orders as paper
from tests.test_managed_schedule_handoff import rearm
from tests.test_scheduled_decisions import read

pytestmark = pytest.mark.usefixtures("fresh_keyring")


@pytest.fixture(autouse=True)
def align_arm(monkeypatch):
    monkeypatch.setattr(run, "_now_seconds", lambda: paper.fixture.NOW_S - 1)


def change_allocation(home, arm_id):
    path = home / "run" / "paper-kraken.json"
    wallet = json.loads(path.read_bytes())
    wallet["installments"][arm_id]["allocated"] = "1"
    path.write_text(json.dumps(wallet), encoding="utf-8")


def test_disputed_budget_is_a_blocker_and_does_not_establish_zero_spending(home, monkeypatch):
    doc = paper.plan(every=1)
    paper.arm(home, doc)
    paper.step(home, monkeypatch, "10")
    (old,) = config.load_config(home).armed
    rearm(home, doc)
    change_allocation(home, old.arm_id)
    row = paper.step(home, monkeypatch, "10", "10")
    assert row["reason"] == "schedule_unknown"
    result = read(home)
    assert result["rows"][-1]["reason"] == "schedule_unknown"
    assert result["rows"][-1]["blocked"]
    assert result["rows"][-1]["allocated"] is None
    assert "wallet" in result["rules"]["schedule_unknown"]


@pytest.mark.parametrize(("prior", "current", "held"), [("60", "100", "60"), ("60", "30", "50")])
def test_stricter_cap_explains_the_hold_without_expanding_or_erasing_the_budget(
    home, monkeypatch, prior, current, held
):
    doc = paper.plan(every=1, cap=prior)
    paper.arm(home, doc)
    paper.step(home, monkeypatch, "10")
    paper.step(home, monkeypatch, "10", "10")
    (old,) = config.load_config(home).armed
    doc["execution"]["budget_schedule"]["cap_quote"] = current
    rearm(home, doc)
    paper.step(home, monkeypatch, "10", "10", "10")
    slot = paper.step(home, monkeypatch, "10", "10", "10", "10")
    assert slot["reason"] == "cap_reached"
    detail = read(home)
    assert len(detail["rows"]) == 2
    assert detail["rows"][-1]["reason"] == "cap_reached"
    assert detail["rows"][-1]["allocated"] == held
    assert detail["rows"][-1]["cap"] == slot["cap"]
    assert detail["rows"][-1]["carried_cap"] == prior
    change_allocation(home, old.arm_id)
    assert not read(home)["rows"]


def test_receipt_cannot_restore_the_larger_cap_while_held(home, monkeypatch):
    from krellbot import journal

    doc = paper.plan(every=1, cap="60")
    paper.arm(home, doc)
    paper.step(home, monkeypatch, "10")
    doc["execution"]["budget_schedule"]["cap_quote"] = "100"
    rearm(home, doc)
    slot = paper.step(home, monkeypatch, "10", "10")
    assert slot["cap"] == "60"
    rows = journal.read_records_lenient(home)
    last = next(row for row in reversed(rows) if row["kind"] == "tick")
    last["detail"]["installment"]["cap"] = "100"
    monkeypatch.setattr(journal, "read_records_lenient", lambda _: rows)
    assert not read(home)["rows"]


@pytest.mark.parametrize("disputed", [True, False])
def test_freeze_preserves_the_hold_and_cannot_report_fake_prior_spending(home, monkeypatch, disputed):
    from krellbot import journal
    from krellbot.application import live_gate

    doc = paper.plan(every=1)
    paper.arm(home, doc)
    paper.step(home, monkeypatch, "10")
    (old,) = config.load_config(home).armed
    rearm(home, doc)
    if disputed:
        change_allocation(home, old.arm_id)
    live_gate.engage_kill(home, reason="hold", now=1)
    slot = paper.step(home, monkeypatch, "10", "10")
    assert slot["reason"] == "frozen"
    row = read(home)["rows"][-1]
    assert row["reason"] == "frozen"
    if disputed:
        assert row["allocated"] is None and row["allocation_unknown"]
    else:
        assert row["allocated"] == "25"
        history = journal.read_records_lenient(home)
        last = next(t for t in reversed(history) if t["kind"] == "tick")
        last["detail"]["installment"]["allocated"] = "24"
        monkeypatch.setattr(journal, "read_records_lenient", lambda _: history)
        assert not read(home)["rows"]
