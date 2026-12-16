"""The workstation's hourly check and heartbeat must launch the same installed Krellbot."""

from __future__ import annotations

import json
import plistlib
import shlex
import sys
from pathlib import Path
from xml.etree import ElementTree

import pytest

from krellbot.service import owner_path
from krellbot.service.supervise import FakeSupervisor, heartbeat_unit_paths
from tests.test_agents_mcp_setup_api import SCRIPT_NAME, _interpreter_scripts
from tests.test_scheduler_api import _bootstrap, _build_app, _post_json, _unit_paths


def _launcher(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    path.chmod(0o755)
    return path


def _install(home: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    # A second installation must never be selected, even if our own script is missing.
    other = _launcher(home / "other" / SCRIPT_NAME)
    monkeypatch.setenv("PATH", str(other.parent))
    app = _build_app(home)
    fake = FakeSupervisor()
    app.state.krellbot.scheduler_supervisor = fake
    app.state.krellbot.scheduler_write_root = home / "units"
    status, _, body, _ = _post_json(app, "/api/v1/scheduler/install", {}, headers=_bootstrap(app))
    assert status == 200, body
    assert fake.enable_calls == []
    return json.loads(body)


def _assert_command(units: list[Path], executable: Path, *args: str) -> None:
    unit = next(path for path in units if path.suffix != ".timer")
    if sys.platform == "darwin":
        assert plistlib.loads(unit.read_bytes())["ProgramArguments"] == [str(executable), *args]
    elif sys.platform == "win32":
        arguments = ElementTree.parse(unit).findtext(".//{*}Arguments")
        assert arguments and arguments.endswith(f'"{executable}" {" ".join(args)}')
    else:
        command = next(line for line in unit.read_text(encoding="utf-8").splitlines() if line.startswith("ExecStart="))
        # For these paths the quoted tokens use the shell-compatible subset of systemd's syntax.
        assert shlex.split(command.removeprefix("ExecStart=")) == [str(executable), *args]


@pytest.mark.parametrize("frozen", [False, True], ids=["source", "frozen"])
def test_scheduler_launches_this_installation(home: Path, monkeypatch: pytest.MonkeyPatch, frozen: bool):
    script = _launcher(Path(_interpreter_scripts(monkeypatch, home / "Dev Projects" / "venv", with_krellbot=True)))
    if frozen:
        script = _launcher(home / "Installed Programs" / SCRIPT_NAME)
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", str(script))

    result = _install(home, monkeypatch)
    assert result["installed"] is True
    assert result["last_error"] is None
    _assert_command(_unit_paths(home / "units"), script, "tick")
    _assert_command(heartbeat_unit_paths(home / "units"), script, "service", "heartbeat")
    assert f"executable={script}" in owner_path(home).read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize("present", [False] if sys.platform == "win32" else [False, True])
def test_missing_or_non_executable_launcher_refuses_install(home: Path, monkeypatch: pytest.MonkeyPatch, present: bool):
    script = Path(_interpreter_scripts(monkeypatch, home / "venv", with_krellbot=present))
    if present:
        script.chmod(0o644)
    result = _install(home, monkeypatch)

    assert result["installed"] is False
    assert result["enabled"] is False
    error = result["last_error"].lower()
    assert "krellbot" in error
    assert "install" in error or "uv sync" in error
    assert not owner_path(home).exists()
    assert not (home / "units").exists()
