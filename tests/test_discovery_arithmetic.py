"""A saved book has the same rank and trial receipt under changed host defaults."""

from concurrent.futures import ThreadPoolExecutor
from decimal import ROUND_DOWN, DefaultContext, Subnormal, localcontext

from krellbot.application.discovery import feed, trial
from tests.test_prediction_discovery import BASE, NOW, call, feed_at, quotes, read_pair


def in_a_new_thread(work):
    """A thread started now takes its first Decimal context from DefaultContext as it is now."""
    with ThreadPoolExecutor(1) as pool:
        return pool.submit(work).result()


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
    assert in_a_new_thread(lambda: feed(tmp_path, now, items=items)["items"]) == ranked
    receipt = in_a_new_thread(lambda: trial(tmp_path, now, pin))
    assert receipt["report"]["evidence"]["ordered_decisions_sha256"] == expected


def test_a_two_digit_caller_context_keeps_a_three_digit_midpoint(tmp_path):
    quotes(tmp_path, (NOW, "0.30", "0.33"), (NOW + 15000, "0.41", "0.44"))
    app, headers, _ = feed_at(tmp_path, NOW + 16000)
    with localcontext() as context:
        context.prec = 2
        (row,) = call(app, BASE, headers)[2]["items"]
    assert (row["midpoint"], row["change_points"]) == ("0.425", "11")
