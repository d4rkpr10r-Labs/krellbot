"""The frozen build bundles the MCP SDK, and the frozen smoke proves `krellbot mcp` answers.

`scripts/freeze.py` must hand PyInstaller the MCP SDK (minus its optional
CLI) and the stdio server that `cli.cmd_mcp` imports inside the function.
`scripts/ci_smoke_frozen_paper.py` then starts the bundle's `krellbot mcp`
and completes an MCP handshake over stdio.

The handshake helper is checked against small fake servers for each way a
server can fail, and against the real `krellbot mcp` from this checkout, so
the client side is proven against the real SDK server and not only a fake.
No PyInstaller, keys, keyring or network.
"""

from __future__ import annotations

import importlib.util
import json
import os
import pkgutil
import re
import subprocess
import sys
import time
from argparse import Namespace
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FREEZE_SCRIPT = REPO_ROOT / "scripts" / "freeze.py"
SMOKE_SCRIPT = REPO_ROOT / "scripts" / "ci_smoke_frozen_paper.py"
PAPER_SMOKE_TESTS = REPO_ROOT / "tests" / "test_ci_smoke_frozen_paper.py"
MCP_DOC = REPO_ROOT / "docs" / "mcp.md"


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None, path
    module = importlib.util.module_from_spec(spec)
    # Dataclasses resolve annotations through sys.modules.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _smoke():
    return _load(SMOKE_SCRIPT, "ci_smoke_frozen_paper_mcp_under_test")


def _freeze_args() -> list[str]:
    freeze = _load(FREEZE_SCRIPT, "freeze_mcp_under_test")
    return freeze._build_args(
        entry=REPO_ROOT / "scripts" / "frozen_main.py",
        dist_root=REPO_ROOT / "dist",
        work_root=REPO_ROOT / "build" / "pyinstaller",
        spec_root=REPO_ROOT / "build" / "spec",
        repo_root=REPO_ROOT,
    )


def _values(args: list[str], flag: str) -> list[str]:
    return [args[i + 1] for i, token in enumerate(args) if token == flag and i + 1 < len(args)]


# ---------------------------------------------------------------------------
# freeze.py
# ---------------------------------------------------------------------------


def test_freeze_collects_every_mcp_sdk_subpackage_except_its_cli():
    import mcp

    collected = _values(_freeze_args(), "--collect-submodules")
    installed = sorted(f"mcp.{info.name}" for info in pkgutil.iter_modules(mcp.__path__) if info.ispkg)
    assert "mcp.cli" in installed, installed
    for package in installed:
        if package == "mcp.cli":
            # Needs the mcp[cli] extra (typer); importing it without typer exits
            # PyInstaller's submodule scan, so the build must not collect it.
            assert package not in collected
            assert "mcp" not in collected, "a plain --collect-submodules mcp walks into mcp.cli"
        else:
            assert package in collected, f"{package} is not collected; got {collected!r}"


def test_freeze_collects_the_mcp_types_distribution():
    assert "mcp_types" in _values(_freeze_args(), "--collect-submodules")


def test_freeze_names_the_stdio_server_that_cmd_mcp_imports_lazily():
    assert "krellbot.mcp.stdio" in _values(_freeze_args(), "--hidden-import")


# ---------------------------------------------------------------------------
# The smoke's documented-tool list
# ---------------------------------------------------------------------------


def test_smoke_requires_every_tool_docs_mcp_md_documents():
    text = MCP_DOC.read_text(encoding="utf-8")
    section = text.split("\n## Tools\n", 1)[1].split("\n## ", 1)[0]
    documented = tuple(re.findall(r"^\| `([a-z_]+)` \|", section, re.MULTILINE))
    assert documented, "docs/mcp.md has no tools table"
    assert _smoke().MCP_DOCUMENTED_TOOLS == documented


# ---------------------------------------------------------------------------
# The handshake helper against fake servers
# ---------------------------------------------------------------------------

