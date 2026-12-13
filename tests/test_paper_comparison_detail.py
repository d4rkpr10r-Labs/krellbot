"""The detail links resolve to the same journal bar and verified replay input."""

from pathlib import Path

import pytest

from tests.test_comparison_attribution import _read
from tests.test_paper_vs_replay_attribution import (
    ETH_BREAKOUT,
    J10_BARS,
    J10_ROWS,
    _eth_engine_run,
    _store_dataset,
    _tree,
)

pytestmark = pytest.mark.usefixtures("fresh_keyring")


def test_detail_is_bound_to_the_evaluated_bar_without_pack_notes_or_paths(home: Path) -> None:
    arm = _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    before = _tree(home)
    body = _read(home, 10, 1)
    row = body["bars"][0]
    assert row["bar_ts"] == J10_BARS[10]
    assert row["paper"]["journal_ms"] >= arm.armed_at_ts * 1000
    assert row["input"]["open"] == "3061.52"
    assert row["input"]["low"] == J10_ROWS[10].split(",")[3]
    rules = body["comparison"]["rules"]
    assert rules["entry"] == ETH_BREAKOUT["entry"]
    assert rules["risk"]["stop"] == ETH_BREAKOUT["risk"]["stop"]
    assert set(rules) == {"entry", "exit", "risk", "indicators", "timeframe"}
    assert _tree(home) == before


def test_missing_paper_tick_does_not_get_a_journal_link_time(home: Path) -> None:
    _eth_engine_run(home, skip=(7,))
    _store_dataset(home, J10_ROWS)
    row = _read(home, 7, 1)["bars"][0]
    assert row["paper"] is None and row["input"]["open"] == J10_ROWS[7].split(",")[1]
