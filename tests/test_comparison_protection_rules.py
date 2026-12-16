"""The same lock must tell the same story on paper and in a replay."""

import pytest

from krellbot.application import comparison_markers
from krellbot.application import paper_replay_compare as compare
from krellbot.application.comparison_refusals import collect
from tests import test_daily_loss_limit_holds_entries as fixture
from tests.test_spot_protections import RULES, pack


def _refusals(paper, replay):
    report = {"events": [], "rules": {}}
    collect(
        report,
        index=4,
        stamp=4 * fixture.H,
        paper=paper,
        replay=replay,
        entry_gate=compare._entry_gate,
        exit_gate=compare._exit_gate,
    )
    return report


@pytest.mark.parametrize("name", sorted(RULES))
def test_engine_holds_have_explicit_rules_on_both_lanes(name):
    bars = fixture._bars("10", "12", "12", "5", "12", "10", "12", "12")
    replay = compare._replay(pack(**{name: RULES[name]}), bars, 0, starting_cash=fixture.STARTING_CASH, fee_bps=40)
    held = replay[4 * fixture.H]
    assert held.held_by == name
    paper = compare._PaperBar("entry", {"intent_refused": name}, position="flat", action="none")
    report = _refusals(paper, held)
    assert [(r["source"], r["code"]) for r in report["events"]] == [("paper", name), ("replay", name)]
    assert len(report["rules"][name]) > 25
    row = compare._classify(4 * fixture.H, paper, held, tf_ms=fixture.H)
    assert row["gate"]["code"] == name and row["gate"]["text"] == report["rules"][name]
    assert row["class"] == "match"
    row["paper"]["modeled_px"] = None
    comparison_markers.attach_markers([row], {4 * fixture.H: row}, {4 * fixture.H: [{}]})
    assert {m["source"] for m in row["markers"] if m["kind"] == "refusal" and m["action"] == name} == {
        "paper",
        "replay",
    }
    paper.action = "entered"
    row = compare._classify(4 * fixture.H, paper, held, tf_ms=fixture.H)
    assert row["gate"]["code"] == name and row["side"] == "replay"
    assert row["gate"]["text"] == report["rules"][name]
    assert replay[6 * fixture.H].held_by is None


@pytest.mark.parametrize("name", ["protection_unavailable", "same_bar_stop"])
def test_additional_paper_protection_holds_are_known(name):
    paper = compare._PaperBar("entry", {"intent_refused": name}, position="flat", action="none")
    report = _refusals(paper, None)
    assert report["events"][0]["code"] == name
    assert len(report["rules"][name]) > 25


def test_real_protected_tick_replay_agreement_and_rule_detail_are_visible(home):
    import hashlib
    import json
    from pathlib import Path

    from krellbot import config
    from krellbot.data.cache import write_cache
    from tests.test_paper_vs_replay_attribution import _tree

    rules = {"cooldown": RULES["cooldown"]}
    armed = fixture._arm(home)
    pack_path = Path(armed.pack_path)
    pack_path.write_text(json.dumps(pack(**rules)), encoding="utf-8")
    armed.pack_sha256 = hashlib.sha256(pack_path.read_bytes()).hexdigest()
    config.save_config(home, config.Config(armed=[armed]))
    closes = ("10", "12", "12", "5", "12", "10", "12", "12")
    write_cache(home, "kraken", fixture.PAIR, "1h", fixture._bars(*closes))
    for i in range(1, len(closes)):
        paper = fixture._Paper(home)
        paper.tick(*closes[: i + 1], at=fixture.T0 + i * 3600)
    before = _tree(home)
    body = compare.project_replay_compare(home, venue="kraken", pair=fixture.PAIR, page=compare.ComparisonPage(0, 8))
    assert before == _tree(home)
    assert body["status"] == "compared"
    record = next(row for row in body["bars"] if row["bar_ts"] == 4 * fixture.H)
    assert record["attribution"]["gate"] == record["attribution"]["decision"] == "same"
    assert record["class"] == "match"
    assert record["replay"]["held_by"] == "cooldown"
    assert "2" in body["comparison"]["refusals"]["rules"]["cooldown"]
    assert "protection" in next(x for x in body["model_differences"] if x["id"] == "entry_gates")["backtest"]
    assert {m["source"] for m in record["markers"] if m["kind"] == "refusal" and m["action"] == "cooldown"} == {
        "paper",
        "replay",
    }