_FAKE_SERVER = """
import json
import os
import sys
import time
from pathlib import Path

MODE = {mode!r}
TOOLS = {tools!r}
RECORD = Path({record!r})


def record(entry):
    with RECORD.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\\n")


def send(message):
    sys.stdout.write(json.dumps(message) + "\\n")
    sys.stdout.flush()


def tool(name):
    entry = {{"name": name, "inputSchema": {{"type": "object"}}}}
    if name == "paper_arm" and MODE == "no_schema":
        del entry["inputSchema"]
    if name == "paper_arm" and MODE == "schema_not_object":
        entry["inputSchema"] = "object"
    return entry


def beat_forever():
    beat = RECORD.with_name(RECORD.name + ".beat")
    while True:
        with beat.open("a", encoding="utf-8") as fh:
            fh.write(".")
        time.sleep(0.05)


record({{"env": {{
    "home": os.environ.get("KRELLBOT_HOME"),
    "pythonpath": os.environ.get("PYTHONPATH"),
    "cwd": os.getcwd(),
}}}})
for line in sys.stdin:
    message = json.loads(line)
    record(message)
    method = message.get("method")
    if MODE == "silent":
        beat_forever()
    if MODE == "exits":
        print("ModuleNotFoundError: No module named 'mcp'", file=sys.stderr, flush=True)
        raise SystemExit(3)
    if method == "initialize":
        if MODE == "noise":
            print("starting krellbot mcp", flush=True)
        # A server may notify before it answers; the client must skip it.
        send({{"jsonrpc": "2.0", "method": "notifications/message", "params": {{"level": "info", "data": "hi"}}}})
        send({{"jsonrpc": "2.0", "id": message["id"], "result": {{
            "protocolVersion": message["params"]["protocolVersion"],
            "capabilities": {{"tools": {{"listChanged": False}}}},
            "serverInfo": {{"name": "someone-else" if MODE == "wrong_name" else "krellbot", "version": "9.9.9"}},
        }}}})
    elif method == "tools/list":
        if MODE == "no_tools":
            names = []
        elif MODE == "missing_tool":
            names = [name for name in TOOLS if name != "paper_arm"]
        else:
            names = list(TOOLS)
        send({{"jsonrpc": "2.0", "id": message["id"], "result": {{
            "tools": [tool(name) for name in names],
        }}}})
if MODE == "lingers":
    beat_forever()
if MODE == "banner_at_exit":
    print("krellbot mcp: shutting down", flush=True)
if MODE == "notifies_at_exit":
    send({{"jsonrpc": "2.0", "method": "notifications/message", "params": {{"level": "info", "data": "bye"}}}})
raise SystemExit(0)
"""


def _fake_server(tmp_path: Path, mode: str) -> tuple[Path, Path]:
    record = tmp_path / f"fake-mcp-{mode}.jsonl"
    script = tmp_path / f"fake_mcp_{mode}.py"
    script.write_text(
        _FAKE_SERVER.format(mode=mode, tools=list(_smoke().MCP_DOCUMENTED_TOOLS), record=str(record)),
        encoding="utf-8",
    )
    return script, record


def _handshake(tmp_path: Path, mode: str, **kwargs):
    module = _smoke()
    script, record = _fake_server(tmp_path, mode)
    log = tmp_path / "smoke.log"
    kwargs.setdefault("timeout", 20.0)
    kwargs.setdefault("exit_timeout", 5.0)
    env = module._child_env(os.environ, tmp_path / "home")
    call = dict(cwd=tmp_path, env=env, log_path=log, **kwargs)
    return module, [sys.executable, str(script)], call, record, log


def _records(record: Path) -> list[dict]:
    return [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines() if line]


def _assert_stopped(record: Path) -> None:
    """The fake beats every 50 ms while alive; a stopped beat means it was killed."""
    beat = record.with_name(record.name + ".beat")
    assert beat.exists(), "the fake never reached its hang"
    before = beat.stat().st_size
    time.sleep(0.5)
    assert beat.stat().st_size == before, "the server is still running after the handshake gave up"


