"""A stopped or frozen position still needs the arm's original exit rules."""

import json
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import cli, config, run
from krellbot.application import live_gate
from krellbot.application.paper import PaperService
from tests.test_paper_plan_examples import examples, paper

pytestmark = pytest.mark.usefixtures("fresh_keyring")


def step(home, monkeypatch, *closes):
    f = paper.fixture
    csv = f._cache(home, "kraken", "SUIUSD", "10", *closes)
    f._real_tick(home, "kraken", csv, monkeypatch, now=f.NOW_S + (len(closes) - 1) * 3600)
    return f._wallet(home, "kraken")


def paths(home):
    (active,) = config.load_config(home).armed
    source = Path(active.pack_path)
    pinned = home / "run" / "managed-exits" / (active.pack_sha256 + ".json")
    assert pinned.read_bytes() == source.read_bytes()
    return source, pinned


@pytest.mark.parametrize("change", ["remove", "alter"])
def test_frozen_scheduled_exit_after_source_replacement(home, monkeypatch, change):
    doc = examples()["timed"]
    paper.arm(home, doc)
    wallet = step(home, monkeypatch, "9")
    assert Decimal(wallet["balances"]["SUI"]) > 0
    source, _ = paths(home)
    live_gate.engage_kill(home, reason="held", now=2)
    if change == "remove":
        source.unlink()
    else:
        doc["execution"]["time_exit_bars"] = 20
        source.write_text(json.dumps(doc), encoding="utf-8")
    for n in range(2, 8):
        wallet = step(home, monkeypatch, *(["9"] * n))
    assert Decimal(wallet["balances"]["SUI"]) == 0
    assert not wallet["open_orders"]
    assert [f["side"] for f in wallet["recent_fills"]] == ["buy", "sell"]
    assert live_gate.freeze_state(home).engaged


def test_mismatched_pack_cannot_spend_or_retain_an_installment(home, monkeypatch):
    doc = examples()["recurring"]
    paper.arm(home, doc)
    source, pinned = paths(home)
    original = source.read_bytes()
    doc["execution"]["budget_schedule"]["installment_quote"] = "30"
    source.write_text(json.dumps(doc), encoding="utf-8")
    wallet = step(home, monkeypatch, "10")
    assert not wallet["recent_fills"] and not wallet["open_orders"]
    receipt = paper.fixture._tick_records(home)[-1]["detail"]
    assert receipt["entries_paused"] and receipt["paper_rules"] == "pinned_exits_only"
    assert pinned.read_bytes() == original
    assert not config.load_config(home).armed[0].entries_paused
    source.write_bytes(original)
    wallet = step(home, monkeypatch, "10", "10")
    assert [f["side"] for f in wallet["recent_fills"]] == ["buy"]


def test_stop_after_missing_source_uses_only_verified_manager_bytes(home, monkeypatch):
    doc = examples()["timed"]
    paper.arm(home, doc)
    step(home, monkeypatch, "9")
    source, pinned = paths(home)
    original = source.read_bytes()
    source.unlink()
    assert PaperService(home).disarm(**paper.MARKET).ok
    doc["execution"]["time_exit_bars"] = 1
    pinned.write_text(json.dumps(doc), encoding="utf-8")
    held = step(home, monkeypatch, "9", "9")
    assert len(held["recent_fills"]) == 1
    assert paper.fixture._tick_records(home)[-1]["detail"]["paper_rules"] == "unavailable"
    pinned.write_bytes(original)
    for n in range(3, 8):
        wallet = step(home, monkeypatch, *(["9"] * n))
    assert [f["side"] for f in wallet["recent_fills"]] == ["buy", "sell"]
    assert not config.tick_records(home)


def test_replace_while_sizing_refuses_entry_at_dispatch(home, monkeypatch):
    paper.arm(home, examples()["recurring"])
    source, _ = paths(home)
    dispatch = run._dispatch_place

    def race(**kwargs):
        if kwargs.get("entry_arm") is not None:
            source.unlink()
        return dispatch(**kwargs)

    monkeypatch.setattr(run, "_dispatch_place", race)
    wallet = step(home, monkeypatch, "10")
    assert not wallet["recent_fills"] and not wallet["open_orders"]


@pytest.mark.parametrize("action", ["close", "tick"])
def test_public_candle_read_uses_the_pinned_timeframe(home, monkeypatch, action):
    doc = examples()["timed"]
    paper.arm(home, doc)
    step(home, monkeypatch, "9")
    source, _ = paths(home)
    doc["timeframe"] = "4h"
    source.write_text(json.dumps(doc), encoding="utf-8")
    live_gate.engage_kill(home, reason="held", now=2)
    calls = []

    def fetch(venue, pair, tf, transport, **options):
        calls.append(tf)
        return [paper.fixture._bar(i, "9") for i in range(3)]

    monkeypatch.setattr(cli, "_default_fetch", fetch)
    monkeypatch.setattr(cli, "_default_transport", paper.fixture._FailingTransport)
    monkeypatch.setattr(run, "_now_seconds", lambda: paper.fixture.NOW_S + 3600)
    if action == "close":
        result = run.close_position(home=home, **paper.MARKET, confirmation="SUIUSD")
        assert result.ok
        assert Decimal(paper.fixture._wallet(home, "kraken")["balances"]["SUI"]) == 0
    else:
        assert (
            cli._tick_one_venue(home, "kraken", offline=None, fetch=fetch, transport=paper.fixture._FailingTransport())
            == 0
        )
    assert calls and set(calls) == {"1h"}


@pytest.mark.parametrize("stage", ["lint", "commit"])
def test_an_arm_cannot_substitute_another_document_during_validation(home, monkeypatch, stage):
    source = home / "source.json"
    doc = examples()["timed"]
    source.write_text(json.dumps(doc), encoding="utf-8")
    victim, method = (run.kb_pack_lint, "check_document") if stage == "lint" else (config, "save_config")
    original = getattr(victim, method)

    def race(*args, **kwargs):
        doc["execution"]["time_exit_bars"] = 99
        source.write_text(json.dumps(doc), encoding="utf-8")
        return original(*args, **kwargs)

    monkeypatch.setattr(victim, method, race)
    rc = run.arm_pack(source, venue="kraken", mode="paper", paper_balance=Decimal(1000), home=home)
    assert rc != 0 and not config.load_config(home).armed


@pytest.mark.parametrize("retained, message", [(True, "verified exit rules"), (False, "exit rules unavailable")])
def test_operations_summary_explains_the_entry_hold(home, monkeypatch, retained, message):
    from krellbot.journal import summarize_record

    paper.arm(home, examples()["recurring"])
    source, pinned = paths(home)
    source.unlink()
    if not retained:
        pinned.unlink()
    step(home, monkeypatch, "10")
    summary = summarize_record(paper.fixture._tick_records(home)[-1])
    assert message in summary and "new buys held" in summary
    assert str(home) not in summary
