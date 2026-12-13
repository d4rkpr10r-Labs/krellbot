"""Read exact rule names across the comparison, including bars outside a visible page."""

import pytest

from krellbot.application.paper_replay_compare import ComparisonPage, project_replay_compare
from tests.test_paper_vs_replay_attribution import (
    J10_BARS,
    J10_ROWS,
    _arm_eth,
    _flat_until_entry,
    _journal,
    _long_until_exit,
    _store_dataset,
    _tree,
)

pytestmark = pytest.mark.usefixtures("fresh_keyring")


def report(home):
    before = _tree(home)
    body = project_replay_compare(home, venue="coinbase", pair="ETH-USD", page=ComparisonPage(0, 1))
    assert before == _tree(home)
    assert len(body["bars"]) == 1
    return body["comparison"]["refusals"]


@pytest.mark.parametrize(
    ("field", "value", "code", "hint"),
    [
        ("kill_switch", True, "kill_switch", "kill switch"),
        ("entries_paused", True, "entries_paused", "paused"),
        ("entries_blocked", True, "entries_blocked", "license"),
        ("intent_refused", "daily_loss_limit", "daily_loss_limit", "loss limit"),
        ("intent_refused", "loss_limit_unavailable", "loss_limit_unavailable", "unavailable"),
        ("intent_refused", "ownership_ambiguous", "ownership_ambiguous", "holdings"),
        ("intent_refused", "store_full", "store_full", "storage"),
        ("metadata_refusal", "metadata_stale", "metadata_stale", "stale"),
        ("entry_skipped", "minimum_not_met", "minimum_not_met", "minimum"),
        ("entry_skipped", "insufficient_cash", "insufficient_cash", "cash"),
        ("intent_refused", "unrecognized diagnostic text", "unknown", "unknown"),
        ("exits_held_by", ["held"], "exits_held_by", "sale"),
        ("exits_pending", ["pending"], "exits_pending", "earlier exit"),
    ],
)
def test_gate_rule_and_global_bar_identity(home, field, value, code, hint):
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    exiting = field.startswith("exits_")
    setup = _long_until_exit if exiting else _flat_until_entry
    _journal(home, *setup(armed, **{field: value}))
    records = report(home)
    index = 10 if exiting else 4
    event = next(row for row in records["events"] if row["source"] == "paper")
    assert event == {
        "index": index,
        "bar_ts": J10_BARS[index],
        "source": "paper",
        "signal": "exit" if exiting else "entry",
        "code": code,
    }
    assert hint in records["rules"][code].lower()
    assert "unrecognized diagnostic text" not in str(records)


def test_an_unexplained_absence_of_a_fill_is_not_a_refusal(home):
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    _journal(home, *_flat_until_entry(armed))
    assert report(home)["events"] == []


def test_paper_and_replay_can_both_be_blocked_on_the_same_bar():
    from krellbot.application.comparison_refusals import collect
    from krellbot.application.paper_replay_compare import _entry_gate, _exit_gate, _PaperBar, _ReplayBar

    paper = _PaperBar("entry", {"reconcile_blocked": True}, position="flat", action="none")
    answer = {"events": [], "rules": {}}
    for i, replay in enumerate(
        (
            _ReplayBar("entry", "flat", None, held_by="stop_bar"),
            _ReplayBar("entry", "flat", None, action="entry_not_funded"),
        )
    ):
        collect(
            answer, index=i, stamp=i * 3600000, paper=paper, replay=replay, entry_gate=_entry_gate, exit_gate=_exit_gate
        )
    assert [e["code"] for e in answer["events"]] == [
        "reconcile_blocked",
        "stop_bar",
        "reconcile_blocked",
        "entry_not_funded",
    ]
    assert "reconciliation" in answer["rules"]["reconcile_blocked"]
    assert "stop" in answer["rules"]["stop_bar"] and "cash" in answer["rules"]["entry_not_funded"]