def test_handshake_sends_initialize_initialized_then_tools_list(tmp_path):
    module, argv, call, record, log = _handshake(tmp_path, "ok")

    result = module.mcp_handshake(argv, **call)

    assert result.server_name == "krellbot"
    assert result.server_version == "9.9.9"
    assert result.protocol_version == module.MCP_PROTOCOL_VERSION == "2025-11-25"
    assert result.tools == module.MCP_DOCUMENTED_TOOLS
    received = [row for row in _records(record) if "env" not in row]
    assert [row.get("method") for row in received] == ["initialize", "notifications/initialized", "tools/list"]
    init = received[0]
    assert init["jsonrpc"] == "2.0" and init["id"] == 1
    assert init["params"]["protocolVersion"] == "2025-11-25"
    assert init["params"]["clientInfo"]["name"] == module.MCP_CLIENT_NAME
    assert "id" not in received[1], "notifications carry no id"
    assert received[2]["id"] == 2
    text = log.read_text(encoding="utf-8")
    assert "(MCP over stdio)" in text and '"method": "tools/list"' in text and "[exit 0]" in text


def _expect_failure(module, argv, call) -> str:
    with pytest.raises(module.SmokeFailure) as caught:
        module.mcp_handshake(argv, **call)
    assert caught.value.returncode == module._RC_MCP
    return str(caught.value)


def test_handshake_fails_and_kills_a_server_that_never_answers(tmp_path):
    module, argv, call, record, _ = _handshake(tmp_path, "silent", timeout=2.0)
    started = time.monotonic()

    message = _expect_failure(module, argv, call)

    assert "did not answer initialize within 2s" in message
    assert time.monotonic() - started < 15
    _assert_stopped(record)


def test_handshake_fails_when_the_server_exits_before_answering(tmp_path):
    module, argv, call, _, _ = _handshake(tmp_path, "exits")

    message = _expect_failure(module, argv, call)

    assert "exited (code 3) before answering initialize" in message
    assert "No module named 'mcp'" in message, "the server's stderr must reach the failure"


def test_handshake_fails_when_the_server_lists_no_tools(tmp_path):
    module, argv, call, _, _ = _handshake(tmp_path, "no_tools")

    assert "listed no tools" in _expect_failure(module, argv, call)


def test_handshake_fails_when_a_documented_tool_is_missing(tmp_path):
    module, argv, call, _, _ = _handshake(tmp_path, "missing_tool")

    message = _expect_failure(module, argv, call)

    assert "did not list the documented tools ['paper_arm']" in message


def test_handshake_fails_when_another_server_answers(tmp_path):
    module, argv, call, _, _ = _handshake(tmp_path, "wrong_name")

    assert "answered initialize as 'someone-else'" in _expect_failure(module, argv, call)


def test_handshake_fails_when_the_server_prints_anything_but_protocol_frames(tmp_path):
    module, argv, call, _, _ = _handshake(tmp_path, "noise")

    message = _expect_failure(module, argv, call)

    assert "not JSON-RPC" in message and "starting krellbot mcp" in message


@pytest.mark.parametrize("mode", ["no_schema", "schema_not_object"])
def test_handshake_fails_when_a_listed_tool_has_no_input_schema_object(tmp_path, mode):
    module, argv, call, record, _ = _handshake(tmp_path, mode)

    message = _expect_failure(module, argv, call)

    assert "listed tool 'paper_arm' without an inputSchema object" in message
    calls = [row.get("method") for row in _records(record) if "env" not in row]
    assert calls == ["initialize", "notifications/initialized", "tools/list"], "no tool may be invoked"


def test_handshake_fails_when_the_server_prints_after_its_last_answer(tmp_path):
    module, argv, call, _, log = _handshake(tmp_path, "banner_at_exit")

    message = _expect_failure(module, argv, call)

    assert "not JSON-RPC to stdout after answering tools/list" in message
    assert "krellbot mcp: shutting down" in message
    assert "< krellbot mcp: shutting down" in log.read_text(encoding="utf-8")


def test_handshake_accepts_and_records_protocol_frames_after_its_last_answer(tmp_path):
    module, argv, call, _, log = _handshake(tmp_path, "notifies_at_exit")

    result = module.mcp_handshake(argv, **call)

    assert result.tools == module.MCP_DOCUMENTED_TOOLS
    text = log.read_text(encoding="utf-8")
    assert '"data": "bye"' in text and "[exit 0]" in text


def test_handshake_fails_and_kills_a_server_that_ignores_stdin_closing(tmp_path):
    module, argv, call, record, _ = _handshake(tmp_path, "lingers", exit_timeout=1.0)

    message = _expect_failure(module, argv, call)

    assert "still running 1s after the client closed stdin" in message
    _assert_stopped(record)


