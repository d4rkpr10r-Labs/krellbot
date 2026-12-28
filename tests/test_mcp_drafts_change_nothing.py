"""An MCP client drafts a watchlist change, a forecast, an experiment and a paper risk change, and nothing changes.

The four drafts are offered to MCP clients only, so Krell's tool listing stays as it was. Frozen or not, each leaves
every file of the home as it was apart from the audit record, and no path from them reaches a save, a declaration,
a split lock or reveal, a freeze change or paper_arm. All forecasts, candles and limits here are synthetic test
data: none of it is market data or market performance.
"""

from __future__ import annotations

import ast
import json
import re
import sys
import time
from pathlib import Path

import pytest

from krellbot import config, run
from krellbot.agent import tools_drafts, tools_workstation
from krellbot.agent.actors import KRELL, Actor
from krellbot.agent.assemble import build_agent_core
from krellbot.agent.audit import read_agent_activity
from krellbot.agent.tools_drafts import DRAFT_TOOLS, draft_specs
from krellbot.application import forecast_estimate, global_loss, live_gate, watchlist
from krellbot.application.forecast_split import FrozenSplit
from krellbot.application.forecasts import ForecastRegistry
from krellbot.execution import family_risk
from tests.test_experiment_api import SPOT
from tests.test_experiment_verifier import candles
from tests.test_forecast_split import LINK, save_family_limits
from tests.test_frozen_build_collects_mcp import _FAKE_SERVER, _expect_failure, _handshake, _smoke
from tests.test_mcp_stdio_server import MODES, _with_client
from tests.test_research_trace_fills import _pack

REPO = Path(__file__).resolve().parents[1]
CURSOR = Actor.mcp("Cursor")
DRAFTS = ("draft_watchlist", "draft_forecast", "draft_experiment", "draft_paper_risk")
DAY = 86_400_000

# Each function no draft may reach: "module:function" or "module:Class.method".
FORBIDDEN = frozenset(
    {
        "krellbot.application.forecasts:ForecastRegistry.declare",
        # Previews and confirms: only a confirmation declares, but a draft has no use for either.
        "krellbot.application.forecast_estimate:estimate",
        "krellbot.application.watchlist:change_watchlist",
        "krellbot.application.global_loss:save",
        "krellbot.application.live_gate:check_paper_loss",
        "krellbot.execution.family_risk:change",
        "krellbot.application.forecast_split:FrozenSplit.lock",
        "krellbot.application.forecast_split:FrozenSplit.reveal",
        "krellbot.application.live_gate:engage_kill",
        "krellbot.application.live_gate:freeze_paper_entries",
        "krellbot.application.live_gate:engage_restore_fence",
        "krellbot.application.live_gate:_engage",
        "krellbot.application.live_gate:_engage_locked",
        "krellbot.application.live_gate:release_kill",
        "krellbot.application.live_gate:_advance",
        "krellbot.agent.core:_paper_arm",
        "krellbot.run:arm_pack",
    }
)
_CALLED_AFTER_CONSTRUCTION = ("__init__", "__post_init__", "__new__", "__enter__", "__exit__", "__call__")


# ---- a static call graph of src/krellbot -----------------------------------------------------------------------


