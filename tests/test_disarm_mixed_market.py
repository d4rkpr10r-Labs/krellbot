"""A hand-edited market cannot hide its live arm behind a paper record."""

import pytest
import test_live_run_stops_from_the_workstation as stops

from krellbot import run

managing = stops.managing


@pytest.mark.parametrize("paper_first", [True, False])
@pytest.mark.parametrize("downgraded", [True, False])
def test_disarm_without_mode_keeps_both_records_and_the_marker(
    home, managing, monkeypatch, capsys, paper_first, downgraded
):
    live = stops._record(home)
    paper = stops._record(home, mode="paper", pack_id=stops.OTHER_PACK)
    stops._arm(home, monkeypatch, *((paper, live) if paper_first else (live, paper)))
    if downgraded:
        stops._build(monkeypatch, **stops.CANNOT_MANAGE["older"])
    assert stops.live_marker.guard(home).blocked is downgraded
    before = stops._state(home)
    monkeypatch.setattr(run, "_settle_live_state", lambda *_: pytest.fail("refused disarm settled live state"))

    assert run.disarm_pack(home=home, venue=stops.VENUE, pair=stops.PAIR) == 1
    assert stops._state(home) == before
    assert "conflicting run modes" in capsys.readouterr().out


def test_disarm_still_removes_multiple_paper_records_on_one_market(home, monkeypatch):
    stops._arm(
        home,
        monkeypatch,
        stops._record(home, mode="paper"),
        stops._record(home, mode="paper", pack_id=stops.OTHER_PACK),
    )
    assert run.disarm_pack(home=home, venue=stops.VENUE, pair=stops.PAIR) == 0
    assert stops.load_config(home).armed == []
