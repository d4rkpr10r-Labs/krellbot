"""One spot book read ends at a fixed deadline, however slowly the reply arrives."""

import http.client
import json
import threading
import time

import pytest

from krellbot.data import spot_books
from tests.test_public_spot_books import COINBASE, KRAKEN


def _deadline_clock(monkeypatch):
    """Set the clock the read bookkeeping uses by hand, so a slow runner cannot change its order."""
    now = [1_000.0]
    monkeypatch.setattr(spot_books, "monotonic", lambda: now[0])
    return now


def _until(condition):
    """Wait for another thread. The limit ends only a test whose code is wrong, never a slow runner."""
    deadline = time.monotonic() + 30
    while not condition():
        assert time.monotonic() < deadline, "The other thread never got there."
        time.sleep(0.005)


def test_a_trickling_read_ends_at_the_deadline_and_starts_no_second_request(monkeypatch):
    now = _deadline_clock(monkeypatch)
    monkeypatch.setattr(spot_books, "READ_S", 0.2, raising=False)
    release = threading.Event()
    calls, threads = [], []

    def trickle(host, path):
        # Stands in for a reply whose bytes keep arriving inside each 5 second socket wait.
        calls.append(path)
        threads.append(threading.current_thread())
        release.wait(60)
        return json.dumps(COINBASE).encode()

    monkeypatch.setattr(spot_books, "_fetch", trickle)
    try:
        # The reply is held back until the end, so only the deadline can end this read.
        started = time.monotonic()
        row = spot_books.observe("coinbase", "ETH-USD")
        assert time.monotonic() - started < 30
        assert row["status"] == "gap" and row["gap"] == "provider_unavailable" and "asks" not in row
        _until(lambda: calls)
        now[0] += 0.5  # Past the read's end time.
        # The first read is still under way, so the exchange is not asked again.
        assert spot_books.observe("coinbase", "BTC-USD")["gap"] == "provider_unavailable"
        assert calls == ["/products/ETH-USD/book?level=2"]
    finally:
        release.set()
    for thread in threads:
        thread.join(30)
    # A free read ends at once. The long limit only keeps a slow runner from turning it into a gap.
    monkeypatch.setattr(spot_books, "READ_S", 30)
    assert spot_books.observe("coinbase", "ETH-USD")["status"] == "observed"
    assert len(calls) == 2


@pytest.mark.parametrize("error", [ConnectionResetError, http.client.IncompleteRead, http.client.HTTPException])
def test_a_read_failure_on_the_read_thread_is_still_a_gap(monkeypatch, error):
    def fail(host, path):
        raise error(b"/private/path") if error is http.client.IncompleteRead else error("/private/path")

    monkeypatch.setattr(spot_books, "_fetch", fail)
    row = spot_books.observe("kraken", "XBTUSD")
    assert row["gap"] == "provider_unavailable" and "private" not in json.dumps(row)


def test_overlapping_reads_that_outlive_the_deadline_are_all_tracked(monkeypatch):
    now = _deadline_clock(monkeypatch)
    monkeypatch.setattr(spot_books, "READ_S", 0.2, raising=False)
    gates = {"XBTUSD": threading.Event(), "XXBTZUSD": threading.Event()}
    calls, threads = [], {}

    def fetch(host, path):
        pair = path.split("pair=")[1].split("&")[0]
        calls.append(pair)
        threads[pair] = threading.current_thread()
        gates[pair].wait(60)
        return json.dumps(KRAKEN).encode()

    monkeypatch.setattr(spot_books, "_fetch", fetch)
    try:
        # A preview and a pass read one exchange at once. The second read starts before the first
        # one's time is up and ends later. Both outlive their time.
        assert spot_books.observe("kraken", "XBTUSD")["gap"] == "provider_unavailable"
        _until(lambda: calls == ["XBTUSD"])
        now[0] += 0.1
        assert spot_books.observe("kraken", "XXBTZUSD")["gap"] == "provider_unavailable"
        _until(lambda: calls == ["XBTUSD", "XXBTZUSD"])
        gates["XXBTZUSD"].set()
        threads["XXBTZUSD"].join(30)
        assert not threads["XXBTZUSD"].is_alive()
        now[0] += 0.15  # Past the first read's end time.
        # The first read is still running, so no new read starts.
        assert spot_books.observe("kraken", "XBTUSD")["gap"] == "provider_unavailable"
        assert calls == ["XBTUSD", "XXBTZUSD"]
    finally:
        for gate in gates.values():
            gate.set()
    for thread in threads.values():
        thread.join(30)
    # A free read ends at once. The long limit only keeps a slow runner from turning it into a gap.
    monkeypatch.setattr(spot_books, "READ_S", 30)
    assert spot_books.observe("kraken", "XBTUSD")["status"] == "observed"
    assert len(calls) == 3
