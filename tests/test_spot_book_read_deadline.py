"""One spot book read ends at a fixed deadline, however slowly the reply arrives."""

import http.client
import json
import threading
import time

import pytest

from krellbot.data import spot_books
from tests.test_public_spot_books import COINBASE


def test_a_trickling_read_ends_at_the_deadline_and_starts_no_second_request(monkeypatch):
    monkeypatch.setattr(spot_books, "READ_S", 0.2, raising=False)
    release = threading.Event()
    calls = []

    def trickle(host, path):
        # Stands in for a reply whose bytes keep arriving inside each 5 second socket wait.
        calls.append(path)
        release.wait(3)
        return json.dumps(COINBASE).encode()

    monkeypatch.setattr(spot_books, "_fetch", trickle)
    try:
        started = time.monotonic()
        row = spot_books.observe("coinbase", "ETH-USD")
        assert time.monotonic() - started < 2
        assert row["status"] == "gap" and row["gap"] == "provider_unavailable" and "asks" not in row
        # The first read is still under way, so the exchange is not asked again.
        assert spot_books.observe("coinbase", "BTC-USD")["gap"] == "provider_unavailable"
        assert calls == ["/products/ETH-USD/book?level=2"]
    finally:
        release.set()
    for thread in threading.enumerate():
        if thread.name.startswith("spot-book-"):
            thread.join(5)
    assert spot_books.observe("coinbase", "ETH-USD")["status"] == "observed"
    assert len(calls) == 2


@pytest.mark.parametrize("error", [ConnectionResetError, http.client.IncompleteRead, http.client.HTTPException])
def test_a_read_failure_on_the_read_thread_is_still_a_gap(monkeypatch, error):
    def fail(host, path):
        raise error(b"/private/path") if error is http.client.IncompleteRead else error("/private/path")

    monkeypatch.setattr(spot_books, "_fetch", fail)
    row = spot_books.observe("kraken", "XBTUSD")
    assert row["gap"] == "provider_unavailable" and "private" not in json.dumps(row)
