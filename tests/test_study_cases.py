"""Only Krellbot simulations are generated. No peer, permission or participant records."""

import csv
import hashlib
import json
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot.predictions.replay import replay
from scripts import competitive_trial, study_cases, study_packet


def rows(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def load(path):
    return json.loads(path.read_bytes())


@pytest.fixture
def cases(tmp_path, monkeypatch):
    monkeypatch.setattr("urllib.request.build_opener", lambda *a, **kw: pytest.fail("provider call"))
    home = tmp_path / "unused"
    monkeypatch.setenv("KRELLBOT_HOME", str(home))
    root = tmp_path / "cases"
    study_cases.main(["prepare", str(root)])
    assert not home.exists()
    return root


def test_private_cases_rebuild_without_approving_peer_results_or_exposing_answers(cases, capsys):
    study_cases.main(["verify", str(cases)])
    assert "0 participants" in capsys.readouterr().out
    assert {p.name for p in (cases / "participant").iterdir()} == {"spot.txt", "event.txt"}
    for name, text in (("spot", competitive_trial.SPOT), ("event", competitive_trial.EVENT)):
        assert (cases / "participant" / f"{name}.txt").read_text() == text + "\n"
    template = rows(cases / "templates/keys.csv")
    assert [r["task"] for r in template] == study_packet.tasks(competitive_trial)
    assert len(template) == 12
    assert all(not r[k] for r in template for k in study_packet.KEYS[2:])
    with pytest.raises(ValueError):
        study_packet.check_keys(cases / "templates", competitive_trial)
    candidates = rows(cases / "moderator/answers.csv")
    assert {r["task"] for r in candidates} == {r["task"] for r in template if "/krellbot/" in r["task"]}
    assert len(candidates) == 6
    assert not list(cases.rglob("P??.json"))
    assert not list(cases.rglob("scores.csv"))
    index = load(cases / "moderator/index.json")
    assert index["protocol"] == competitive_trial.VERSION
    assert len(index["cases"]) == 6
    assert len({r["result_sha256"] for r in candidates}) == 6
    for row in candidates:
        assert not row["checked"] and not row["lawful"]
        entry = index["cases"][row["task"]]
        folder = cases / "moderator" / entry["folder"]
        assert entry["sha256"]["result.json"] == row["result_sha256"]
        assert {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in folder.iterdir()} == entry["sha256"]
    for path in cases.rglob("*"):
        if path.is_file():
            assert str(cases).encode() not in path.read_bytes()


def test_spot_cases_use_different_hourly_crossings_next_open_buys_and_later_gap_stops(cases):
    periods, prices, outcomes = set(), set(), set()
    for form in "AB":
        root = cases / "moderator" / f"spot-{form}"
        result = load(root / "result.json")
        trace = result["detail"]["trace"]
        signal = next(r for r in trace if r["target"]["reason"] == "entry")
        (trade,) = result["trades"]
        assert signal["indicators"]["fast_sma"] > signal["indicators"]["slow_sma"]
        assert trade["entry_ts_ms"] == signal["bar_ts"] + 3600000
        assert trade["exit_ts_ms"] > trade["entry_ts_ms"] and trade["exit_kind"] == "stop"
        assert Decimal(trade["exit_price"]) < Decimal(trade["planned_stop"])
        assert Decimal(trade["entry_fee"]) > 0
        periods.add(trade["entry_ts_ms"])
        prices.add(trade["entry_price"])
        outcomes.add(trade["net_pnl"])
        key = next(r for r in rows(cases / "moderator/answers.csv") if r["task"] == f"freqtrade/krellbot/{form}")
        assert trade["entry_fee"] in key["execution"] and trade["planned_stop"] in key["consequence"]
    assert len(periods) == len(prices) == len(outcomes) == 2


@pytest.mark.parametrize("provider,peer,unit", [("kalshi", "bot-for-kalshi", "USD"), ("polymarket", "homerun", "pUSD")])
def test_event_cases_match_exact_replays_and_explain_the_later_book(cases, provider, peer, unit):
    ids, prices, stamps, balances = set(), set(), set(), set()
    for form in "AB":
        root = cases / "moderator" / f"{provider}-{form}"
        recording, pack = load(root / "recording.json"), load(root / "pack.json")
        report = load(root / "result.json")
        strategy = {"pack": pack, "pack_revision": hashlib.sha256((root / "pack.json").read_bytes()).hexdigest()}
        assert replay(recording, strategy) == report
        assert report["source"] == "Fixture" and report["evidence"]["kind"] == "exact"
        assert [e["status"] for e in report["events"]] == ["waiting", "filled"]
        account = report["account"]
        (order,) = account["orders"]
        (position,) = account["positions"]
        ask = recording["observations"][-1]["book"]["yes_asks"][0]
        assert order["intent"] == "buy_yes" and order["filled"] == order["requested"]
        assert Decimal(order["filled"]) <= Decimal(ask["quantity"])
        assert Decimal(ask["price"]) < Decimal(order["limit_price"])
        assert position["status"] == "open" and position["settled_quantity"] == "0"
        assert Decimal(account["funding"]) - Decimal(position["cost_basis"]) - Decimal(account["fees"]) == Decimal(
            account["cash"]
        )
        ids.add(report["market_id"])
        stamps.add(report["first_ms"])
        prices.add(ask["price"])
        balances.add(account["cash"])
        key = next(r for r in rows(cases / "moderator/answers.csv") if r["task"] == f"{peer}/krellbot/{form}")
        assert order["limit_price"] in key["decision"] and ask["quantity"] in key["execution"]
        assert account["cash"] in key["consequence"] and unit in key["consequence"]
    assert len(ids) == len(prices) == len(stamps) == len(balances) == 2


def test_a_second_prepare_or_changed_evidence_never_overwrites_the_package(cases):
    result = cases / "moderator/kalshi-A/result.json"
    result.write_bytes(b"changed")
    for command in ("prepare", "verify"):
        with pytest.raises(SystemExit):
            study_cases.main([command, str(cases)])
        assert result.read_bytes() == b"changed"
    with pytest.raises(SystemExit):
        study_cases.main(["prepare", str(Path(__file__).parent / "private")])


def test_verification_rejects_an_extra_link_to_private_answers(cases, tmp_path):
    copy = tmp_path / "alias.csv"
    copy.hardlink_to(cases / "moderator/answers.csv")
    with pytest.raises(SystemExit):
        study_cases.main(["verify", str(cases)])


def test_native_event_pairs_never_repeat_the_same_values_across_providers(cases):
    reports = [
        load(cases / f"moderator/{provider}-{form}/result.json")
        for provider in ("kalshi", "polymarket")
        for form in "AB"
    ]
    assert len({r["first_ms"] for r in reports}) == 4
    orders = [r["account"]["orders"][0] for r in reports]
    assert len({o["limit_price"] for o in orders}) == 4
    assert len({o["requested"] for o in orders}) == 4
