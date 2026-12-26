"""Decision agreement, fill differences and missing observations stay apart."""

from pathlib import Path

import pytest

from krellbot import config as kb_config
from krellbot.application.paper_replay_compare import ComparisonPage, project_replay_compare
from tests.test_paper_vs_replay_attribution import (
    J10_BARS,
    J10_ROWS,
    _arm_eth,
    _eth_engine_run,
    _flat_until_entry,
    _journal,
    _long_until_exit,
    _store_dataset,
    _tick,
)

pytestmark = pytest.mark.usefixtures("fresh_keyring")


def _read(home: Path, start: int = 0, limit: int = 24) -> dict:
    result = project_replay_compare(home, venue="coinbase", pair="ETH-USD", page=ComparisonPage(start, limit))
    assert result and result["status"] == "compared"
    return result


def test_exact_fill_differences_do_not_move_the_first_decision_divergence(home: Path) -> None:
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    body = _read(home)
    comparison = body["comparison"]
    assert comparison["first_divergence"]["index"] == 10
    assert body["counts"]["match"] == 23
    entry = body["bars"][4]["attribution"]
    assert entry["data"] == "paired"
    assert entry["decision"] == "same"
    assert entry["price"] == entry["size"] == "different"
    assert body["bars"][6]["attribution"]["price"] == "not_applicable"
    assert body["bars"][10]["attribution"]["decision"] == "different"
    totals = comparison["attribution"]
    assert totals["first_difference"]["size"] == totals["first_difference"]["price"] == 4
    assert totals["first_difference"]["decision"] == 10
    assert all(sum(bucket.values()) == 24 for bucket in totals["counts"].values())
    assert _read(home, 19, 1)["comparison"]["attribution"] == totals


def test_missing_wallet_price_is_neither_zero_nor_an_agreement(home: Path) -> None:
    arm = _arm_eth(home)
    _journal(home, *_long_until_exit(arm))
    _store_dataset(home, J10_ROWS)
    entry = _read(home)["bars"][4]
    assert entry["class"] == "match"
    assert entry["attribution"]["size"] == "different"
    assert entry["attribution"]["price"] == entry["attribution"]["unobserved_state"] == "unknown"
    assert entry["fill_comparisons"][0]["paper_price"] is None


def test_joint_gap_is_unknown_even_if_every_existing_decision_agrees(home: Path) -> None:
    arm = _arm_eth(home)
    _journal(home, _tick(arm, 0, "warmup"), _tick(arm, 2, "warmup"))
    _store_dataset(home, [J10_ROWS[0], *J10_ROWS[2:]])
    body = _read(home)
    assert body["counts"]["match"] == 2
    coverage = body["comparison"]["attribution"]["coverage"]
    assert coverage == {
        "status": "unknown",
        "unobserved_rows": 0,
        "missing_both": 1,
        "first_missing_both_ms": J10_BARS[1],
    }


def test_a_due_bar_before_the_first_row_that_neither_side_has_is_unknown(home: Path) -> None:
    """Armed a minute into bar 1, first ticked on bar 2, and the dataset lacks bar 1: no row names bar 1."""
    _arm_eth(home)
    config = kb_config.load_config(home)
    config.armed[0].armed_at_ts = J10_BARS[1] // 1000 + 60
    kb_config.save_config(home, config)
    _journal(home, _tick(config.armed[0], 2, "warmup"))
    _store_dataset(home, [J10_ROWS[0], *J10_ROWS[2:]])
    body = _read(home)
    assert body["window"]["from_bar_ms"] == J10_BARS[1]
    assert [row["bar_ts"] for row in body["bars"]] == [J10_BARS[2]]
    assert body["comparison"]["attribution"]["coverage"] == {
        "status": "unknown",
        "unobserved_rows": 0,
        "missing_both": 1,
        "first_missing_both_ms": J10_BARS[1],
    }


@pytest.mark.parametrize(("missed", "first_unobserved"), [((1,), 1), ((), None)])
def test_the_first_unobserved_row_is_indexed_only_when_a_row_is_unobserved(
    home: Path, missed: tuple[int, ...], first_unobserved: int | None
) -> None:
    arm = _arm_eth(home)
    _journal(home, *(_tick(arm, index, "warmup") for index in range(3) if index not in missed))
    _store_dataset(home, J10_ROWS)
    attribution = _read(home)["comparison"]["attribution"]
    assert attribution["coverage"]["unobserved_rows"] == len(missed)
    assert attribution["first_difference"]["unobserved_state"] == first_unobserved


@pytest.mark.parametrize("paused", [True, False])
def test_unjournaled_gate_stays_unknown_and_pause_stays_named(home: Path, paused: bool) -> None:
    arm = _arm_eth(home)
    _journal(home, *_flat_until_entry(arm, entries_paused=paused))
    _store_dataset(home, J10_ROWS)
    row = _read(home)["bars"][4]
    attribution = row["attribution"]
    assert attribution["gate"] == ("different" if paused else "unknown")
    assert attribution["decision"] == ("different" if paused else "unknown")
    assert attribution["price"] == attribution["size"] == "unknown"
    if paused:
        assert row["gate"]["code"] == "entries_paused"


def test_missed_tick_is_data_difference_with_no_comparable_decision(home: Path) -> None:
    arm = _arm_eth(home)
    _journal(home, _tick(arm, 0, "warmup"), _tick(arm, 2, "warmup"))
    _store_dataset(home, J10_ROWS)
    body = _read(home)
    attrs = body["bars"][1]["attribution"]
    assert attrs["data"] == "different"
    for key in ("decision", "gate", "size", "price", "unobserved_state"):
        assert attrs[key] == "unknown"
    assert body["comparison"]["attribution"]["first_difference"]["data"] == 1