class _Source:
    """Every function and class of ``src/krellbot`` by qualified name, and each module's imported names."""

    def __init__(self, root: Path) -> None:
        self.functions: dict[str, ast.AST] = {}
        self.classes: dict[str, set[str]] = {}
        self.bases: dict[str, list[ast.expr]] = {}
        self.names: dict[str, dict[str, tuple[str, ...]]] = {}
        trees = {}
        for path in sorted((root / "krellbot").rglob("*.py")):
            parts = list(path.relative_to(root).with_suffix("").parts)
            if parts[-1] == "__init__":
                parts.pop()
            trees[".".join(parts)] = (path, ast.parse(path.read_text(encoding="utf-8")))
        for module, (path, tree) in trees.items():
            names: dict[str, tuple[str, ...]] = {}
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    self.functions[f"{module}:{node.name}"] = node
                elif isinstance(node, ast.ClassDef):
                    methods = [item for item in node.body if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))]
                    self.functions.update({f"{module}:{node.name}.{item.name}": item for item in methods})
                    self.classes[f"{module}:{node.name}"] = {item.name for item in methods}
                    self.bases[f"{module}:{node.name}"] = node.bases
                else:
                    continue
                names[node.name] = ("name", module, node.name)
            package = module if path.name == "__init__.py" else module.rpartition(".")[0]
            # Every import in the module, a lazy one inside a function included.
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        dotted = alias.name if alias.asname else alias.name.split(".")[0]
                        names[alias.asname or dotted] = ("module", dotted)
                elif isinstance(node, ast.ImportFrom):
                    base = node.module or ""
                    if node.level:
                        anchor = package.split(".")[: len(package.split(".")) - node.level + 1]
                        base = ".".join([*anchor, base] if base else anchor)
                    for alias in node.names:
                        dotted = f"{base}.{alias.name}"
                        names[alias.asname or alias.name] = (
                            ("module", dotted) if dotted in trees else ("name", base, alias.name)
                        )
            self.names[module] = names
        self.modules = set(trees)

    def _resolve(self, module: str, node: ast.AST) -> tuple[str, ...] | None:
        if isinstance(node, ast.Name):
            return self.names[module].get(node.id)
        if isinstance(node, ast.Attribute):
            base = self._resolve(module, node.value)
            if base is None:
                return None
            if base[0] == "module":
                dotted = f"{base[1]}.{node.attr}"
                return ("module", dotted) if dotted in self.modules else ("name", base[1], node.attr)
            return ("name", base[1], f"{base[2]}.{node.attr}")
        return None

    def defined(self, module: str, node: ast.AST) -> str | None:
        """The function or class key ``node`` names in ``module``, through any re-export, or None."""
        ref, seen = self._resolve(module, node), set()
        while ref is not None and ref[0] == "name" and ref not in seen:
            seen.add(ref)
            _, owner, qualified = ref
            key = f"{owner}:{qualified}"
            if key in self.functions or key in self.classes:
                return key
            head, _, rest = qualified.partition(".")
            ref = self.names.get(owner, {}).get(head)
            if ref is not None:
                if ref[0] == "module":
                    ref = ("name", ref[1], rest) if rest else None
                else:
                    ref = ("name", ref[1], f"{ref[2]}.{rest}" if rest else ref[2])
        return None

    def method(self, cls: str, name: str) -> str | None:
        """Where ``cls`` defines ``name``: itself or one of its krellbot bases."""
        todo, seen = [cls], set()
        while todo:
            current = todo.pop(0)
            if current in seen:
                continue
            seen.add(current)
            if name in self.classes[current]:
                return f"{current}.{name}"
            module = current.partition(":")[0]
            bases = (self.defined(module, base) for base in self.bases[current])
            todo.extend(base for base in bases if base in self.classes)
        return None

    def edges(self, key: str) -> tuple[set[str], set[str], set[str]]:
        """What one function names: functions, classes, and attributes read on a receiver it cannot type."""
        module, _, qualified = key.partition(":")
        owner = f"{module}:{qualified.split('.')[0]}" if "." in qualified else None
        typed: dict[str, str] = {}
        for node in ast.walk(self.functions[key]):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                cls, targets = self.defined(module, node.value.func), node.targets
            elif isinstance(node, ast.withitem) and isinstance(node.context_expr, ast.Call):
                cls, targets = self.defined(module, node.context_expr.func), [node.optional_vars]
            else:
                continue
            if cls in self.classes:
                typed.update({target.id: cls for target in targets if isinstance(target, ast.Name)})
        functions, classes, unknown = set(), set(), set()
        for node in ast.walk(self.functions[key]):
            if not isinstance(node, (ast.Name, ast.Attribute)):
                continue
            found = self.defined(module, node)
            if found in self.functions:
                functions.add(found)
            elif found in self.classes:
                classes.add(found)
            elif found is None and isinstance(node, ast.Attribute):
                receiver, cls = node.value, None
                if isinstance(receiver, ast.Name) and receiver.id in ("self", "cls"):
                    cls = owner
                elif isinstance(receiver, ast.Name):
                    cls = typed.get(receiver.id)
                elif isinstance(receiver, ast.Call) and self.defined(module, receiver.func) in self.classes:
                    cls = self.defined(module, receiver.func)
                if cls is not None:
                    # A method it defines, or else data or a method of a base outside krellbot.
                    functions.update(filter(None, [self.method(cls, node.attr)]))
                elif isinstance(node.ctx, ast.Load):
                    unknown.add(node.attr)
        return functions, classes, unknown

    def reach(self, starts) -> tuple[set[str], dict[str, str]]:
        """Every function reachable from ``starts``, and each attribute read on an untyped receiver on the way."""
        reached, classes, unknown, todo = set(), set(), {}, list(starts)
        while todo:
            key = todo.pop()
            if key in reached:
                continue
            reached.add(key)
            functions, named, attributes = self.edges(key)
            for attribute in attributes:
                unknown.setdefault(attribute, key)
            for cls in named - classes:
                classes.add(cls)
                functions.update(f"{cls}.{name}" for name in _CALLED_AFTER_CONSTRUCTION if name in self.classes[cls])
            todo.extend(functions - reached)
        return reached, unknown


