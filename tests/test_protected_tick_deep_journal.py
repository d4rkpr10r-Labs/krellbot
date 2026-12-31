"""Deeply nested journal evidence cannot interrupt a protected paper tick."""

import json
from decimal import Decimal
from pathlib import Path

import pytest
import test_spot_protections as spot

from tests import test_daily_loss_limit_holds_entries as fixture


def _damage(home):
    path = home / "journal" / "2023-10.jsonl"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(b'{"detail":' + b"[" * 10000 + b"]" * 10000 + b"}\n")
    return path


def _protected(home):
    arm = fixture._arm(home)
    Path(arm.pack_path).write_text(json.dumps(spot.flipping()), encoding="utf-8")


def test_protection_evidence_stays_unknown_until_the_journal_is_readable(home):
    _protected(home)
    path = _damage(home)
    original = path.read_bytes()
    paper = fixture._Paper(home)
    assert paper.tick("10", "12", at=fixture.T0) == 0
    detail = fixture._bar_record(home, 1)
    assert detail["protections"]["reason"] == spot.UNREADABLE
    assert detail["intent_refused"] == spot.UNREADABLE
    assert Decimal(detail["entry_qty"]) == 0
    assert path.read_bytes() == original

    path.write_bytes(b"{}\n")
    assert paper.tick("10", "12", "12", at=fixture.T0 + 3600) == 0
    assert Decimal(fixture._bar_record(home, 2)["entry_qty"]) > 0


@pytest.mark.parametrize("close", ["8", "12"], ids=["exit", "repair"])
def test_deep_journal_does_not_prevent_an_exit_or_stop_repair(home, close):
    _protected(home)
    assert fixture._Paper(home).tick("10", "12", at=fixture.T0) == 0
    bought = Decimal(fixture._bar_record(home, 1)["entry_qty"])
    assert bought > 0
    if close == "12":
        wallet = home / "run" / "paper-kraken.json"
        state = json.loads(wallet.read_bytes())
        assert state["open_orders"]
        state["open_orders"] = []
        wallet.write_text(json.dumps(state), encoding="utf-8")
    _damage(home)
    paper = fixture._Paper(home)
    assert paper.tick("10", "12", close, at=fixture.T0 + 3600) == 0
    detail = fixture._bar_record(home, 2)
    assert detail["protections"]["reason"] == spot.UNREADABLE
    if close == "8":
        assert Decimal(detail["exit_qty"]) == bought
        assert not paper.open_orders()
    else:
        (stop,) = paper.open_orders()
        assert Decimal(stop["qty"]) == bought


@pytest.mark.parametrize("loss_limit", [False, True])
def test_scheduled_tick_continues_to_later_venue_with_deep_evidence(home, fresh_keyring, monkeypatch, loss_limit):
    from krellbot import run
    from krellbot.application import global_loss, live_gate
    from tests import test_public_paper_market_failure_never_stops_other_venues as markets

    markets.mocked(monkeypatch)
    markets._at(monkeypatch, markets.T1)
    venue = "hollaex"
    pack = spot.valid(venue, markets.PAIRS[venue])
    pack["venue_registry_version"] = 2
    pack["entry"] = ["close", ">", "sma2"]
    pack["exit"] = ["close", "<", "sma2"]
    pack["risk"] = {
        "max_account_pct": 25,
        "stop": {"type": "pct", "pct": 5},
        "protections": {"version": 1, "cooldown": {"lock_bars": 2}},
    }
    path = home / "protected.json"
    path.write_text(json.dumps(pack), encoding="utf-8")
    assert run.arm_pack(path, venue=venue, mode="paper", paper_balance=Decimal(1000), home=home) == 0
    markets._arm(home, "kraken")
    assert markets._tick() == 0
    for name in (venue, "kraken"):
        assert markets._sides(home, name) == ["buy"]

    _damage(home)
    markets._at(monkeypatch, markets.LATER)
    if loss_limit:
        live_gate.check_paper_loss(home, update={"revision": 0, "limits": {"USD": "100"}, "max_age_seconds": 120})
    assert global_loss.enabled(home) is loss_limit
    assert markets._tick() == 0
    for name in (venue, "kraken"):
        assert markets._sides(home, name) == ["buy", "sell"]
    assert any(r.get("protections", {}).get("reason") == spot.UNREADABLE for r in markets._ticks(home, venue))