def test_handshake_fails_when_the_command_cannot_start(tmp_path):
    module = _smoke()
    missing = tmp_path / "no-such-krellbot"

    with pytest.raises(module.SmokeFailure) as caught:
        module.mcp_handshake([str(missing), "mcp"], cwd=tmp_path, env=dict(os.environ))

    assert caught.value.returncode == module._RC_MCP
    assert "could not launch krellbot mcp" in str(caught.value)


# ---------------------------------------------------------------------------
# The handshake helper against the real server
# ---------------------------------------------------------------------------


def test_handshake_completes_against_the_real_krellbot_mcp_server(tmp_path):
    import krellbot

    module = _smoke()
    home = tmp_path / "home"
    home.mkdir()
    env = module._child_env(os.environ, home)
    # The child env drops PYTHONPATH; point it back at the krellbot this test imports.
    env["PYTHONPATH"] = str(Path(krellbot.__file__).resolve().parent.parent)

    result = module.mcp_handshake(
        [sys.executable, "-m", "krellbot.cli", "mcp"],
        cwd=tmp_path,
        env=env,
        log_path=tmp_path / "smoke.log",
    )

    assert result.server_name == "krellbot"
    assert result.server_version == krellbot.__version__
    assert result.protocol_version == "2025-11-25"
    assert set(module.MCP_DOCUMENTED_TOOLS) <= set(result.tools)


# ---------------------------------------------------------------------------
# The smoke runs the phase
# ---------------------------------------------------------------------------


def _record_phases(module, monkeypatch) -> list[str]:
    calls: list[str] = []
    for name in (
        "_phase_validate",
        "_phase_arm",
        "_phase_disarm",
        "_phase_workstation",
        "_phase_live_refusal",
        "_phase_mcp",
    ):
        monkeypatch.setattr(module, name, lambda *a, _name=name, **k: calls.append(_name))
    monkeypatch.setattr(module, "_phase_status", lambda *a, **k: calls.append("_phase_status"))
    return calls


def _run_args(tmp_path: Path, binary: Path, *, mcp: bool) -> Namespace:
    tmp_path.mkdir(parents=True, exist_ok=True)
    pack = tmp_path / "pack.json"
    pack.write_text("{}", encoding="utf-8")
    return Namespace(
        binary=str(binary),
        home=str(tmp_path / "home"),
        workdir=str(tmp_path / "work"),
        log=None,
        pack=str(pack),
        repo_root=str(REPO_ROOT),
        mcp=mcp,
    )


def test_a_real_bundle_always_runs_the_mcp_phase_last(tmp_path, monkeypatch, capsys):
    module = _smoke()
    calls = _record_phases(module, monkeypatch)
    bundle = tmp_path / "dist" / "krellbot"
    (bundle / "_internal").mkdir(parents=True)
    binary = bundle / ("krellbot.exe" if sys.platform == "win32" else "krellbot")
    binary.write_bytes(b"not run: phases are recorded")

    assert module._run(_run_args(tmp_path, binary, mcp=False)) == 0

    assert calls[-1] == "_phase_mcp", calls
    assert calls.count("_phase_mcp") == 1
    assert "skip: mcp" not in capsys.readouterr().out


def test_a_py_test_shim_runs_the_mcp_phase_only_when_asked(tmp_path, monkeypatch, capsys):
    module = _smoke()
    calls = _record_phases(module, monkeypatch)
    shim = tmp_path / "krellbot.py"
    shim.write_text("raise SystemExit(0)\n", encoding="utf-8")

    assert module._run(_run_args(tmp_path / "plain", shim, mcp=False)) == 0
    assert "_phase_mcp" not in calls
    assert "skip: mcp" in capsys.readouterr().out

    assert module._run(_run_args(tmp_path / "asked", shim, mcp=True)) == 0
    assert calls[-1] == "_phase_mcp"


