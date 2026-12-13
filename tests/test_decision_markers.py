"""Timeline markers preserve input, action, fill time and actual protection."""

from pathlib import Path

import pytest

from krellbot import journal
from tests.test_comparison_attribution import _read
from tests.test_paper_vs_replay_attribution import (
    J10_BARS,
    J10_ROWS,
    _arm_eth,
    _eth_engine_run,
    _flat_until_entry,
    _journal,
    _store_dataset,
)

pytestmark = pytest.mark.usefixtures("fresh_keyring")


def _markers(body: dict, index: int, side: str, kind: str) -> list[dict]:
    row = next(item for item in body["bars"] if item["bar_ts"] == J10_BARS[index])
    return [event for event in row["markers"] if event["source"] == side and event["kind"] == kind]


def test_gap_stop_marker_shows_actual_trigger_and_fill_and_prior_raise(home: Path) -> None:
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    body = _read(home)
    assert all("stop_change" not in tick.get("detail", {}) for tick in journal.read_records_lenient(home))
    (raised,) = _markers(body, 9, "paper", "stop_change")
    assert raised["to"] == "3403.11" and raised["from"] != raised["to"]
    (fired,) = _markers(body, 10, "paper", "fill")
    assert fired["action"] == "stop" and fired["trigger"] == "3403.11" and fired["price"] == "3059.98"
    assert fired["at_ms"] == J10_BARS[10] and fired["input_index"] == 10
    assert body["bars"][10]["input"]["open"] == "3061.52"
    (signal,) = _markers(body, 4, "paper", "signal")
    (intent,) = _markers(body, 4, "paper", "intent")
    assert signal["action"] == intent["action"] == "entry"
    assert _markers(body, 6, "paper", "signal") and not _markers(body, 6, "paper", "intent")
    # Next-open fills must be visible even when the original signal is on a prior page.
    one = _read(home, 5, 1)
    (buy,) = _markers(one, 5, "replay", "fill")
    assert buy["input_index"] == 4 and buy["at_ms"] == J10_BARS[5]
    assert buy["price"] == "3051.5650200"
    assert not _markers(body, 4, "replay", "fill")


def test_daily_loss_refusal_never_implies_an_intent_or_fill(home: Path) -> None:
    arm = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    _journal(home, *_flat_until_entry(arm, intent_refused="daily_loss_limit"))
    body = _read(home)
    (refusal,) = _markers(body, 4, "paper", "refusal")
    assert refusal["action"] == "daily_loss_limit"
    assert refusal["input_index"] == 4
    assert _markers(body, 4, "paper", "signal")
    assert not _markers(body, 4, "paper", "intent")
    assert not _markers(body, 4, "paper", "fill")
    assert _markers(body, 4, "replay", "intent")
