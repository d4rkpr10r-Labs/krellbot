"""The foreground worker contacts spot exchanges only with explicit budgets."""

import json

import pytest

from krellbot.application import observation_scheduler as scheduler
from krellbot.application.spot_capture import SpotCaptureService
from krellbot.data import spot_books
from tests.test_public_spot_books import COINBASE, KRAKEN


def test_once_and_restart_preserve_budgeted_spot_cadence(home, monkeypatch, capsys):
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    monkeypatch.setattr(spot_books.time, "time_ns", lambda: 1_800_000_000_000_000_000)
    service = SpotCaptureService(home)
    service.watch("kraken", "XBTUSD", True)
    for pair in ("BTC-USD", "ETH-USD"):
        service.watch("coinbase", pair, True)
    calls = []

    def fetch(host, path):
        calls.append((host, path))
        return json.dumps(COINBASE if "coinbase" in host else KRAKEN).encode()

    monkeypatch.setattr(spot_books, "_fetch", fetch)
    assert scheduler.main(["--once"]) == 0
    assert "spot" not in json.loads(capsys.readouterr().out) and calls == []
    for count in (2, 1, 0):
        assert scheduler.main(["--once", "--spot-budget", "1"]) == 0
        row = json.loads(capsys.readouterr().out)["spot"]
        assert row["captured"] == count
        assert max(row["attempts"].values()) <= 1
    assert len(calls) == len(set(calls)) == 3


def test_offline_suppresses_public_spot_and_invalid_budgets_never_start(home, monkeypatch, capsys):
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    SpotCaptureService(home).watch("kraken", "XBTUSD", True)
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: pytest.fail("Unexpected public request"))
    assert scheduler.main(["--once", "--spot-budget", "1"]) == 0
    assert json.loads(capsys.readouterr().out)["offline"]
    for value in ("-1", "2.5", "11"):
        with pytest.raises(SystemExit) as rejected:
            scheduler.main(["--once", "--spot-budget", value])
        assert rejected.value.code == 2