def _paper_and_mcp_shim(tmp_path: Path, mode: str) -> Path:
    """A shim that is the paper smoke's fake CLI plus a fake `krellbot mcp`."""
    paper = _load(PAPER_SMOKE_TESTS, "paper_smoke_tests_for_mcp")
    paper_shim = paper._fake_bundle(tmp_path / "paper")
    server, _ = _fake_server(tmp_path, mode)
    bundle = tmp_path / "fake-dist" / "krellbot"
    bundle.mkdir(parents=True)
    shim = bundle / "krellbot.py"
    shim.write_text(
        "import runpy\nimport sys\n"
        "if sys.argv[1:2] == ['mcp']:\n"
        f"    runpy.run_path({str(server)!r}, run_name='__main__')\n" + paper_shim.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    return shim


def _run_smoke(tmp_path: Path, shim: Path) -> subprocess.CompletedProcess[str]:
    pack = tmp_path / "example-pack.json"
    pack.write_text((REPO_ROOT / "docs" / "example-pack.json").read_text(encoding="utf-8"), encoding="utf-8")
    return subprocess.run(
        [
            sys.executable,
            str(SMOKE_SCRIPT),
            "--binary",
            str(shim),
            "--home",
            str(tmp_path / "fresh-home"),
            "--workdir",
            str(tmp_path / "work"),
            "--pack",
            str(pack),
            "--mcp",
        ],
        capture_output=True,
        check=False,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )


def test_smoke_passes_when_krellbot_mcp_completes_the_handshake(tmp_path):
    shim = _paper_and_mcp_shim(tmp_path, "ok")

    result = _run_smoke(tmp_path, shim)

    combined = result.stdout + result.stderr
    assert result.returncode == 0, combined
    assert "ok: mcp -> krellbot 9.9.9 answered initialize (protocol 2025-11-25) and listed 22 tools" in combined
    env_rows = [row["env"] for row in _records(tmp_path / "fake-mcp-ok.jsonl") if "env" in row]
    assert len(env_rows) == 1
    assert Path(env_rows[0]["home"]).resolve() == (tmp_path / "fresh-home").resolve()
    assert env_rows[0]["pythonpath"] is None
    assert Path(env_rows[0]["cwd"]).resolve() == (tmp_path / "work").resolve()
    log = (tmp_path / "work" / "frozen-paper-smoke.log").read_text(encoding="utf-8")
    assert "(MCP over stdio)" in log


def test_smoke_fails_with_the_mcp_code_when_krellbot_mcp_exits(tmp_path):
    shim = _paper_and_mcp_shim(tmp_path, "exits")

    result = _run_smoke(tmp_path, shim)

    assert result.returncode == 16, result.stdout + result.stderr
    assert "::error::frozen paper first-use smoke failed: krellbot mcp exited (code 3)" in result.stderr


def test_smoke_fails_with_the_mcp_code_when_krellbot_mcp_prints_after_its_last_answer(tmp_path):
    shim = _paper_and_mcp_shim(tmp_path, "banner_at_exit")

    result = _run_smoke(tmp_path, shim)

    assert result.returncode == 16, result.stdout + result.stderr
    assert "not JSON-RPC to stdout after answering tools/list" in result.stderr
    log = (tmp_path / "work" / "frozen-paper-smoke.log").read_text(encoding="utf-8")
    assert "< krellbot mcp: shutting down" in log


def test_smoke_reports_base_and_workstation_inventory_from_the_handshake(tmp_path):
    shim = _paper_and_mcp_shim(tmp_path, "ok")
    result = _run_smoke(tmp_path, shim)
    assert result.returncode == 0, result.stdout + result.stderr
    total = len(_smoke().MCP_DOCUMENTED_TOOLS)
    assert total >= 28
    assert (
        f"listed 22 tools in the base set and {total - 22} workstation tools ({total} distinct tools over stdio)"
        in result.stdout
    )


def test_inventory_counts_only_distinct_names_returned_by_the_server():
    module = _smoke()
    assert module._mcp_inventory(("watchlist", "draft", "draft", "other", "read")) == (
        "2 tools in the base set and 1 workstation tool (4 distinct tools over stdio, including 1 additional tool)"
    )


def test_workstation_inventory_includes_proposals_and_the_draft_reader():
    module = _smoke()
    assert {
        "draft_watchlist",
        "draft_forecast",
        "draft_experiment",
        "draft_paper_risk",
        "draft_why_different",
        "workstation_draft",
    } <= set(module.MCP_WORKSTATION_TOOLS)
    assert module._mcp_inventory(module.MCP_DOCUMENTED_TOOLS) == (
        "22 tools in the base set and 12 workstation tools (34 distinct tools over stdio)"
    )
