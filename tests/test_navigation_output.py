"""The visible p95 must be traceable even when a navigation run misses its target."""

import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from bench import navigation
from tests.test_history_navigation import samples


@pytest.mark.parametrize("fail", [False, True])
def test_navigation_publishes_verified_output_before_reporting_p95(tmp_path, monkeypatch, capsys, fail):
    path = tmp_path / "history.json"
    source, clicks = samples()
    if fail:
        clicks[-2]["detail_ms"] = 250
        clicks[-1]["detail_ms"] = 270

    def pair(args, *, check, cwd, env):
        assert check and args[-1] == "--smoke"
        Path(args[-2]).write_text(json.dumps(source))
        Path(env["KRELLBOT_HISTORY_PROBES"]).write_text("".join(json.dumps(row) + "\n" for row in clicks))

    monkeypatch.setattr(navigation, "subprocess", SimpleNamespace(run=pair))
    monkeypatch.setattr(sys, "argv", ["bench.navigation", str(path)])
    if fail:
        with pytest.raises(SystemExit, match="below 250"):
            navigation.main()
    else:
        navigation.main()
    stdout = capsys.readouterr().out
    assert str(path) not in stdout
    assert stdout.splitlines()[-1] == ("250" if fail else "29")
    lines = [line for line in stdout.splitlines() if line.startswith("[bench-evidence] ")]
    assert len(lines) == 1
    link = json.loads(lines[0].split(" ", 1)[1])
    assert link["format"] == "krellbot.benchmark-output.v1"
    assert link["workload"] == navigation.HISTORY
    assert link["artifact_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert link["machine_sha256"] == source["machine_sha256"]
    assert link["revision"] == source["revision"] and link["count"] == 30
    assert all(link[key] == source["runs"][1][key] for key in navigation.EVIDENCE)
    assert "document" not in link
    original = path.read_bytes()
    with pytest.raises(SystemExit):
        navigation.main()
    assert path.read_bytes() == original
