"""The foreground worker reads spot books only with an explicit budget, apart from prediction work."""

import json
import threading
import time

import pytest

from krellbot.application import observation_scheduler as scheduler
from krellbot.application.observation_scheduler import ObservationScheduler, WorkerBusy
from krellbot.application.observation_store import ObservationStore
from krellbot.application.spot_capture import SpotCaptureService
from krellbot.data import spot_books
from krellbot.run.lock import TickLock
from tests.test_public_spot_books import COINBASE, KRAKEN


def _watch(home):
    service = SpotCaptureService(home)
    service.watch("kraken", "XBTUSD", True)
    for pair in ("BTC-USD", "ETH-USD"):
        service.watch("coinbase", pair, True)


def _captured(report):
    return sum(row["captured"] for row in report["spot"].values())


def test_once_and_restart_preserve_budgeted_spot_cadence(home, monkeypatch, capsys):
    monkeypatch.setenv("KRELLBOT_HOME", str(home))
    monkeypatch.setattr(spot_books.time, "time_ns", lambda: 1_800_000_000_000_000_000)
    _watch(home)
    calls = []

    def fetch(host, path):
        calls.append((host, path))
        return json.dumps(COINBASE if "coinbase" in host else KRAKEN).encode()

    monkeypatch.setattr(spot_books, "_fetch", fetch)
    for quiet in (["--once"], ["--once", "--spot-budget", "0"]):
        assert scheduler.main(quiet) == 0
        assert "spot" not in json.loads(capsys.readouterr().out) and calls == []
    for count in (2, 1, 0):
        assert scheduler.main(["--once", "--spot-budget", "1"]) == 0
        report = json.loads(capsys.readouterr().out)
        assert _captured(report) == count
        assert all(row["attempts"][provider] <= 1 for provider, row in report["spot"].items())
    assert len(calls) == len(set(calls)) == 3


def test_offline_suppresses_public_spot_and_invalid_budgets_never_start(home, monkeypatch, capsys):
    monkeypatch.setenv("KRELLBOT_HOME", str(home))
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    SpotCaptureService(home).watch("kraken", "XBTUSD", True)
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: pytest.fail("Unexpected public request"))
    assert scheduler.main(["--once", "--spot-budget", "1"]) == 0
    assert json.loads(capsys.readouterr().out) == {"runs": [], "offline": True}
    reports = []
    ObservationScheduler(home, spot=SpotCaptureService(home)).serve(
        wait=lambda seconds: len(reports) == 3, emit=reports.append, spot_budgets={"spot-kraken": 1}
    )
    assert reports == [{"runs": [], "offline": True}] * 3
    for value in ("-1", "2.5", "11"):
        with pytest.raises(SystemExit) as rejected:
            scheduler.main(["--once", "--spot-budget", value])
        assert rejected.value.code == 2


def test_a_stalled_exchange_delays_neither_prediction_passes_nor_the_other_exchange(home, monkeypatch):
    _watch(home)
    release = threading.Event()

    def fetch(host, path):
        if "coinbase" in host:
            release.wait(30)  # A read that never ends on its own while the test runs.
            return json.dumps(COINBASE).encode()
        return json.dumps(KRAKEN).encode()

    monkeypatch.setattr(spot_books, "_fetch", fetch)
    reports, waits = [], []

    def wait(seconds):
        waits.append(seconds)
        assert len(waits) < 500, "Kraken never recorded"
        time.sleep(0.01)
        recorded = any("spot-kraken" in r.get("spot", {}) for r in reports)
        return len(reports) >= 3 and recorded

    worker = ObservationScheduler(home, spot=SpotCaptureService(home))
    try:
        worker.serve(wait=wait, emit=reports.append, spot_budgets={"spot-kraken": 1, "spot-coinbase": 1})
        assert not release.is_set() and set(waits) == {1}
        kraken = [r["spot"]["spot-kraken"] for r in reports if "spot" in r]
        assert kraken[0]["captured"] == 1 and kraken[0]["busy"] == []
        assert all("spot-coinbase" not in r.get("spot", {}) for r in reports)
        assert all("capture" in r and "runs" in r for r in reports)
        assert [row["gap"] for row in ObservationStore(home).history("spot-kraken", "XBTUSD")] == [None]
        assert not list((home / "run").glob("observation-backoff-*"))
    finally:
        release.set()
        for thread in threading.enumerate():
            if thread.name.startswith(("observation-spot-", "spot-book-")):
                thread.join(15)
    assert not any(t.name.startswith("observation-spot-") for t in threading.enumerate())


def test_a_failing_exchange_leaves_a_gap_and_never_pauses_prediction_providers(home, monkeypatch):
    _watch(home)

    def fetch(host, path):
        raise ConnectionResetError("private")

    monkeypatch.setattr(spot_books, "_fetch", fetch)
    worker = ObservationScheduler(home, spot=SpotCaptureService(home))
    report = worker.step(spot_budgets={"spot-kraken": 1, "spot-coinbase": 1})
    assert {p: r["gaps"] for p, r in report["spot"].items()} == {"spot-kraken": 1, "spot-coinbase": 1}
    assert report["paused"] == [] and not any(window.paused() for window in worker.windows.values())
    assert not list((home / "run").glob("observation-backoff-*"))
    assert ObservationStore(home).history("spot-kraken", "XBTUSD")[0]["gap"] == "provider_unavailable"


def test_a_second_worker_starts_no_spot_reads(home, monkeypatch, capsys):
    monkeypatch.setenv("KRELLBOT_HOME", str(home))
    _watch(home)
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: pytest.fail("A busy worker read a spot book"))
    with TickLock(home, "observation-worker") as held:
        assert held
        with pytest.raises(WorkerBusy):
            ObservationScheduler(home, spot=SpotCaptureService(home)).serve(
                wait=lambda seconds: pytest.fail("A busy worker kept looping."), spot_budgets={"spot-kraken": 1}
            )
        assert scheduler.main(["--spot-budget", "1"]) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "observation_worker_active"
    assert not any(t.name.startswith("observation-spot-") for t in threading.enumerate())
