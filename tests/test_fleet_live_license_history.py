"""The fleet describes only the current live arm's recorded licence hold."""

from decimal import Decimal

import pytest

from krellbot.api.app import _fleet_row_for_record, _fleet_tick_index
from krellbot.config import ArmedPack
from tests.test_fleet_armed_list import _journal_record, _seed_journal


def _row(home, *events, mode="live", started=10):
    arm = ArmedPack(
        "absent", "0" * 64, "example", "1.0", "kraken", "XBTUSD", Decimal(1), Decimal(2), mode, None, True, started
    )
    _seed_journal(
        home,
        [
            _journal_record(ts=ts, venue=arm.venue, pack=arm.pack_id, pair=arm.pair, detail=detail)
            for ts, detail in events
        ],
    )
    return _fleet_row_for_record(arm, _fleet_tick_index(home), home=home)


HELD = {"mode": "live", "entries_blocked": True}


def test_latest_live_license_hold_is_visible_without_claiming_a_buy_was_attempted(tmp_path):
    row = _row(tmp_path, (12, HELD), (11, {"mode": "live"}))
    assert row["last_tick_result"] == "2 ticks, the last licence check held new live buys"
    assert row["last_refusal_code"] is None


def test_licence_hold_does_not_hide_an_order_refusal(tmp_path):
    row = _row(tmp_path, (12, {**HELD, "intent_refused": "open_orders_unread"}))
    assert row["last_refusal_code"] == "open_orders_unread"
    assert (
        row["last_tick_result"] == "1 tick, last refusal open_orders_unread, the last licence check held new live buys"
    )


@pytest.mark.parametrize(
    "events",
    [
        [(9, HELD)],
        [(10, HELD)],
        [(1_800_000_000_000, HELD)],
        [(12, HELD), (12, {"mode": "live"})],
        [(11, HELD), (12, {"mode": "live", "entries_blocked": False})],
        [(12, {"entries_blocked": True})],
        [(12, {"mode": "paper", "entries_blocked": True})],
        [(12, {"mode": "live", "entries_blocked": "true"})],
    ],
)
def test_old_or_unverified_holds_are_not_reported(tmp_path, events):
    assert _row(tmp_path, *events)["last_tick_result"].endswith(", no refusal")


def test_paper_row_never_inherits_a_live_hold(tmp_path):
    assert _row(tmp_path, (12, HELD), mode="paper")["last_tick_result"] == "1 tick, no refusal"


def test_unknown_arm_start_never_claims_earlier_evidence(tmp_path):
    assert _row(tmp_path, (12, HELD), started=0)["last_tick_result"] == "1 tick, no refusal"


@pytest.mark.parametrize("invalid", [1_800_000_000_000, float("inf"), float("nan")])
def test_malformed_clock_cannot_mask_a_real_licence_hold(tmp_path, invalid):
    row = _row(tmp_path, (invalid, {"mode": "live"}), (12, HELD))
    assert row["last_tick_ts_ms"] == 12000
    assert "the last licence check held new live buys" in row["last_tick_result"]
