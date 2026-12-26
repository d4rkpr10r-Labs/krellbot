"""A bar whose paper tick cannot be read as one evaluation names no paper decision, not the first record's."""

from pathlib import Path

import pytest

from krellbot.application.paper_replay_compare import project_replay_compare
from tests.test_comparison_attribution import _read
from tests.test_paper_vs_replay_attribution import (
    J10_BARS,
    J10_ROWS,
    _arm_eth,
    _flat_until_entry,
    _journal,
    _store_dataset,
    _tick,
)

pytestmark = pytest.mark.usefixtures("fresh_keyring")

UNKNOWN = {
    "signal": None,
    "position": None,
    "action": None,
    "fill": None,
    "stops": [],
    "reconcile_blocked": None,
    "modeled_px": None,
    "stop_change": None,
}


@pytest.mark.parametrize("code", ["duplicate_ticks", "tick_unreadable"])
def test_a_paper_tick_that_cannot_be_read_names_no_signal_fill_or_hold(home: Path, code: str) -> None:
    arm = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    # Bar 4's tick journaled an entry signal that the daily loss limit held.
    ticks = _flat_until_entry(arm, intent_refused="daily_loss_limit")
    if code == "duplicate_ticks":
        ticks.append({**ticks[4], "ts": ticks[4]["ts"] + 1})
    else:
        ticks[4] = _tick(arm, 4, "entry", intent_refused="daily_loss_limit", owned_qty_after="lots")
    _journal(home, *ticks)

    body = _read(home, 0, 5)
    row = body["bars"][4]

    assert (row["bar_ts"], row["class"], row["side"], row["reason_code"]) == (J10_BARS[4], "unknown", "paper", code)
    assert {key: row["paper"][key] for key in UNKNOWN} == UNKNOWN
    # Only one tick on the bar dates it.
    assert row["paper"]["journal_ms"] == (None if code == "duplicate_ticks" else ticks[4]["ts"] * 1000)
    assert row["gate"] is None
    # The replay's own decision stays; nothing on the bar or in the blocked list comes from that tick.
    assert row["replay"]["signal"] == "entry"
    assert row["markers"] and all(marker["source"] == "replay" for marker in row["markers"])
    assert not [item for item in body["comparison"]["refusals"]["items"] if item["source"] == "paper"]
    newest = project_replay_compare(home, venue="coinbase", pair="ETH-USD")
    assert next(bar for bar in newest["bars"] if bar["bar_ts"] == J10_BARS[4])["paper"]["signal"] is None
