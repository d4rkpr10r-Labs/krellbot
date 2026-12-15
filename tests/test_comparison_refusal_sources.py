"""Decision blockers remain inspectable when an independent comparison reason wins."""

from pathlib import Path

import pytest

from krellbot import config, run
from krellbot.application.comparison_refusals import RULES
from krellbot.application.paper_replay_compare import ComparisonPage, project_replay_compare
from krellbot.data.instruments import REFUSAL_CODES
from krellbot.venues.base import VENUE_REFUSAL_CODES
from tests import test_recurring_spot_orders as paper
from tests.test_paper_vs_replay_attribution import (
    J10_ROWS,
    _arm_eth,
    _flat_until_entry,
    _journal,
    _store_dataset,
    _tick,
)
from tests.test_scheduled_decisions import read

pytestmark = pytest.mark.usefixtures("fresh_keyring")


def test_pinned_exit_only_hold_is_distinct_from_operator_pause(home, monkeypatch):
    monkeypatch.setattr(run, "_now_seconds", lambda: paper.fixture.NOW_S - 1)
    paper.arm(home, paper.plan(every=1))
    (armed,) = config.load_config(home).armed
    source = Path(armed.pack_path)
    original = source.read_bytes()
    source.unlink()
    slot = paper.step(home, monkeypatch, "10")
    assert slot["reason"] == "paused"
    assert paper.fixture._tick_records(home)[-1]["detail"]["paper_rules"] == "pinned_exits_only"
    assert not config.load_config(home).armed[0].entries_paused
    source.write_bytes(original)
    result = read(home)
    assert result["rows"][0]["reason"] == "pinned_exits_only"
    assert "original" in result["rules"]["pinned_exits_only"]


def test_documented_refusal_codes_have_rules():
    assert (REFUSAL_CODES | VENUE_REFUSAL_CODES) - RULES.keys() == set()


def test_two_consecutive_gates_have_two_markers_even_after_positions_differ(home):
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    _journal(
        home,
        *_flat_until_entry(armed, entries_paused=True, paper_rules="pinned_exits_only"),
        _tick(armed, 5, "entry", entry_skipped="minimum_not_met"),
    )
    body = project_replay_compare(home, venue="coinbase", pair="ETH-USD", page=ComparisonPage(4, 2))
    assert body["bars"][1]["reason_code"] == "positions_differ"
    assert [m["action"] for r in body["bars"] for m in r["markers"] if m["kind"] == "refusal"] == [
        "pinned_exits_only",
        "minimum_not_met",
    ]


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"intent_refused": "invalid_nonce"}, "invalid_nonce"),
        ({"intent_refused": "private venue text"}, "unknown"),
        ({"entries_paused": True, "paper_rules": "unavailable"}, "paper_rules_unavailable"),
        ({"entries_paused": True, "paper_rules": "pinned_exits_only", "kill_switch": True}, "kill_switch"),
        ({"entries_paused": True, "paper_rules": "private operator text"}, "entries_paused"),
    ],
)
def test_paper_gate_inspector_and_marker_agree_without_raw_messages(home, fields, expected):
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    _journal(home, *_flat_until_entry(armed, **fields))
    body = project_replay_compare(home, venue="coinbase", pair="ETH-USD", page=ComparisonPage(4, 1))
    (row,) = body["bars"]
    (marker,) = [m for m in row["markers"] if m["kind"] == "refusal"]
    report = body["comparison"]["refusals"]
    event = next(e for e in report["events"] if e["index"] == 4 and e["source"] == "paper")
    assert marker["action"] == event["code"] == row["gate"]["journaled"] == expected
    assert "private" not in str(body)
    assert report["rules"][expected]


def test_every_inspector_rule_offers_a_specific_follow_up():
    from krellbot.application.scheduled_decisions import _DESCRIPTIONS, _ORDINARY

    for code in _DESCRIPTIONS.keys() - _ORDINARY:
        assert "Check " in _DESCRIPTIONS[code], code
