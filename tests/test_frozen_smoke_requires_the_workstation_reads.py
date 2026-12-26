"""The frozen smoke fails a bundle whose MCP server leaves out a workstation read, and names the reads it saw.

A fake stdio server stands in for the frozen binary; nothing here builds or starts a bundle.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

from krellbot.agent.tools_workstation import WORKSTATION_TOOLS
from tests.test_frozen_build_collects_mcp import _FAKE_SERVER, _expect_failure, _handshake, _smoke


def test_the_smoke_requires_the_workstation_reads_after_the_other_read_tools():
    module = _smoke()
    documented = module.MCP_DOCUMENTED_TOOLS
    assert module.MCP_WORKSTATION_TOOLS == WORKSTATION_TOOLS
    after = documented.index("tour_step") + 1
    assert documented[after : after + len(WORKSTATION_TOOLS)] == WORKSTATION_TOOLS


def test_a_bundle_whose_mcp_server_leaves_out_a_workstation_read_fails_the_handshake(tmp_path):
    module, argv, call, record, _ = _handshake(tmp_path, "ok")
    listed = [tool for tool in module.MCP_DOCUMENTED_TOOLS if tool != "why_different"]
    script = Path(argv[1])
    script.write_text(_FAKE_SERVER.format(mode="ok", tools=listed, record=str(record)), encoding="utf-8")

    message = _expect_failure(module, [sys.executable, str(script)], call)

    assert "did not list the documented tools ['why_different']" in message


def test_the_mcp_phase_names_the_other_tools_and_the_workstation_reads_it_listed(tmp_path, monkeypatch, capsys):
    module = _smoke()
    listed = (*module.MCP_DOCUMENTED_TOOLS, "undocumented")
    answer = module.McpHandshake(server_name="krellbot", server_version="9.9.9", protocol_version="p", tools=listed)
    monkeypatch.setattr(module, "mcp_handshake", lambda *_args, **_kwargs: answer)
    ctx = SimpleNamespace(binary=tmp_path / "krellbot", workdir=tmp_path, child_env=dict, log_path=None)

    module._phase_mcp(ctx)

    others = len(module.MCP_DOCUMENTED_TOOLS) - len(WORKSTATION_TOOLS) + 1
    assert (
        f"listed {others} tools and the {len(WORKSTATION_TOOLS)} workstation reads over stdio"
        in capsys.readouterr().out
    )
