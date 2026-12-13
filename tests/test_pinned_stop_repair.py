"""Repair from the entry record while active rules cannot be trusted."""

import json
from decimal import Decimal

import pytest

from krellbot.application import live_gate
from tests.test_paper_plan_examples import examples, paper
from tests.test_pinned_paper_exits import paths, step

pytestmark = pytest.mark.usefixtures("fresh_keyring")


@pytest.mark.parametrize("change", ["removed", "different_stop"])
def test_frozen_missing_stop_and_source_use_the_entry_record_before_timed_exit(home, monkeypatch, change):
    doc = examples()["timed"]
    paper.arm(home, doc)
    wallet = step(home, monkeypatch, "9")
    original = wallet["open_orders"][0]
    wallet["open_orders"] = []
    (home / "run" / "paper-kraken.json").write_text(json.dumps(wallet), encoding="utf-8")
    source, _ = paths(home)
    if change == "removed":
        source.unlink()
    else:
        doc["risk"]["stop"]["pct"] = 1
        source.write_text(json.dumps(doc), encoding="utf-8")
    live_gate.engage_kill(home, reason="hold", now=1)
    repaired = step(home, monkeypatch, "9", "9.9")
    detail = paper.fixture._tick_records(home)[-1]["detail"]
    (resting,) = repaired["open_orders"]
    assert Decimal(resting["stop_price"]) == Decimal(original["stop_price"])
    assert Decimal(resting["qty"]) == Decimal(wallet["balances"]["SUI"])
    assert detail["paper_rules"] == "pinned_exits_only"
    assert detail["stop_price_unavailable"] is True and not detail["ensure_stop_failed"]
    assert len(repaired["recent_fills"]) == 1
    closed = step(home, monkeypatch, "9", *(["9.9"] * 6))
    assert paper.fixture._tick_records(home)[-1]["detail"]["installment"]["reason"] == "time_exit"
    assert not closed["open_orders"] and not Decimal(closed["balances"]["SUI"])
    assert [row["side"] for row in closed["recent_fills"]] == ["buy", "sell"]
    assert live_gate.freeze_state(home).engaged
