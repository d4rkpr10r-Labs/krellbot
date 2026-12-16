import json
import socket
import urllib.request

import pytest

from bench import book_age
from bench import private_book_trial as trial


@pytest.fixture
def launch(tmp_path, monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", lambda *a: pytest.fail("unexpected network"))
    monkeypatch.setattr(urllib.request, "getproxies", dict)
    monkeypatch.setattr(trial, "platform", lambda: "Linux")
    monkeypatch.setattr(trial, "revision", lambda: "a" * 40)
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    markets = tmp_path / "markets.json"
    markets.write_text(json.dumps({"kalshi": "KXTEST", "polymarket": book_age.POLY}))
    return ["--machine", socket.gethostname(), "--markets", str(markets), "--output", str(tmp_path / "trial")]


def test_private_trial_rejects_wrong_machine_extra_credentials_proxy_or_existing_output(launch, tmp_path, monkeypatch):
    assert trial.main(["--machine", "wrong.invalid", *launch[2:]]) == 2
    with monkeypatch.context() as patch:
        patch.setattr(urllib.request, "getproxies", lambda: {"https": "private"})
        assert trial.main(launch) == 2
    assert not (tmp_path / "trial").exists()
    with monkeypatch.context() as patch:
        patch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
        assert trial.main(launch) == 2
    (tmp_path / "trial").mkdir()
    assert trial.main(launch) == 2
    (tmp_path / "trial").rmdir()
    (tmp_path / "markets.json").write_text(
        json.dumps({"kalshi": "KXTEST", "polymarket": book_age.POLY, "credentials": "no"})
    )
    assert trial.main(launch) == 2
    assert not (tmp_path / "trial").exists()


def test_private_trial_bounds_public_books_and_keeps_results_private(launch, tmp_path, monkeypatch, capsys):
    import os
    from contextlib import nullcontext

    from krellbot.data import spot_books, stream_worker
    from krellbot.predictions.public_http import PublicPredictionTransport

    clock = [1_800_000_000_000]
    monkeypatch.setattr(trial, "milliseconds", lambda: clock[0])
    monkeypatch.setattr(trial, "delay", lambda seconds: clock.__setitem__(0, clock[0] + 1000 * seconds))
    monkeypatch.setattr(trial, "deadline", nullcontext)
    requests = []

    def get(self, url):
        requests.append(url)
        if url == "https://external-api.kalshi.com/trade-api/v2/markets/KXTEST/orderbook?depth=100":
            return {"orderbook_fp": {"yes_dollars": [["0.40", "3.00"]], "no_dollars": [["0.50", "2.00"]]}}, None
        for row in book_age._frame("polymarket", "123", clock[0]):
            if url == "https://clob.polymarket.com/book?token_id=" + row["asset_id"]:
                return row, None
        pytest.fail("Non-book request")

    def observe(provider, key):
        requests.append(provider)
        return book_age._baseline(provider, key, clock[0])

    def receive(self, provider, key, instrument):
        requests.append("ws-" + provider)
        if provider == "kalshi":
            raise OSError
        return json.dumps(book_age._frame(provider, key, clock[0])).encode(), clock[0]

    monkeypatch.setattr(PublicPredictionTransport, "get_json_with_metadata", get)
    monkeypatch.setattr(spot_books, "observe", observe)
    monkeypatch.setattr(stream_worker.SocketSnapshots, "__call__", receive)
    assert trial.main(launch) == 0
    assert len(requests) == 30 * 9
    output = tmp_path / "trial"
    blob = (output / "report.json").read_text()
    if os.name == "posix":
        assert output.stat().st_mode & 0o077 == 0
    assert "KXTEST" not in blob and "bids" not in blob
    assert capsys.readouterr().out == ""
    rows = {row["provider"]: row for row in json.loads(blob)["snapshot"]["groups"]}
    assert rows["kalshi"]["stream"]["unknown"] == 30
    assert rows["polymarket"]["pairs"] == 30
    assert rows["coinbase"]["pairs"] == rows["kraken"]["pairs"] == 30


@pytest.mark.parametrize("failure", ["budget", "deadline"])
def test_private_trial_stops_and_preserves_partial_evidence(launch, tmp_path, monkeypatch, failure):
    from contextlib import nullcontext

    from krellbot.predictions.public_http import PredictionReadError, PublicPredictionTransport

    calls = []

    def stop(self, url):
        calls.append(url)
        if failure == "budget":
            raise PredictionReadError(429, "rate_limit", "busy")
        raise trial.PassExpired

    monkeypatch.setattr(trial, "deadline", nullcontext)
    monkeypatch.setattr(PublicPredictionTransport, "get_json_with_metadata", stop)
    assert trial.main(launch) == 2
    assert len(calls) == 1
    output = tmp_path / "trial"
    assert not (output / "report.json").exists()
    (row,) = json.loads((output / "run/public-book-age-v1.json").read_text())
    assert row["rest"] is None and row["stream"] is None


def test_private_trial_requires_both_designated_host_and_exact_revision(monkeypatch):
    monkeypatch.setattr(socket, "gethostname", lambda: "trial-host")
    monkeypatch.setattr(trial.subprocess, "check_output", lambda cmd, **kw: b"" if "status" in cmd else "a" * 40)
    for host, sha in [
        ("", ""),
        ("trial-host", ""),
        ("wrong-host", "a" * 40),
        ("trial-host", "a" * 8),
        ("trial-host", "b" * 40),
    ]:
        monkeypatch.setenv("JOE_NAMED_HOST", host)
        monkeypatch.setenv("JOE_TRIAL_SHA", sha)
        with pytest.raises(ValueError):
            trial.revision()
    monkeypatch.setenv("JOE_TRIAL_SHA", "a" * 40)
    assert trial.revision() == "a" * 40