@pytest.fixture(scope="module")
def source() -> _Source:
    return _Source(REPO / "src")


def _handlers() -> list[str]:
    return [f"{spec.handler.__module__}:{spec.handler.__qualname__}" for spec in draft_specs()]


def test_no_draft_can_reach_a_save_a_declaration_a_split_lock_a_freeze_change_or_paper_arm(source):
    # Every name checked still names a function, so a rename cannot empty the check.
    assert FORBIDDEN <= set(source.functions)
    starts = _handlers()
    assert len(starts) == 4 and set(starts) <= set(source.functions)

    reached, unknown = source.reach(starts)

    assert not FORBIDDEN & reached, sorted(FORBIDDEN & reached)
    # Nor by name through an object this check cannot type, such as a store or registry passed in.
    names = {key.partition(":")[2].split(".")[-1] for key in FORBIDDEN}
    assert not names & set(unknown), {name: unknown[name] for name in names & set(unknown)}
    # Each draft reaches the validator or reader its workstation route uses.
    assert {
        "krellbot.application.watchlist:_identity",
        "krellbot.application.watchlist:saved_markets",
        "krellbot.application.forecast_scores:frozen_scores",
        "krellbot.application.forecast_estimate:forecast",
        "krellbot.application.forecast_estimate:digest",
        "krellbot.application.experiment_export:export",
        "krellbot.application.experiment_verifier:record",
        "krellbot.application.global_loss:_validate",
        "krellbot.application.global_loss:_policy",
        "krellbot.execution.family_risk:validate_change",
        "krellbot.application.exposure:family_report",
    } <= reached


@pytest.mark.parametrize(
    ("start", "write"),
    [
        ("krellbot.api.paper_loss:_reply", "krellbot.application.live_gate:check_paper_loss"),
        ("krellbot.api.paper_loss:_reply", "krellbot.application.global_loss:save"),
        ("krellbot.api.paper_loss:_reply", "krellbot.application.live_gate:_advance"),
        ("krellbot.api.risk:_family_response", "krellbot.execution.family_risk:change"),
        ("krellbot.api.predictions:register", "krellbot.application.watchlist:change_watchlist"),
        ("krellbot.api.predictions:register", "krellbot.application.forecasts:ForecastRegistry.declare"),
        ("krellbot.api.predictions:register", "krellbot.application.forecast_split:FrozenSplit.lock"),
        ("krellbot.api.predictions:register", "krellbot.application.forecast_split:FrozenSplit.reveal"),
        ("krellbot.agent.core:_paper_arm", "krellbot.run:arm_pack"),
    ],
)
def test_the_reach_check_finds_each_write_from_the_route_that_makes_it(source, start, write):
    assert write in source.reach([start])[0]


