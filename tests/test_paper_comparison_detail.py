"""The detail links resolve to the same journal bar and verified replay input."""

from pathlib import Path

import pytest

from krellbot.application.paper_replay_compare import project_replay_compare
from tests.test_comparison_attribution import _read
from tests.test_paper_vs_replay_attribution import (
    ETH_BREAKOUT,
    J10_BARS,
    J10_ROWS,
    _arm_eth,
    _eth_engine_run,
    _journal,
    _store_dataset,
    _tick,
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


def test_two_ticks_for_one_bar_get_no_journal_time(home: Path) -> None:
    arm = _arm_eth(home)
    _journal(home, _tick(arm, 0, "warmup"), _tick(arm, 0, "warmup"), _tick(arm, 1, "warmup"))
    _store_dataset(home, J10_ROWS)
    first, second = _read(home, 0, 2)["bars"]
    assert first["class"] == "unknown" and first["paper"]["journal_ms"] is None
    assert second["paper"]["journal_ms"] == (arm.armed_at_ts + 2) * 1000


def test_the_newest_bars_view_keeps_its_shape_without_detail_fields(home: Path) -> None:
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    body = project_replay_compare(home, venue="coinbase", pair="ETH-USD")
    assert "comparison" not in body
    assert all("input" not in row and "journal_ms" not in (row["paper"] or {}) for row in body["bars"])


def test_a_bar_the_dataset_lacks_has_no_input_candle(home: Path) -> None:
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS[:7] + J10_ROWS[8:])
    row = _read(home, 7, 1)["bars"][0]
    assert row["bar_ts"] == J10_BARS[7]
    assert row["class"] == "bar_missing" and row["side"] == "replay"
    assert "input" in row and row["input"] is None
    assert row["paper"]["journal_ms"] is not None
