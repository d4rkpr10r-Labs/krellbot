"""A failed desktop browser handoff must leave a usable local workstation."""

import signal
import subprocess
import sys
import webbrowser
from unittest.mock import Mock

import pytest

from krellbot import cli
from krellbot.api import serve


@pytest.mark.parametrize("outcome", [True, False, OSError("private detail"), webbrowser.Error("private detail")])
def test_readiness_precedes_browser_launch_and_failure_gives_a_manual_url(home, monkeypatch, capsys, outcome):
    (home / "index.html").write_text("<html></html>", encoding="utf-8")
    server = Mock(url="http://127.0.0.1:45892/")
    monkeypatch.setattr(serve, "WorkstationServer", lambda **kwargs: server)
    observed = []

    def open_browser(url):
        observed.append((url, capsys.readouterr().out))
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def stop_at_registration(sig, handler):
        if sig == signal.SIGINT:
            handler(sig, None)

    monkeypatch.setattr(webbrowser, "open", open_browser)
    monkeypatch.setattr(signal, "signal", stop_at_registration)
    assert cli.cmd_workstation(["--dist", str(home), "--open"]) == 0
    assert observed == [(server.url, f"Workstation running at {server.url}\n")]
    server.stop.assert_called_once_with()
    captured = capsys.readouterr()
    if outcome is True:
        assert not captured.err
    else:
        assert f"Open {server.url} in your browser" in captured.err
        assert "private detail" not in captured.err


def test_workstation_starts_without_a_console(home):
    # Simulate a GUI process in a child to avoid changing the test runner's
    # streams and global logging configuration.
    (home / "index.html").write_text("<html><head></head></html>", encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import http.client
import sys
from pathlib import Path
from krellbot.api.serve import WorkstationServer

home = Path(sys.argv[1])
server = WorkstationServer(home, dist_dir=home)
original = sys.stdout, sys.stderr
try:
    sys.stdout = sys.stderr = None
    server.start()
    conn = http.client.HTTPConnection(server.bound_host, server.bound_port, timeout=5)
    conn.request("GET", "/")
    response = conn.getresponse()
    assert response.status == 200
    assert b"krellbot-bootstrap" in response.read()
    conn.close()
finally:
    sys.stdout, sys.stderr = original
    server.stop()
""",
            str(home),
        ],
        check=False,
        capture_output=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
