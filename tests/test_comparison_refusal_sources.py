"""Every hold a paper run or its replay recorded keeps its own code and rule, and no recorded text but a code this
build knows reaches any view of the comparison.

Every candle is synthetic fixture data and every fill a local simulation: none of it is live results or market
performance.
"""

import json
from pathlib import Path

import pytest

from krellbot import config, run
from krellbot.application.paper_replay_compare import (
    CODE_TEXT,
    UNKNOWN_CODE_TEXT,
    ComparisonPage,
    project_replay_compare,
)
from krellbot.venues import kraken
from tests import test_recurring_spot_orders as recurring
from tests.test_paper_vs_replay_attribution import (
    HEADER,
    J10_BARS,
    J10_ROWS,
    _arm_eth,
    _flat_until_entry,
    _journal,
    _long_until_exit,
    _store_dataset,
    _tick_engine,
    _tree,
)
from tests.test_scheduled_decisions import read

pytestmark = pytest.mark.usefixtures("fresh_keyring")

# Venue text an older or damaged record could carry in place of a code, with a string shaped like a key.
VENUE_TEXT = "Venue said: <b>no</b> key sk-live-0123456789abcdef0123456789abcdef"
KEPT = "strategy_file_unreadable"


def _paged(home: Path) -> dict:
    before = _tree(home)
    body = project_replay_compare(home, venue="coinbase", pair="ETH-USD", page=ComparisonPage(0, 25))
    assert _tree(home) == before
    assert body is not None and body["status"] == "compared", body
    return body


def _held(body: dict, index: int) -> list[tuple[str, str, str]]:
    return [(m["source"], m["action"], m["text"]) for m in body["bars"][index]["markers"] if m["kind"] == "refusal"]


@pytest.mark.parametrize(
    ("ticks", "index", "rule", "journaled"),
    [
        # Text where a code belongs, on an entry and on an exit.
        (lambda armed: _flat_until_entry(armed, intent_refused=VENUE_TEXT), 4, "intent_refused", "unknown"),
        (lambda armed: _long_until_exit(armed, intent_refused=VENUE_TEXT), 10, "intent_refused", "unknown"),
        # A code from another version, and a known code in a field that cannot record it.
        (lambda armed: _flat_until_entry(armed, entry_skipped="budget_exhausted"), 4, "entry_skipped", "unknown"),
        (lambda armed: _flat_until_entry(armed, metadata_refusal="cooldown"), 4, "instrument_metadata", "unknown"),
        # A code its field records keeps its own name.
        (
            lambda armed: _flat_until_entry(armed, entry_skipped="minimum_not_met"),
            4,
            "entry_skipped",
            "minimum_not_met",
        ),
        (lambda armed: _flat_until_entry(armed, intent_refused=KEPT), 4, "intent_refused", KEPT),
    ],
    ids=["entry-text", "exit-text", "newer-code", "wrong-field", "known-code", "kept-copy"],
)
def test_a_bar_s_gate_names_only_a_code_its_field_records_on_every_view(
    home: Path, ticks, index: int, rule: str, journaled: str
) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    _journal(home, *ticks(armed))

    paged = _paged(home)
    whole = project_replay_compare(home, venue="coinbase", pair="ETH-USD")

    (unpaged,) = [bar for bar in whole["bars"] if bar["bar_ts"] == J10_BARS[index]]
    for row in (paged["bars"][index], unpaged):
        assert (row["class"], row["side"]) == ("signal_gated", "paper")
        assert (row["gate"]["code"], row["gate"]["journaled"]) == (rule, journaled)
    (marker,) = [m for m in paged["bars"][index]["markers"] if m["kind"] == "refusal"]
    (item,) = paged["comparison"]["refusals"]["items"]
    assert marker["action"] == item["code"] == journaled
    assert marker["text"] == item["text"] == (UNKNOWN_CODE_TEXT if journaled == "unknown" else CODE_TEXT[journaled])
    for body in (paged, whole):
        shown = json.dumps(body)
        assert "sk-live" not in shown and "<b>" not in shown and "budget_exhausted" not in shown


def test_each_bar_the_kept_copy_held_keeps_its_own_hold_after_the_runs_differ(home: Path) -> None:
    """Real ticks: while the strategy file is missing, the copy of the armed rules decides and new buys are held."""
    armed = _arm_eth(home)
    source = Path(armed.pack_path)
    original = source.read_bytes()
    for index in range(len(J10_ROWS)):
        if index == 4:
            source.unlink()
        if index == 6:
            source.write_bytes(original)
        _tick_engine(home, "coinbase", HEADER, J10_ROWS[: index + 1])
    _store_dataset(home, J10_ROWS)

    body = _paged(home)

    rule = CODE_TEXT[KEPT]
    # Bar 4: both read the entry; paper's hold decides the bar.
    assert (body["bars"][4]["class"], body["bars"][4]["reason"]) == ("signal_gated", rule)
    # Bar 5: the replay bought on bar 4, so the positions differ and that decides the bar; paper's hold still reads.
    assert (body["bars"][5]["class"], body["bars"][5]["reason_code"]) == ("decision_differs", "positions_differ")
    assert body["bars"][5]["gate"] is None and body["bars"][5]["reason"] != rule
    assert _held(body, 4) == _held(body, 5) == [("paper", KEPT, rule)]
    items = [(i["index"], i["code"], i["class"]) for i in body["comparison"]["refusals"]["items"]]
    assert items == [(4, KEPT, "signal_gated"), (5, KEPT, "decision_differs")]


def test_a_scheduled_buy_the_kept_copy_held_reads_its_own_rule_not_a_pause(home: Path, monkeypatch) -> None:
    monkeypatch.setattr(run, "_now_seconds", lambda: recurring.fixture.NOW_S - 1)
    recurring.arm(home, recurring.plan(every=1))
    (armed,) = config.load_config(home).armed
    source = Path(armed.pack_path)
    original = source.read_bytes()
    source.unlink()
    recurring.step(home, monkeypatch, "10")
    assert not config.load_config(home).armed[0].entries_paused
    # The comparison reads the armed bytes, so it answers once the file is back.
    source.write_bytes(original)

    schedule = read(home)

    (bar,) = schedule["bars"]
    assert (bar["outcome"], bar["code"], bar["text"]) == ("blocked", KEPT, CODE_TEXT[KEPT])
    assert schedule["codes"] == {KEPT: 1}


def test_a_refused_request_number_names_no_cause_the_record_cannot_show() -> None:
    # Only Kraken's refusal records the code (Coinbase's unauthenticated answer proves nothing about the order), and
    # the request numbers a home sends only rise, so the record cannot say why the venue refused one.
    assert kraken.classify_documented_response({"error": ["EAPI:Invalid nonce"]}) == "invalid_nonce"
    assert CODE_TEXT["invalid_nonce"] == (
        "The venue rejected the request number, so the order was refused. The record does not show why."
    )
