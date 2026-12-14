"""Snapshot ages must agree with the server's eligibility check."""

import pytest

from krellbot.application.capture import CaptureService
from krellbot.application.discovery import feed, trial
from tests.test_observation_capture import NOW, sample, watch


@pytest.mark.parametrize("depth", [True, False])
def test_discovery_exposes_market_age_even_when_the_book_is_newer_or_missing(tmp_path, depth):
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

    last_valid = market_ms + 60_000
    (row,) = feed(tmp_path, last_valid)["items"]
    assert row["market_observed_ms"] == market_ms
    assert row["at_ms"] == NOW + 15_000
    assert "new" in row["matches"]
    if depth:
        assert row["book_ms"] == NOW + 15_000
        assert row["trial"]
        with pytest.raises(ValueError, match="evidence_changed"):
            trial(tmp_path, last_valid + 1, row["trial"])
    else:
        assert row["book_ms"] is row["trial"] is None
        assert row["reason"] == "depth_unknown"

    (expired,) = feed(tmp_path, last_valid + 1)["items"]
    assert expired["reason"] == "stale" and expired["matches"] == []
    assert expired["trial"] is None
