"""Decision markers sit on the bar their event is recorded on and link back to the input bar and rule.

Every candle is synthetic fixture data and every fill a local simulation: none of it is live results or
market performance.
"""

import json
from pathlib import Path

import pytest

from krellbot import journal
from krellbot.application.paper_replay_compare import project_replay_compare
from krellbot.run import coid_for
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
    _stop_fill,
    _store_dataset,
    _tick,
    _write_wallet,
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


def _coid(arm, index: int, intent: str) -> str:
    return coid_for(
        pack_id=arm.pack_id,
        pack_version=arm.pack_version,
        venue="coinbase",
        pair="ETH-USD",
        bar_ts=J10_BARS[index],
        intent=intent,
    )


def _stopped_after(home: Path, arm, *between: dict, raises: dict[int, dict], fill_index: int, trigger: str) -> dict:
    """Long from bar 4's buy, bar 5, the ticks ``between``, then a stop fill at ``trigger``.

    ``raises`` gives each bar whose tick kept a stop change, as the engine's own evidence file would.
    Returns the paper stop fill's marker.
    """
    _store_dataset(home, J10_ROWS)
    fill_id = f"stop-ETH-USD-{J10_BARS[fill_index]}"
    _journal(
        home,
        *[_tick(arm, i, J10_SIGNALS[i]) for i in range(4)],
        _tick(arm, 4, "entry", entry_qty="0.1", owned_qty_after="0.1", entry_coid=_coid(arm, 4, "entry")),
        _tick(arm, 5, "entry", owned_qty_after="0.1"),
        *between,
        _tick(arm, fill_index, "entry", stop_qty="0.1", stop_fill_ids=[fill_id], owned_qty_after="0"),
    )
    _write_wallet(home, [_stop_fill(fill_id, "2990", trigger)])
    ticks = {record["bar_ts"]: record for record in journal.read_records_lenient(home) if record["kind"] == "tick"}
    for index, change in raises.items():
        tick = ticks[J10_BARS[index]]
        paper_tick_evidence.save(home, tick, arm.pack_sha256, blocked=False, reference=None, stop_change=change)
    (fired,) = _markers(_read(home), fill_index, "paper", "fill")
    assert (fired["trigger"], fired["crossed_index"]) == (trigger, fill_index)
    return fired


def _exit_refused(arm, index: int) -> dict:
    """An exit the store refused after the paper exit had cancelled the stop: nothing sold, no stop left."""
    return _tick(arm, index, "exit", owned_qty_after="0.1", intent_refused="store_busy")


def _stop_put_back(arm, index: int) -> dict:
    """A tick that found the stop missing and placed a new one, as the journal records it."""
    return _tick(arm, index, "entry", owned_qty_after="0.1", no_double_order=True, entry_coid=_coid(arm, index, "stop"))


def test_a_stop_set_before_an_exit_that_cancelled_it_and_a_tick_that_put_it_back_names_no_setter(home: Path) -> None:
    """Bar 5 raised to 3000 an order bar 6 cancelled. The order bar 7 put back fired, at a level never recorded."""
    arm = _arm_eth(home)
    fired = _stopped_after(
        home,
        arm,
        _exit_refused(arm, 6),
        _stop_put_back(arm, 7),
        raises={5: {"from": "2900", "to": "3000"}},
        fill_index=8,
        trigger="3000",
    )
    assert fired["stop_set_index"] is None


def test_a_stop_fill_after_an_exit_decision_names_no_setter_from_before_it(home: Path) -> None:
    """The paper exit cancels the stop before it sends, and the journal does not say whether that cancel ran."""
    arm = _arm_eth(home)
    fired = _stopped_after(
        home,
        arm,
        _exit_refused(arm, 6),
        _tick(arm, 7, "entry", owned_qty_after="0.1"),
        raises={5: {"from": "2900", "to": "3000"}},
        fill_index=8,
        trigger="3000",
    )
    assert fired["stop_set_index"] is None


@pytest.mark.parametrize("placed", [True, False], ids=["put-back", "put-back-not-confirmed"])
def test_a_stop_that_was_put_back_names_no_setter_unless_a_later_kept_raise_left_its_trigger(
    home: Path, placed: bool
) -> None:
    """The journal records that bar 7 found the stop missing and placed one, or tried to: never at which level."""
    arm = _arm_eth(home)
    missing = (
        _stop_put_back(arm, 7)
        if placed
        else _tick(arm, 7, "entry", owned_qty_after="0.1", ensure_stop_failed=True, intent_refused="store_busy")
    )
    fired = _stopped_after(
        home,
        arm,
        _tick(arm, 6, "entry", owned_qty_after="0.1"),
        missing,
        raises={5: {"from": "2900", "to": "3000"}},
        fill_index=8,
        trigger="3000",
    )
    assert fired["stop_set_index"] is None


def test_a_raise_kept_after_a_stop_was_put_back_names_the_raise(home: Path) -> None:
    arm = _arm_eth(home)
    fired = _stopped_after(
        home,
        arm,
        _exit_refused(arm, 6),
        _stop_put_back(arm, 7),
        _tick(arm, 8, "entry", owned_qty_after="0.1"),
        raises={5: {"from": "2900", "to": "3000"}, 8: {"from": "2950", "to": "3050"}},
        fill_index=9,
        trigger="3050",
    )
    assert fired["stop_set_index"] == 8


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
