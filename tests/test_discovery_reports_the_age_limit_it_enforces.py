"""The feed reports when each market record was read and the age limit the trial route enforces."""

import pytest

from krellbot.application.capture import CaptureService
from krellbot.application.discovery import feed, trial
from krellbot.predictions.edge import MAX_AGE_MS
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app
from tests.test_observation_capture import NOW, sample, watch
from tests.test_prediction_discovery import BASE, scan_request


@pytest.mark.parametrize("depth", [True, False])
def test_an_older_market_record_ends_a_trial_at_the_reported_limit_even_with_a_newer_book(tmp_path, depth):
    watch(tmp_path)
    market_ms = NOW - 35_000

    def read(_, provider, key):
        data = sample(key, now)
        frame = data["observations"][0]
        frame["market"].update(observed_at_ms=market_ms, open_ts_ms=NOW - 50_000)
        if not depth:
            frame["book"] = None
        return data

    service = CaptureService(tmp_path, reader=read, clock_ms=lambda: now)
    for now in (NOW, NOW + 15_000):
        assert service.run_once({"kalshi": 1})["captured"] == 1

    limit = feed(tmp_path, NOW + 15_000)["max_age_ms"]
    last_valid = market_ms + limit
    (row,) = feed(tmp_path, last_valid)["items"]
    assert row["market_observed_ms"] == market_ms
    assert row["at_ms"] == NOW + 15_000
    assert "new" in row["matches"]
    if depth:
        assert row["book_ms"] == NOW + 15_000
        assert trial(tmp_path, last_valid, row["trial"])["report"]["observation_count"] == 2
        with pytest.raises(ValueError, match="evidence_changed"):
            trial(tmp_path, last_valid + 1, row["trial"])
    else:
        assert row["book_ms"] is row["trial"] is None
        assert row["reason"] == "depth_unknown"

    (expired,) = feed(tmp_path, last_valid + 1)["items"]
    assert expired["reason"] == "stale" and expired["matches"] == []
    assert expired["trial"] is None


def test_feed_and_scan_answers_carry_the_limit_and_each_market_record_time(tmp_path, monkeypatch):
    from krellbot.predictions import replay

    app = _build_app(tmp_path)
    headers = session(app)
    now = NOW
    app.state.krellbot.clock = lambda: now / 1000
    monkeypatch.setattr(replay, "capture", lambda home, provider, market_id, transport: sample(market_id, now))

    status, _, scanned = scan_request(app, headers, ["KX-0"])
    assert status == 200 and scanned["max_age_ms"] == MAX_AGE_MS
    assert scanned["items"][0]["market_observed_ms"] == NOW
    # A scan saves nothing, so the watchlist read is empty and still states the limit.
    status, _, watched = call(app, BASE, headers)
    assert status == 200 and watched == {"version": 1, "now_ms": NOW, "max_age_ms": MAX_AGE_MS, "items": []}