def test_the_reach_check_names_a_write_called_through_an_object_it_cannot_type(source):
    # The estimate route's registry arrives as a parameter, so its declare is seen by name.
    assert "declare" in source.reach(["krellbot.application.forecast_estimate:estimate"])[1]


# ---- offered to MCP clients only --------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_mcp_clients_list_four_closed_read_drafts_that_krell_is_not_sent(home, mode):
    async def body(client):
        return {tool.name: tool for tool in (await client.list_tools()).tools}

    listed = _with_client(home, body, mode=mode)
    specs = {spec.name: spec for spec in build_agent_core(home).specs(CURSOR)}

    assert DRAFT_TOOLS == DRAFTS
    for name in DRAFTS:
        assert (specs[name].effect, specs[name].actors) == ("read", frozenset({"mcp"}))
        assert listed[name].input_schema["additionalProperties"] is False
    assert not set(DRAFTS) & {spec.name for spec in build_agent_core(home).specs(KRELL)}


def test_krells_tool_listing_is_byte_for_byte_what_it_is_without_the_drafts(home, monkeypatch):
    def listing() -> bytes:
        specs = build_agent_core(home).specs(KRELL)
        return json.dumps([[spec.name, spec.description, spec.input_schema] for spec in specs]).encode()

    sent = listing()
    monkeypatch.setattr(tools_workstation, "draft_specs", lambda: ())

    assert listing() == sent


def test_the_smoke_and_docs_name_the_four_drafts_after_the_five_reads():
    documented = _smoke().MCP_DOCUMENTED_TOOLS
    after = documented.index("why_different") + 1
    assert documented[after : after + 4] == DRAFTS
    assert _smoke().MCP_WORKSTATION_TOOLS[-4:] == DRAFTS
    doc = (REPO / "docs" / "mcp.md").read_text(encoding="utf-8")
    rows = re.findall(r"^\| `(draft_[a-z_]+)` \| read \|", doc, re.MULTILINE)
    assert tuple(rows) == DRAFTS
    flat = " ".join(doc.split())
    assert "Why different? has nothing to draft" in flat


def test_a_bundle_whose_mcp_server_leaves_out_a_draft_fails_the_handshake(tmp_path):
    module, argv, call, record, _ = _handshake(tmp_path, "ok")
    listed = [tool for tool in module.MCP_DOCUMENTED_TOOLS if tool != "draft_paper_risk"]
    script = Path(argv[1])
    script.write_text(_FAKE_SERVER.format(mode="ok", tools=listed, record=str(record)), encoding="utf-8")

    message = _expect_failure(module, [sys.executable, str(script)], call)

    assert "did not list the documented tools ['draft_paper_risk']" in message


# ---- frozen or not, nothing changes ------------------------------------------------------------------------------


def _files(home: Path) -> dict[str, bytes | None]:
    """Every path under ``home`` and each file's bytes, except the journal the core appends its audit record to."""
    return {
        path.relative_to(home).as_posix(): path.read_bytes() if path.is_file() else None
        for path in sorted(home.rglob("*"))
        if path.relative_to(home).parts[0] != "journal"
    }


def _never(name: str):
    def called(*_args, **_kwargs):
        raise AssertionError(f"a draft called {name}")

    return called


