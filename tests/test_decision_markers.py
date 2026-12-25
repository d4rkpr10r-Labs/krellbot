"""Decision markers sit on the bar their event is recorded on and link back to the input bar and rule.

Every candle is synthetic fixture data and every fill a local simulation: none of it is live results or
market performance.
"""

import json
from pathlib import Path

import pytest

from krellbot import journal
from krellbot.application.paper_replay_compare import project_replay_compare
from krellbot.storage import paper_tick_evidence
from tests.test_comparison_attribution import _read
from tests.test_paper_vs_replay_attribution import (
    J10_BARS,
    J10_ROWS,
    J10_SIGNALS,
    _arm_eth,
    _eth_engine_run,
    _flat_until_entry,
    _journal,
    _store_dataset,
    _tick,
)

pytestmark = pytest.mark.usefixtures("fresh_keyring")


def _markers(body: dict, index: int, side: str, kind: str) -> list[dict]:
    row = next(item for item in body["bars"] if item["bar_ts"] == J10_BARS[index])
    return [event for event in row["markers"] if event["source"] == side and event["kind"] == kind]


def test_a_gap_open_stop_links_its_fill_to_the_crossing_bar_and_the_raise_that_set_its_trigger(home: Path) -> None:
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    body = _read(home)
    (raised,) = _markers(body, 9, "paper", "stop_change")
    assert raised["to"] == "3403.11" and 0 < float(raised["from"]) < 3403.11
    assert (raised["rule"], raised["input_index"]) == ("stop", 9)
    (fired,) = _markers(body, 10, "paper", "fill")
    assert (fired["action"], fired["rule"], fired["price"], fired["trigger"]) == ("stop", "stop", "3059.98", "3403.11")
    # Accounted on bar 10's tick, crossed by bar 10's candle, set by bar 9's raise.
    assert (fired["input_index"], fired["crossed_index"], fired["stop_set_index"]) == (10, 10, 9)
    assert fired["trigger_bar_ts"] == J10_BARS[10]
    # The candle opened below the trigger: the stop price was never the fill price.
    assert body["bars"][10]["input"]["open"] == "3061.52"
    (signal,) = _markers(body, 4, "paper", "signal")
    (intent,) = _markers(body, 4, "paper", "intent")
    assert signal["action"] == intent["action"] == "entry" == signal["rule"]
    # A repeated entry signal while long is a signal without an order.
    assert _markers(body, 6, "paper", "signal") and not _markers(body, 6, "paper", "intent")
    # The journal keeps its bytes: the raise lives only in the local evidence file.
    assert all("stop_change" not in record.get("detail", {}) for record in journal.read_records_lenient(home))


def test_a_replay_fill_sits_on_its_execution_bar_and_links_to_its_decision_on_an_earlier_page(home: Path) -> None:
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    one = _read(home, 5, 1)
    (buy,) = _markers(one, 5, "replay", "fill")
    assert (buy["action"], buy["input_index"], buy["price"]) == ("entry", 4, "3051.5650200")
    assert not _markers(_read(home), 4, "replay", "fill")
    # The backtest's stop fills first on bar 11, answering bar 10's queued exit. It kept the stop its bar-4 entry set.
    (stopped,) = _markers(_read(home, 11, 1), 11, "replay", "fill")
    assert (stopped["action"], stopped["input_index"], stopped["crossed_index"]) == ("stop", 10, 11)
    assert stopped["stop_set_index"] == 4


def test_a_daily_loss_hold_reads_as_a_refusal_with_its_rule_and_no_paper_order(home: Path) -> None:
    arm = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    _journal(home, *_flat_until_entry(arm, intent_refused="daily_loss_limit"))
    body = _read(home)
    (refusal,) = _markers(body, 4, "paper", "refusal")
    assert (refusal["action"], refusal["rule"], refusal["input_index"]) == ("daily_loss_limit", "daily_loss", 4)
    assert refusal["text"] == "The daily loss limit held new entries."
    assert body["bars"][4]["gate"]["code"] == refusal["rule"]
    assert _markers(body, 4, "paper", "signal")
    assert not _markers(body, 4, "paper", "intent") and not _markers(body, 4, "paper", "fill")
    assert _markers(body, 4, "replay", "intent")


def test_a_paper_refusal_is_marked_even_when_the_two_runs_hold_different_positions(home: Path) -> None:
    """The backtest bought on bar 4 and paper did not, so bar 5 reads positions differ. Paper's hold stays visible."""
    arm = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    held = {"intent_refused": "daily_loss_limit"}
    _journal(home, *_flat_until_entry(arm, **held), _tick(arm, 5, J10_SIGNALS[5], **held))
    body = _read(home)
    assert body["bars"][5]["class"] == "decision_differs" and body["bars"][5]["gate"] is None
    (refusal,) = _markers(body, 5, "paper", "refusal")
    assert (refusal["action"], refusal["input_index"]) == ("daily_loss_limit", 5)


def test_a_stop_fill_without_a_recorded_raise_keeps_its_trigger_and_names_no_setter(home: Path) -> None:
    """A home written before stop changes were kept: each record as it was then, the raise that set it unknown."""
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    for path in (home / "evidence" / "paper-ticks-v1").glob("*.json"):
        body = json.loads(path.read_bytes())["body"]
        body.pop("stop_change", None)
        path.write_text(json.dumps({"version": 1, "body": body, "sha256": paper_tick_evidence._digest(body)}))
    body = _read(home)
    assert not any(event["kind"] == "stop_change" for row in body["bars"] for event in row["markers"])
    (fired,) = _markers(body, 10, "paper", "fill")
    assert (fired["trigger"], fired["crossed_index"], fired["stop_set_index"]) == ("3403.11", 10, None)
    # The rest of each record still reads: the bar-4 buy keeps its recorded order.
    assert _markers(body, 4, "paper", "intent")


def test_a_tick_that_cannot_be_read_as_one_evaluation_carries_no_paper_marker(home: Path) -> None:
    arm = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    _journal(home, *_flat_until_entry(arm, intent_refused="daily_loss_limit"), _tick(arm, 4, "entry"))
    body = _read(home)
    assert body["bars"][4]["reason_code"] == "duplicate_ticks"
    assert [event["source"] for event in body["bars"][4]["markers"]] == ["replay", "replay"]


def test_only_paged_reads_carry_markers(home: Path) -> None:
    arm = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    _journal(home, *_flat_until_entry(arm, intent_refused="daily_loss_limit"))
    body = project_replay_compare(home, venue="coinbase", pair="ETH-USD")
    assert body is not None and all("markers" not in row for row in body["bars"])
    assert all("stop_change" not in row["paper"] for row in body["bars"])
