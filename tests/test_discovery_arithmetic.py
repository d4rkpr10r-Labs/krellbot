"""A saved book has the same rank and trial receipt under changed host defaults."""

from decimal import ROUND_DOWN, DefaultContext, Subnormal

from krellbot.application.discovery import feed, trial
from tests.test_prediction_discovery import NOW, read_pair


def test_saved_discovery_window_keeps_rank_and_trial_digest(tmp_path, monkeypatch):
    read_pair(tmp_path)
    now = NOW + 16000
    (market,) = feed(tmp_path, now)["items"]
    items = [{"provider": "kalshi", "market_id": "ABSENT"}, market["trial"]]
    ranked = feed(tmp_path, now, items=items)["items"]
    assert ranked[0]["change_points"] == "-12"
    pin = ranked[0]["trial"]
    assert pin["evidence_sha256"]
    expected = trial(tmp_path, now, pin)["report"]["evidence"]["ordered_decisions_sha256"]
    assert expected

    monkeypatch.setattr(DefaultContext, "rounding", ROUND_DOWN)
    monkeypatch.setattr(DefaultContext, "Emin", 0)
    monkeypatch.setitem(DefaultContext.traps, Subnormal, True)
    assert feed(tmp_path, now, items=items)["items"] == ranked
    assert trial(tmp_path, now, pin)["report"]["evidence"]["ordered_decisions_sha256"] == expected
