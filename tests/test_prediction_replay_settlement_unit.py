"""A replay settles in the venue's own unit and converts nothing (ADR 1163).

Kalshi settles in USD and Polymarket in pUSD, as the paper ledger counts them. A recording in any other
unit is refused whole, in the same fixed words on every route, before any simulated ledger opens.
"""

import pytest

from krellbot.execution.family_risk import UNITS
from krellbot.predictions.replay import UNIT_MISMATCH, recording_preview, replay
from tests import test_prediction_replay_trading_window as window
from tests.test_prediction_exact_replay import tape
from tests.test_prediction_replay_evidence import digest

example = window.example
workstation = window.workstation
OTHER_VENUE = {"kalshi": "pUSD", "polymarket": "USD"}


def settle_in(rows, unit):
    for row in rows:
        row["market"]["payoff"]["currency"] = unit


def refusal(check):
    with pytest.raises(ValueError) as refused:
        check()
    return str(refused.value)


def test_each_venue_records_and_replays_the_unit_its_paper_ledger_counts(example):
    data, strategy = example
    assert {row["market"]["payoff"]["currency"] for row in data["observations"]} == {UNITS[data["provider"]]}
    assert window.statuses(replay(data, strategy)) == window.FILLED


@pytest.mark.parametrize("unit", ["other venue", "EUR", "usd", "pusd"])
def test_a_recording_in_another_unit_is_refused_by_every_check(example, tmp_path, unit):
    data, strategy = example
    settle_in(data["observations"], OTHER_VENUE[data["provider"]] if unit == "other venue" else unit)
    rerun = {"scenario_sha256": "0" * 64, "rerun_index": 1}
    assert refusal(lambda: recording_preview(data)) == UNIT_MISMATCH
    assert refusal(lambda: replay(data, strategy)) == UNIT_MISMATCH
    assert (
        refusal(lambda: replay(data, strategy, recording_sha256=digest(data), comparison=rerun, home=tmp_path))
        == UNIT_MISMATCH
    )


def test_a_recording_of_status_alone_in_another_unit_is_refused():
    data = tape()
    for row in data["observations"]:
        row.update(book=None, fees=None)
    assert recording_preview(data)["book_count"] == 0
    settle_in(data["observations"], "pUSD")
    assert refusal(lambda: recording_preview(data)) == UNIT_MISMATCH


def test_a_unit_that_changes_part_way_keeps_the_identity_refusal(example):
    data, strategy = example
    settle_in(data["observations"][1:], OTHER_VENUE[data["provider"]])
    assert refusal(lambda: replay(data, strategy)) == "Market identity changed during the recording."


def test_an_earlier_refusal_keeps_its_own_words(example):
    data, strategy = example
    settle_in(data["observations"], "EUR")
    data["observations"][1:] = data["observations"][:0:-1]
    assert refusal(lambda: replay(data, strategy)) == "Order observations by strictly increasing capture time."


@pytest.mark.parametrize("route", ["direct", "rerun", "import", "preview"])
def test_every_route_refuses_another_unit_in_fixed_words_before_any_ledger(
    workstation, tmp_path, monkeypatch, example, route
):
    data, strategy = example
    settle_in(data["observations"], "untrusted local note")
    code = "invalid_recording" if route == "preview" else "invalid_replay"
    assert window.refused_before_any_ledger(workstation, tmp_path, monkeypatch, data, strategy, route) == (
        400,
        {"error": {"code": code, "message": UNIT_MISMATCH}},
    )