def _calls(families: int) -> list[tuple[str, dict]]:
    now = time.time_ns() // 1_000_000
    estimate = {
        "provider": "kalshi",
        "market_id": "RAIN-1",
        "cases": 30,
        "yes": 9,
        "source": "Thirty earlier releases in my sheet",
        "as_of_ms": now - 1000,
        "expires_at_ms": now + DAY,
    }
    files = {"pack": json.dumps(_pack()), "data": json.dumps(candles())}
    loss = {"revision": 1, "limits": {"pUSD": "50"}, "max_age_seconds": 60}
    return [
        (
            "draft_watchlist",
            {
                "entries": [
                    {"action": "save", "provider": "kalshi", "market_id": "SNOW-2"},
                    {"action": "remove", "provider": "kalshi", "market_id": "RAIN-1"},
                    {"action": "save", "provider": "polymarket", "market_id": "RAIN-1"},
                ]
            },
        ),
        ("draft_forecast", estimate),
        ("draft_forecast", {**estimate, "yes": 31}),
        ("draft_experiment", {"source": "rehearsal"}),
        ("draft_experiment", {"source": "spot", **files, **SPOT}),
        ("draft_experiment", {"source": "event"}),
        ("draft_paper_risk", {"loss": loss}),
        ("draft_paper_risk", {"loss": {**loss, "revision": 0}}),
        ("draft_paper_risk", {"loss": {**loss, "limits": {"pUSD": "0"}}}),
        ("draft_paper_risk", {"families": {"revision": families, "limits": []}}),
        ("draft_paper_risk", {"families": {"revision": families - 1, "limits": [LINK]}}),
        ("draft_paper_risk", {"families": {"revision": families, "limits": [{"events": ["kalshi:EARLY"]}]}}),
    ]


@pytest.mark.parametrize("frozen", [False, True], ids=["not frozen", "frozen"])
def test_each_draft_leaves_every_file_and_the_freeze_as_they_were(home, monkeypatch, frozen):
    watchlist.change_watchlist(home, {"action": "save", "provider": "kalshi", "market_id": "RAIN-1", "title": "Rain?"})
    global_loss.save(home, {"revision": 0, "limits": {"pUSD": "100"}, "max_age_seconds": 300})
    families = save_family_limits(home, 0, [LINK])
    if frozen:
        live_gate.engage_kill(home, reason="private freeze reason", now=7)
    calls = _calls(families)
    before, freeze = _files(home), live_gate.freeze_state(home)
    for owner, name in (
        (ForecastRegistry, "declare"),
        (forecast_estimate, "estimate"),
        (watchlist, "change_watchlist"),
        (global_loss, "save"),
        (live_gate, "check_paper_loss"),
        (family_risk, "change"),
        (FrozenSplit, "lock"),
        (FrozenSplit, "reveal"),
        (live_gate, "engage_kill"),
        (live_gate, "release_kill"),
        (live_gate, "_advance"),
        (run, "arm_pack"),
    ):
        monkeypatch.setattr(owner, name, _never(name))
    core = build_agent_core(home)

    results = [core.call(CURSOR, tool, params) for tool, params in calls]

    assert [result.get("code") or result.get("stale", result["ok"]) for result in results] == [
        True,
        True,
        "invalid_estimate",
        True,
        True,
        "invalid_request",
        False,
        True,
        "invalid_loss_policy",
        False,
        True,
        "invalid_family_limits",
    ]
    assert [entry["saved"] for entry in results[0]["entries"][:2]] == [False, True]
    assert _files(home) == before
    assert live_gate.freeze_state(home) == freeze and freeze.engaged is frozen
    assert not config.load_config(home).armed
    audit = [row["detail"] for row in read_agent_activity(home)]
    assert sorted(row["tool"] for row in audit) == sorted(tool for tool, _ in calls)
    assert {row["actor"] for row in audit} == {"mcp:cursor"}
    assert "private freeze reason" not in json.dumps(results)


def test_a_draft_registers_nothing_and_never_arms_on_an_empty_home(home):
    core = build_agent_core(home)

    for tool, params in _calls(1):
        core.call(CURSOR, tool, params)

    assert set(_files(home)) == set()
    assert not config.load_config(home).armed and not live_gate.freeze_state(home).engaged


def test_the_drafts_module_names_no_writer(source):
    tree = ast.parse((REPO / "src" / "krellbot" / "agent" / "tools_drafts.py").read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.update({node.module, *(f"{node.module}.{alias.name}" for alias in node.names)})
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
    for name in imported:
        parts = name.split(".")
        assert not (parts[:2] == ["krellbot", "api"] or parts[:2] == ["krellbot", "run"]), name
        assert not {"live_gate", "live_preflight", "forecast_split", "tools_change", "venues", "keys"} & set(parts), (
            name
        )
    assert tools_drafts.__doc__ and "Why different? has nothing to draft" in " ".join(tools_drafts.__doc__.split())
