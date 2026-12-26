"""Blocked entries and exits across a paged paper comparison, each with its input bar and the rule its code stands for.

The list is built from the holds the decision markers show, never from a second reading of the journal. Every
candle is synthetic fixture data and every fill a local simulation: none of it is live results or market
performance.
"""

import ast
import dataclasses
import datetime
import functools
import importlib
import inspect
import json
import sys
import types
from decimal import Decimal
from pathlib import Path

import pytest

import krellbot.run as kb_run
from krellbot import config as kb_config
from krellbot.application import paper_replay_compare as compare
from krellbot.application.comparison_refusals import REFUSALS_LISTED, RefusalQuery, list_refusals
from krellbot.application.paper import PaperService
from krellbot.application.paper_replay_compare import (
    CODE_TEXT,
    FIELD_CODES,
    GATE_TEXT,
    UNKNOWN_CODE_TEXT,
    ComparisonPage,
    project_replay_compare,
)
from krellbot.application.strategy_review import review
from krellbot.data import instruments
from krellbot.domain import protections
from krellbot.run import daily_loss
from krellbot.run import protections as run_protections
from krellbot.storage import live_marker  # noqa: F401 (its store errors are journaled codes too)
from krellbot.storage.database import StoreError
from krellbot.venues.base import VENUE_REFUSAL_CODES
from tests.test_ns06_api import _build_app
from tests.test_paper_run_fills_route import _seed_rules
from tests.test_paper_vs_replay_attribution import (
    HEADER,
    HOUR_MS,
    J10_BARS,
    J10_ROWS,
    SUI_PACK,
    SUI_ROWS,
    SUI_T0,
    _arm_eth,
    _eth_engine_run,
    _flat_until_entry,
    _get,
    _journal,
    _long_until_exit,
    _session,
    _store_dataset,
    _tick,
    _tick_engine,
    _tree,
)

pytestmark = pytest.mark.usefixtures("fresh_keyring")

URL = "/api/v1/paper/replay-compare?venue=coinbase&pair=ETH-USD"


def _read(home: Path, query: RefusalQuery | None = None, *, start: int = 0, limit: int = 24, **market: str) -> dict:
    market = {"venue": "coinbase", "pair": "ETH-USD", **market}
    body = project_replay_compare(home, page=ComparisonPage(start, limit), refusal_query=query, **market)
    assert body is not None and body["status"] == "compared", body and body["unavailable"]
    return body


def _held(body: dict) -> list[dict]:
    return body["comparison"]["refusals"]["items"]


# ---- every code has a rule ----------------------------------------------------------------------------------------

# The fields of the tick record a paper tick journals a hold code in, besides the keys a one-key gate reads.
_FIELDS = ("intent_refused", "metadata_refusal", "entry_skipped")
# Source trees by module name. A test may put an edited tree here to check that the reader finds a new code.
_TREES: dict[str, ast.Module] = {}


def _store_codes() -> set[str]:
    pending, codes = [StoreError], set()
    while pending:
        error = pending.pop()
        codes.add(error.code)
        pending.extend(error.__subclasses__())
    return codes


# An exception's ``code`` is one of the closed set its class names.
_RAISED = {
    "StoreError": _store_codes,
    "InstrumentMetadataError": lambda: set(instruments.REFUSAL_CODES),
    "VenueRejectedError": lambda: set(VENUE_REFUSAL_CODES),
}


def _tree_of(module: types.ModuleType) -> ast.Module:
    if module.__name__ not in _TREES:
        _TREES[module.__name__] = ast.parse(Path(inspect.getfile(module)).read_text(encoding="utf-8"))
    return _TREES[module.__name__]


def _definition(module: types.ModuleType, name: str) -> ast.FunctionDef:
    (found,) = [node for node in _tree_of(module).body if isinstance(node, ast.FunctionDef) and node.name == name]
    return found


@dataclasses.dataclass
class _Scope:
    """Where source is read: its module, the function around it (none for a default), and the call's arguments."""

    module: types.ModuleType
    function: ast.FunctionDef | None
    bound: dict = dataclasses.field(default_factory=dict)  # parameter -> (argument, the caller's scope)

    def where(self, node: ast.AST) -> str:
        return f"{self.module.__name__} line {node.lineno}"


@functools.cache
def _own(function: ast.FunctionDef | None) -> tuple[ast.AST, ...]:
    """The nodes of ``function``, without those of the functions, lambdas and classes nested in it."""
    found, pending = [], list(function.body) if function is not None else []
    while pending:
        node = pending.pop()
        found.append(node)
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            pending.extend(ast.iter_child_nodes(node))
    return tuple(found)


@functools.cache
def _parents(function: ast.FunctionDef | None) -> dict[ast.AST, ast.AST]:
    return {child: parent for parent in _own(function) for child in ast.iter_child_nodes(parent)}


def _parameters(function: ast.FunctionDef | None) -> dict[str, ast.arg]:
    if function is None:
        return {}
    args = function.args
    return {arg.arg: arg for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg] if arg}


@functools.cache
def _assigned(name: str, function: ast.FunctionDef | None) -> tuple[tuple[ast.expr, int | str | None], ...]:
    """Each value ``function`` gives its local ``name``: (value, its place in a tuple target, or "each" in a loop)."""
    found: list[tuple[ast.expr, int | str | None]] = []
    for node in _own(function):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                places = enumerate(target.elts) if isinstance(target, (ast.Tuple, ast.List)) else [(None, target)]
                found += [
                    (node.value, place) for place, part in places if isinstance(part, ast.Name) and part.id == name
                ]
        elif isinstance(node, ast.AnnAssign) and node.value is not None and ast.unparse(node.target) == name:
            found.append((node.value, None))
        elif isinstance(node, ast.For) and ast.unparse(node.target) == name:
            found.append((node.iter, "each"))
    # Any other way to set it (``+=``, ``:=``, ``with ... as``, a starred or looped tuple) is one this reader cannot.
    comprehended = {
        id(part) for node in _own(function) if isinstance(node, ast.comprehension) for part in ast.walk(node.target)
    }
    stored = [
        node
        for node in _own(function)
        if isinstance(node, ast.Name)
        and node.id == name
        and isinstance(node.ctx, ast.Store)
        and id(node) not in comprehended
    ]
    assert len(stored) == len(found), (
        f"{name} is set in a way this test cannot read: lines {[n.lineno for n in stored]}"
    )
    return tuple(found)


def _module_value(node: ast.expr, scope: _Scope) -> object:
    """The module-level object a name or dotted name stands for: a constant, a module or a function."""
    if isinstance(node, ast.Attribute):
        return getattr(_module_value(node.value, scope), node.attr)
    assert isinstance(node, ast.Name), f"{scope.where(node)}: {ast.unparse(node)}"
    assert node.id not in _parameters(scope.function) and not _assigned(node.id, scope.function), ast.unparse(node)
    return getattr(scope.module, node.id)


def _key(node: ast.expr, scope: _Scope) -> str | None:
    """The key a subscript or a dict entry names, or ``None`` for one only known at run time (an armed pack's id)."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    try:
        value = _module_value(node, scope)
    except (AssertionError, AttributeError):
        return None
    return value if isinstance(value, str) else None


def _matches(stored: str | None, wanted: str | None) -> bool:
    return stored is None or wanted is None or stored == wanted


def _live_only(node: ast.AST, function: ast.FunctionDef) -> bool:
    """Whether ``node`` runs only under ``if armed.mode == "live"``: the comparison reads paper ticks alone."""
    parents = _parents(function)
    while node in parents:
        node, child = parents[node], node
        if isinstance(node, ast.If) and child in node.body:
            both = isinstance(node.test, ast.BoolOp) and isinstance(node.test.op, ast.And)
            if "armed.mode == 'live'" in [ast.unparse(test) for test in (node.test.values if both else [node.test])]:
                return True
    return False


@functools.cache
def _stores(name: str, function: ast.FunctionDef | None) -> tuple[tuple[ast.expr, ast.expr], ...]:
    """What ``function`` stores in its dict ``name``: (key, value) for each ``name[key] = value`` and setdefault."""
    found = []
    for node in _own(function):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Subscript) and ast.unparse(target.value) == name:
                    found.append((node, target.slice, node.value))
        elif isinstance(node, ast.Call) and ast.unparse(node.func) == f"{name}.setdefault":
            found.append((node, node.args[0], node.args[1]))
        else:
            filled = isinstance(node, ast.Call) and ast.unparse(node.func) in (f"{name}.update", f"{name}.__setitem__")
            if filled or (isinstance(node, ast.AugAssign) and ast.unparse(node.target) == name):
                raise AssertionError(f"line {node.lineno} fills {name} in a way this test cannot read")
    return tuple((key, value) for node, key, value in found if not _live_only(node, function))


def _appended(name: str, scope: _Scope) -> list[ast.expr]:
    """The items of the list ``name``: those it is made with and those appended to it."""
    items: list[ast.expr] = []
    for value, place in _assigned(name, scope.function):
        assert place is None and isinstance(value, (ast.List, ast.Tuple)), f"{scope.where(value)}: {name}"
        items += value.elts
    for node in _own(scope.function):
        if isinstance(node, ast.Call) and ast.unparse(node.func) == f"{name}.append":
            items.append(node.args[0])
        elif isinstance(node, ast.Call) and ast.unparse(node.func) in (f"{name}.extend", f"{name}.insert"):
            raise AssertionError(f"{scope.where(node)} fills {name} in a way this test cannot read")
    return items


class _Codes:
    """The string codes an expression in Krellbot's source can take, read from that source alone.

    It reads without following control flow: a local takes every value its function gives it, a dict every value
    stored in it, and a call every value its function returns with the call's arguments for its parameters. ``None``,
    booleans, tuples and dicts are never codes, since the comparison reads only strings. Any other shape fails the
    test, so a new way to journal a code cannot slip past the rules.
    """

    def __init__(self) -> None:
        self.busy: set[tuple[int, str]] = set()

    def local(self, name: str, scope: _Scope, read) -> set[str]:
        """``read`` of each value the parameter or local ``name`` takes in ``scope``."""
        if name in scope.bound:
            argument, caller = scope.bound[name]
            return read(argument, caller)
        assert name not in _parameters(scope.function), f"{scope.where(scope.function)}: no call binds {name}"
        if (id(scope), name) in self.busy:
            return set()  # a value made from itself adds no code of its own
        self.busy.add((id(scope), name))
        try:
            return set().union(set(), *(read(value, scope, place) for value, place in _assigned(name, scope.function)))
        finally:
            self.busy.discard((id(scope), name))

    def of(self, node: ast.expr, scope: _Scope, place: int | str | None = None) -> set[str]:
        """Every string ``node`` can be, or its item at ``place`` (a tuple's position, or "each" of a loop)."""
        if place == "each":
            items = _module_value(node, scope)
            assert isinstance(items, (tuple, frozenset)) and all(isinstance(item, str) for item in items), place
            return set(items)
        if place is not None:
            assert isinstance(node, ast.Call), f"{scope.where(node)}: a tuple this test cannot read"
            returned = self.returns(node, scope)
            assert all(isinstance(value, ast.Tuple) for value, _inner in returned), f"{scope.where(node)}: not a tuple"
            return set().union(*(self.of(value.elts[place], inner) for value, inner in returned))
        if isinstance(node, ast.Constant):
            return {node.value} if isinstance(node.value, str) else set()
        if isinstance(node, (ast.Tuple, ast.List, ast.Dict)):
            return set()
        if isinstance(node, ast.BoolOp):
            return set().union(*(self.of(value, scope) for value in node.values))
        if isinstance(node, ast.IfExp):
            return self.of(node.body, scope) | self.of(node.orelse, scope)
        if isinstance(node, ast.Attribute) and node.attr == "code" and isinstance(node.value, ast.Name):
            raised = self.raised(node, scope)
            if raised is not None:
                return raised
        if isinstance(node, ast.Name) and (
            node.id in scope.bound or node.id in _parameters(scope.function) or _assigned(node.id, scope.function)
        ):
            return self.local(node.id, scope, self.of)
        if isinstance(node, (ast.Name, ast.Attribute)):
            value = _module_value(node, scope)
            assert isinstance(value, str), f"{scope.where(node)}: {ast.unparse(node)} is not a code"
            return {value}
        if isinstance(node, ast.Subscript):
            return self.stored(node.value, _key(node.slice, scope), scope)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get":
            default = self.of(node.args[1], scope) if len(node.args) > 1 else set()
            return self.stored(node.func.value, _key(node.args[0], scope), scope) | default
        if isinstance(node, ast.Call):
            return set().union(*(self.of(value, inner) for value, inner in self.returns(node, scope)))
        raise AssertionError(f"{scope.where(node)} journals a hold code no rule names yet: {ast.unparse(node)}")

    def stored(self, node: ast.expr, key: str | None, scope: _Scope, place: int | str | None = None) -> set[str]:
        """Every string stored under ``key`` (``None``: any key) in each dict ``node`` can be."""
        assert place is None, f"{scope.where(node)}: a dict from a tuple or a loop"
        if isinstance(node, ast.Dict):
            codes = set()
            for name, value in zip(node.keys, node.values):
                if name is None:  # ``**spread``
                    codes |= self.stored(value, key, scope)
                elif _matches(_key(name, scope), key):
                    codes |= self.of(value, scope)
            return codes
        if isinstance(node, ast.Constant) and node.value is None:
            return set()
        if isinstance(node, ast.IfExp):
            return self.stored(node.body, key, scope) | self.stored(node.orelse, key, scope)
        if isinstance(node, ast.Name) and not (
            node.id in scope.bound or node.id in _parameters(scope.function) or _assigned(node.id, scope.function)
        ):
            table = _module_value(node, scope)
            assert isinstance(table, dict), f"{scope.where(node)}: {node.id} is not a dict"
            return {value for name, value in table.items() if _matches(name, key) and isinstance(value, str)}
        if isinstance(node, ast.Name):
            codes = self.local(node.id, scope, lambda value, inner, place=None: self.stored(value, key, inner, place))
            for name, value in _stores(node.id, scope.function):
                if _matches(_key(name, scope), key):
                    codes |= self.of(value, scope)
            return codes
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Name)
            and isinstance(node.slice, ast.Constant)
        ):
            # An item of a list: any item it is made with or given.
            return set().union(*(self.stored(item, key, scope) for item in _appended(node.value.id, scope)))
        if isinstance(node, ast.Call):
            return set().union(*(self.stored(value, key, inner) for value, inner in self.returns(node, scope)))
        raise AssertionError(f"{scope.where(node)} journals a record this test cannot read: {ast.unparse(node)}")

    def raised(self, node: ast.Attribute, scope: _Scope) -> set[str] | None:
        """The codes of the exception ``node.value`` names, by its handler's or its parameter's class; else None."""
        name = node.value.id
        parents = _parents(scope.function)
        at = node
        while at in parents:
            at = parents[at]
            if isinstance(at, ast.ExceptHandler) and at.name == name:
                return _RAISED[ast.unparse(at.type)]()
        parameter = _parameters(scope.function).get(name)
        if parameter is not None and parameter.annotation is not None:
            return _RAISED[ast.unparse(parameter.annotation)]()
        return None

    def returns(self, call: ast.Call, scope: _Scope) -> list[tuple[ast.expr, _Scope]]:
        """What the function ``call`` names returns, each with the call's arguments bound to its parameters."""
        target = None
        if isinstance(call.func, ast.Name):
            # A function the caller imports in its own body, or one of its module.
            for node in _own(scope.function):
                if isinstance(node, ast.ImportFrom):
                    for alias in node.names:
                        if (alias.asname or alias.name) == call.func.id:
                            module = importlib.import_module(
                                "." * node.level + (node.module or ""), scope.module.__package__
                            )
                            target = getattr(module, alias.name)
        if target is None:
            target = _module_value(call.func, scope)
        assert inspect.isfunction(target), f"{scope.where(call)}: {ast.unparse(call.func)} is not a function"
        module = sys.modules[target.__module__]
        definition = _definition(module, target.__name__)
        args = definition.args
        positional = [*args.posonlyargs, *args.args]
        assert not any(isinstance(arg, ast.Starred) for arg in call.args), ast.unparse(call)
        assert all(keyword.arg for keyword in call.keywords), ast.unparse(call)
        bound = {parameter.arg: (value, scope) for parameter, value in zip(positional, call.args)}
        bound |= {keyword.arg: (keyword.value, scope) for keyword in call.keywords}
        # A parameter left out takes its default, read in the function's module.
        defaults = [*zip(positional[len(positional) - len(args.defaults) :], args.defaults)]
        for parameter, default in [*defaults, *zip(args.kwonlyargs, args.kw_defaults)]:
            if default is not None:
                bound.setdefault(parameter.arg, (default, _Scope(module, None)))
        inner = _Scope(module, definition, bound)
        return [(node.value, inner) for node in _own(definition) if isinstance(node, ast.Return) and node.value]


def _tick_hold_codes() -> dict[str, set[str]]:
    """Every code ``run.tick`` can journal in each hold field of the tick record the comparison reads.

    It starts from the record's dict literal, so a code written there, in a dict spread into it, or in a local, a
    dict or a function's return value that feeds it is found, however deep. A hold only a live arm records is left
    out: the comparison reads paper ticks.
    """
    tick = _Scope(kb_run, _definition(kb_run, "tick"))
    (record,) = [
        node
        for node in _own(tick.function)
        if isinstance(node, ast.Dict)
        and {"intent_refused", "metadata_refusal"} <= {_key(k, tick) for k in node.keys if k}
    ]
    codes = _Codes()
    return {field: codes.stored(record, field, tick) for field in _FIELDS}


def _comparison_hold_codes() -> set[str]:
    """The journal keys the comparison's one-key gates read, and the replay's own holds."""
    tree = ast.parse(Path(inspect.getfile(compare)).read_text(encoding="utf-8"))
    codes = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in ("_entry_gate", "_exit_gate"):
            for ret in ast.walk(node):
                if isinstance(ret, ast.Return) and isinstance(ret.value, ast.Tuple):
                    code = ret.value.elts[1]
                    if isinstance(code, ast.Constant):
                        codes.add(code.value)
        elif (
            isinstance(node, ast.Call) and ast.unparse(node.func) == "_hold" and isinstance(node.args[2], ast.Constant)
        ):
            codes.add(node.args[2].value)
    return codes


def test_every_code_a_paper_tick_or_the_replay_records_as_a_hold_has_one_plain_rule() -> None:
    journaled = _tick_hold_codes()
    assert {"store_busy", "daily_loss_limit", "loss_limit_unavailable", "cooldown", "same_bar_stop"} <= journaled[
        "intent_refused"
    ]
    assert {"protection_state_unreadable", "closed_trade_unverified", "insufficient_funds"} <= journaled[
        "intent_refused"
    ]
    assert "metadata_stale" in journaled["metadata_refusal"] and "insufficient_cash" in journaled["entry_skipped"]
    # A code reads its rule only from a field that can record it.
    assert {field: set(codes) for field, codes in FIELD_CODES.items()} == journaled
    comparison = _comparison_hold_codes()
    assert {"kill_switch", "exits_pending", "stop_bar", "entry_not_funded"} <= comparison
    required = set().union(comparison, *journaled.values())
    # A code shipped without a rule fails here; so does a rule for a code nothing journals (a typo).
    assert sorted(required - set(CODE_TEXT)) == []
    assert sorted(set(CODE_TEXT) - required) == []
    for code, text in CODE_TEXT.items():
        assert text.endswith(".") and text != UNKNOWN_CODE_TEXT, code
        assert "_" not in text, code
    # The daily loss limit keeps the words its marker already reads.
    assert CODE_TEXT["daily_loss_limit"] == GATE_TEXT["daily_loss"] == "The daily loss limit held new entries."


@pytest.mark.parametrize(
    ("module", "anchor", "edit", "field"),
    [
        # A code written in the record itself, or in a dict spread into it.
        (
            kb_run,
            '"metadata_refusal": metadata_refusal,',
            '"metadata_refusal": metadata_refusal or "new",',
            "metadata_refusal",
        ),
        (kb_run, "entry_skipped: dict = {}", 'entry_skipped: dict = {ENTRY_SKIPPED_KEY: "new"}', "entry_skipped"),
        # A daily loss code the loss check returns, and a protection's reason.
        (
            daily_loss,
            "return CODE_DAILY_LOSS_LIMIT, None",
            'return CODE_DAILY_LOSS_LIMIT or "new", None',
            "intent_refused",
        ),
        (run_protections, "return unknown()", 'return unknown("new")', "intent_refused"),
        (protections, '"reason": UNVERIFIED}', '"reason": UNVERIFIED or "new"}', "intent_refused"),
        # A local of the same name in another function is not the tick's, so nothing changes.
        (kb_run, "\ndef _venue_refused(", "\ndef _elsewhere():\n    cleared = object()\n\n\ndef _venue_refused(", None),
    ],
)
def test_the_rule_check_finds_a_new_code_wherever_the_tick_journals_it(
    monkeypatch, module: types.ModuleType, anchor: str, edit: str, field: str | None
) -> None:
    before = _tick_hold_codes()
    source = Path(inspect.getfile(module)).read_text(encoding="utf-8")
    assert source.count(anchor) == 1, anchor
    monkeypatch.setitem(_TREES, module.__name__, ast.parse(source.replace(anchor, edit)))

    after = _tick_hold_codes()

    assert after == {name: before[name] | ({"new"} if name == field else set()) for name in _FIELDS}


# ---- each block, with its input bar and rule ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fields", "code", "rule"),
    [
        ({"kill_switch": True, "entries_paused": True}, "kill_switch", "kill_switch"),
        ({"entries_paused": True}, "entries_paused", "entries_paused"),
        ({"entries_blocked": True}, "entries_blocked", "license"),
        ({"intent_refused": "daily_loss_limit"}, "daily_loss_limit", "daily_loss"),
        ({"intent_refused": "loss_limit_unavailable"}, "loss_limit_unavailable", "daily_loss"),
        ({"intent_refused": "ownership_ambiguous"}, "ownership_ambiguous", "ownership_ambiguous"),
        ({"intent_refused": "store_full"}, "store_full", "intent_refused"),
        ({"intent_refused": "cooldown"}, "cooldown", "intent_refused"),
        ({"metadata_refusal": "metadata_stale"}, "metadata_stale", "instrument_metadata"),
        ({"entry_skipped": "minimum_not_met"}, "minimum_not_met", "entry_skipped"),
        ({"entry_skipped": "insufficient_cash"}, "insufficient_cash", "entry_skipped"),
        ({"exits_held_by": ["unlinked-sell"]}, "exits_held_by", "exits_held"),
        ({"exits_pending": ["earlier-exit"]}, "exits_pending", "exit_pending"),
        ({"intent_refused": "stop_cancel_failed"}, "stop_cancel_failed", "intent_refused"),
    ],
)
def test_a_held_decision_lists_its_input_bar_and_the_rule_its_code_stands_for(
    home: Path, fields: dict, code: str, rule: str
) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    exiting = any(key.startswith("exits_") for key in fields) or code == "stop_cancel_failed"
    _journal(home, *(_long_until_exit if exiting else _flat_until_entry)(armed, **fields))
    index = 10 if exiting else 4
    before = _tree(home)

    body = _read(home)

    assert _tree(home) == before
    (item,) = _held(body)
    assert item == {
        "index": index,
        "bar_ts": J10_BARS[index],
        "class": "signal_gated",
        "source": "paper",
        "signal": "exit" if exiting else "entry",
        "code": code,
        "rule": rule,
        "text": CODE_TEXT[code],
    }
    # The marker on that bar reads the same code, rule and words, and so do the bar's reason and gate.
    row = body["bars"][index]
    (marker,) = [m for m in row["markers"] if m["kind"] == "refusal"]
    assert (marker["action"], marker["rule"], marker["text"]) == (code, rule, item["text"])
    assert row["reason"] == row["gate"]["text"] == item["text"]


@pytest.mark.parametrize(
    ("held", "text"),
    [
        ({"intent_refused": "cooldown"}, CODE_TEXT["cooldown"]),
        ({"intent_refused": "venue_said_no"}, UNKNOWN_CODE_TEXT),
    ],
)
def test_a_held_bar_reads_one_sentence_in_its_reason_its_gate_and_its_marker(home: Path, held: dict, text: str) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    _journal(home, *_flat_until_entry(armed, **held))

    row = _read(home)["bars"][4]

    (marker,) = [m for m in row["markers"] if m["kind"] == "refusal"]
    assert row["reason"] == row["gate"]["text"] == marker["text"] == text
    # The newest-1,000 view keeps its gate's words.
    whole = project_replay_compare(home, venue="coinbase", pair="ETH-USD")
    (unpaged,) = [bar for bar in whole["bars"] if bar["bar_ts"] == J10_BARS[4]]
    assert unpaged["reason"] == unpaged["gate"]["text"] == GATE_TEXT["intent_refused"]


def test_a_bar_where_the_runs_differ_keeps_its_own_reason_beside_paper_s_hold(home: Path) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    _journal(home, *_flat_until_entry(armed, intent_refused="cooldown"), _tick(armed, 5, "entry", entries_paused=True))

    row = _read(home)["bars"][5]

    assert (row["class"], row["side"], row["gate"]) == ("decision_differs", None, None)
    assert [m["text"] for m in row["markers"] if m["kind"] == "refusal"] == [CODE_TEXT["entries_paused"]]
    whole = project_replay_compare(home, venue="coinbase", pair="ETH-USD")
    (unpaged,) = [bar for bar in whole["bars"] if bar["bar_ts"] == J10_BARS[5]]
    assert row["reason"] == unpaged["reason"] != CODE_TEXT["entries_paused"]


def _sui_stop_then_re_entry(home: Path) -> int:
    """Engine ticks where paper buys again on the bar its stop fills; the replay takes no entry there (bar 3)."""
    _seed_rules(home, "kraken", "SUIUSD", "SUI", "USD", price_increment="0.0001")
    path = home / "sui.json"
    path.write_text(json.dumps(SUI_PACK), encoding="utf-8")
    assert PaperService(home=home).arm(path, venue="kraken", mode="paper", paper_balance=Decimal(1000)).ok
    for count in range(1, len(SUI_ROWS)):
        _tick_engine(home, "kraken", HEADER, SUI_ROWS[:count])
    _store_dataset(home, SUI_ROWS, venue="kraken", pair="SUIUSD")
    return 3


def _eth_entry_the_replay_cannot_fund(home: Path) -> int:
    """Engine ticks where paper buys on bar 4 and the replay, with almost no cash, sizes nothing."""
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    config = kb_config.load_config(home)
    config.armed[0].starting_cash = Decimal("0.00001")
    kb_config.save_config(home, config)
    return 4


@pytest.mark.parametrize(
    ("setup", "market", "text"),
    [
        (
            _sui_stop_then_re_entry,
            {"venue": "kraken", "pair": "SUIUSD"},
            "The replay takes no new entry on the bar its stop fills.",
        ),
        (_eth_entry_the_replay_cannot_fund, {}, "The replay could not fund the entry: its sized quantity was zero."),
    ],
)
def test_a_bar_the_replay_held_reads_the_replay_s_own_sentence(home: Path, setup, market: dict, text: str) -> None:
    index = setup(home)

    body = _read(home, **market)

    row = body["bars"][index]
    (marker,) = [m for m in row["markers"] if m["kind"] == "refusal"]
    (item,) = [i for i in _held(body) if i["index"] == index]
    assert (row["side"], marker["source"], item["source"]) == ("replay", "replay", "replay")
    assert row["reason"] == marker["text"] == item["text"] == text
    assert row["gate"] is None or row["gate"]["text"] == text


@pytest.mark.parametrize(
    "held",
    [
        {"intent_refused": "stop_bar"},
        {"intent_refused": "entries_paused"},
        {"metadata_refusal": "cooldown"},
        {"entry_skipped": "metadata_stale"},
    ],
)
def test_a_code_reads_its_rule_only_from_a_field_that_can_record_it(home: Path, held: dict) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    _journal(home, *_flat_until_entry(armed, **held))

    body = _read(home)

    (item,) = _held(body)
    row = body["bars"][4]
    (marker,) = [m for m in row["markers"] if m["kind"] == "refusal"]
    assert (item["code"], item["text"]) == ("unknown", UNKNOWN_CODE_TEXT)
    assert (marker["action"], marker["text"]) == ("unknown", UNKNOWN_CODE_TEXT)
    assert row["reason"] == row["gate"]["text"] == UNKNOWN_CODE_TEXT


def test_an_unknown_code_from_another_version_reads_as_unknown_never_as_its_gates_rule(home: Path) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    newer = {"entry_skipped": "budget_exhausted"}
    _journal(
        home,
        *_flat_until_entry(armed, **newer),
        _tick(armed, 5, "entry", intent_refused="Venue said: <b>no</b>"),
    )

    body = _read(home)

    first, second = _held(body)
    assert (first["index"], first["code"], first["rule"], first["text"]) == (
        4,
        "unknown",
        "entry_skipped",
        UNKNOWN_CODE_TEXT,
    )
    assert (second["index"], second["code"], second["text"]) == (5, "unknown", UNKNOWN_CODE_TEXT)
    # Never the gate's own reasons ("not enough cash, or below the venue minimum"), and the marker reads the same code.
    (marker,) = [m for m in body["bars"][4]["markers"] if m["kind"] == "refusal"]
    assert (marker["action"], marker["text"]) == ("unknown", UNKNOWN_CODE_TEXT)
    assert UNKNOWN_CODE_TEXT != GATE_TEXT["entry_skipped"]
    refusals = body["comparison"]["refusals"]
    assert refusals["facets"]["code"] == {"unknown": 2}
    markers = [row["markers"] for row in body["bars"]]
    for shown in (refusals, markers):
        assert "<b>" not in json.dumps(shown) and "budget_exhausted" not in json.dumps(shown)
    assert [i["index"] for i in _held(_read(home, RefusalQuery(code="unknown")))] == [4, 5]


# ---- honesty ------------------------------------------------------------------------------------------------------


def _entry_coid(armed: kb_config.ArmedPack, index: int) -> str:
    return kb_run.coid_for(
        pack_id=armed.pack_id,
        pack_version=armed.pack_version,
        venue=armed.venue,
        pair=armed.pair,
        bar_ts=J10_BARS[index],
        intent="entry",
    )


@pytest.mark.parametrize(
    ("case", "index", "cls"),
    [
        ("entry sent, no paper fill", 4, "signal_without_fill"),
        ("entry not sent, no gate journaled", 4, "unknown"),
        ("exit due, nothing sold", 10, "signal_without_fill"),
    ],
)
def test_a_missing_fill_alone_is_not_a_refusal(home: Path, case: str, index: int, cls: str) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    if case == "entry sent, no paper fill":
        _journal(home, *_flat_until_entry(armed, entry_coid=_entry_coid(armed, 4)))
    elif case == "entry not sent, no gate journaled":
        _journal(home, *_flat_until_entry(armed))
    else:
        _journal(home, *_long_until_exit(armed))

    body = _read(home)

    assert body["bars"][index]["class"] == cls
    assert body["comparison"]["refusals"]["total"] == 0 and _held(body) == []


def _arm_sui(home: Path) -> kb_config.ArmedPack:
    _seed_rules(home, "kraken", "SUIUSD", "SUI", "USD", price_increment="0.0001")
    path = home / "sui.json"
    path.write_text(json.dumps(SUI_PACK), encoding="utf-8")
    assert PaperService(home=home).arm(path, venue="kraken", mode="paper", paper_balance=Decimal(1000)).ok
    (armed,) = kb_config.load_config(home).armed
    _store_dataset(home, SUI_ROWS, venue="kraken", pair="SUIUSD")
    return armed


def test_a_paper_hold_and_a_replay_hold_on_one_bar_stay_two_entries(home: Path) -> None:
    """On bar 3 both stops fill. The backtest takes no entry on its stop's bar; paper's new buys were paused."""
    armed = _arm_sui(home)
    bars = [SUI_T0 + i * HOUR_MS for i in range(4)]

    def tick(index: int, reason: str, **fields: object) -> dict:
        return {**_tick(armed, 0, reason, **fields), "ts": armed.armed_at_ts + index + 1, "bar_ts": bars[index]}

    coid = kb_run.coid_for(
        pack_id=armed.pack_id,
        pack_version=armed.pack_version,
        venue="kraken",
        pair="SUIUSD",
        bar_ts=bars[1],
        intent="entry",
    )
    _journal(
        home,
        tick(0, "warmup"),
        tick(1, "entry", entry_qty="100", owned_qty_after="100", entry_coid=coid),
        tick(2, "entry", owned_qty_after="100"),
        tick(3, "entry", stop_qty="100", owned_qty_after="0", entries_paused=True),
    )

    body = _read(home, venue="kraken", pair="SUIUSD", limit=4)

    assert body["bars"][3]["class"] == "signal_gated" and body["bars"][3]["side"] == "paper"
    held = [(i["index"], i["source"], i["signal"], i["code"], i["rule"]) for i in _held(body)]
    assert held == [
        (3, "paper", "entry", "entries_paused", "entries_paused"),
        (3, "replay", "entry", "stop_bar", "stop_bar"),
    ]
    refusals = body["comparison"]["refusals"]
    assert (refusals["total"], refusals["bars"]) == (2, 1)
    assert refusals["facets"]["source"] == {"paper": 1, "replay": 1}
    markers = [(m["source"], m["action"]) for m in body["bars"][3]["markers"] if m["kind"] == "refusal"]
    assert markers == [("paper", "entries_paused"), ("replay", "stop_bar")]
    assert [i["source"] for i in _held(_read(home, RefusalQuery(source="replay"), venue="kraken", pair="SUIUSD"))] == [
        "replay"
    ]


def test_counts_agree_with_the_review_and_with_the_markers_on_every_listed_bar(home: Path) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    held = {"intent_refused": "daily_loss_limit"}
    _journal(home, *_flat_until_entry(armed, **held), _tick(armed, 5, "entry", entries_paused=True))

    body = _read(home)
    observed = review(home, "coinbase", "ETH-USD")["evidence"]["observed"]

    refusals = body["comparison"]["refusals"]
    assert observed == body["counts"]
    # Every bar the review counts as gated is listed, by the side and gate the count names.
    gated = [(i, row) for i, row in enumerate(body["bars"]) if row["class"] == "signal_gated"]
    assert len(gated) == body["counts"]["signal_gated"] == 1
    for index, row in gated:
        assert any(
            (item["index"], item["source"], item["rule"]) == (index, row["side"], row["gate"]["code"])
            for item in _held(body)
        )
    # Bar 5 is listed too: paper's own hold, on a bar the review counts as decisions differ.
    assert [(i["index"], i["class"]) for i in _held(body)] == [(4, "signal_gated"), (5, "decision_differs")]
    assert len({i["index"] for i in _held(body) if i["class"] == "signal_gated"}) == body["counts"]["signal_gated"]
    # The markers on the listed bars name exactly the listed holds.
    marked = [
        (index, m["source"], m["action"], m["rule"], m["text"])
        for index, row in enumerate(body["bars"])
        for m in row["markers"]
        if m["kind"] == "refusal"
    ]
    assert marked == [(i["index"], i["source"], i["code"], i["rule"], i["text"]) for i in _held(body)]
    assert refusals["total"] == len(marked)


def test_no_other_pack_market_mode_or_earlier_arm_is_listed(home: Path) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    held = {"intent_refused": "daily_loss_limit"}

    def elsewhere(**changes: object) -> dict:
        record = _tick(armed, 5, "entry", **held)
        detail = {**record["detail"], **changes.pop("detail", {})}
        return {**record, **changes, "detail": detail}

    _journal(
        home,
        *_flat_until_entry(armed),
        elsewhere(pack="another-pack"),
        elsewhere(detail={"pair": "BTC-USD"}),
        elsewhere(venue="kraken"),
        elsewhere(detail={"mode": "live"}),
        elsewhere(ts=armed.armed_at_ts - 10, bar_ts=J10_BARS[6]),
    )

    body = _read(home)

    assert _held(body) == [] and body["comparison"]["refusals"]["total"] == 0


# ---- the whole interval, filtered and bounded ---------------------------------------------------------------------


def test_blocks_on_every_page_are_listed_filtered_and_paged_and_the_answer_stays_bounded(home: Path) -> None:
    armed = _arm_eth(home)
    tail = [J10_BARS[-1] + HOUR_MS * i for i in range(1, 1005)]
    _store_dataset(home, J10_ROWS + [f"{ts},2200,2200,2200,2200,10" for ts in tail])
    paused = {"entries_paused": True}
    _journal(
        home,
        *_flat_until_entry(armed, intent_refused="daily_loss_limit"),
        _tick(armed, 5, "entry", metadata_refusal="metadata_stale"),
        *(
            {**_tick(armed, 23, "entry", **paused), "ts": armed.armed_at_ts + 100 + i, "bar_ts": ts}
            for i, ts in enumerate(tail)
        ),
    )

    # A page of the last bars: the early holds are still listed, by their absolute index.
    body = _read(home, start=1024, limit=4)
    refusals = body["comparison"]["refusals"]
    assert [row["bar_ts"] for row in body["bars"]] == tail[-4:]
    assert (refusals["total"], refusals["matching"], refusals["bars"]) == (1006, 1006, 1006)
    assert refusals["facets"] == {
        "source": {"paper": 1006, "replay": 0},
        "signal": {"entry": 1006, "exit": 0},
        "code": {"daily_loss_limit": 1, "entries_paused": 1004, "metadata_stale": 1},
    }
    assert refusals["filter"] == {"source": None, "signal": None, "code": None}
    assert [(i["index"], i["code"]) for i in refusals["items"][:2]] == [(4, "daily_loss_limit"), (5, "metadata_stale")]
    assert len(refusals["items"]) == REFUSALS_LISTED == 20
    assert refusals["page"] == {"start": 0, "limit": 20, "previous": None, "next": 20}
    # Bounded whatever the interval: 20 entries and one count per code.
    assert len(json.dumps(refusals)) < 9000

    stale = _read(home, RefusalQuery(code="metadata_stale"), start=1024, limit=4)["comparison"]["refusals"]
    assert [(i["index"], i["bar_ts"]) for i in stale["items"]] == [(5, J10_BARS[5])]
    assert (stale["matching"], stale["total"], stale["filter"]["code"]) == (1, 1006, "metadata_stale")
    assert stale["facets"] == refusals["facets"]
    assert _held(_read(home, RefusalQuery(source="replay"), limit=1)) == []
    assert _held(_read(home, RefusalQuery(signal="exit"), limit=1)) == []

    late = _read(home, RefusalQuery(code="entries_paused", start=1000), limit=1)["comparison"]["refusals"]
    assert [i["index"] for i in late["items"]] == list(range(1024, 1028))
    assert late["page"] == {"start": 1000, "limit": 20, "previous": 980, "next": None}
    past = _read(home, RefusalQuery(start=5000), limit=1)["comparison"]["refusals"]
    assert past["items"] == [] and past["page"] == {"start": 1006, "limit": 20, "previous": 986, "next": None}


def test_paging_never_goes_before_the_first_block_or_past_an_exact_last_page() -> None:
    rows = [{"bar_ts": index, "class": "signal_gated"} for index in range(40)]
    held = {"source": "paper", "signal": "entry", "action": "entries_paused", "rule": "entries_paused", "text": "Held."}

    def page(start: int) -> dict:
        return list_refusals(rows, [[held]] * 40, RefusalQuery(start=start), {"lines": 0, "files": 0})["page"]

    assert page(0) == {"start": 0, "limit": 20, "previous": None, "next": 20}
    assert page(5) == {"start": 5, "limit": 20, "previous": 0, "next": 25}
    assert page(20) == {"start": 20, "limit": 20, "previous": 0, "next": None}
    assert page(40) == {"start": 40, "limit": 20, "previous": 20, "next": None}


def test_a_journal_line_or_file_that_cannot_be_read_is_reported_with_the_list(home: Path) -> None:
    armed = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    _journal(home, *_flat_until_entry(armed, intent_refused="daily_loss_limit"))
    assert _read(home)["comparison"]["refusals"]["journal"] == {"lines": 0, "files": 0}

    month = datetime.datetime.fromtimestamp(armed.armed_at_ts, tz=datetime.timezone.utc).strftime("%Y-%m")
    with (home / "journal" / f"{month}.jsonl").open("a", encoding="utf-8") as fh:
        # A blank line holds no record, so only the torn one counts.
        fh.write('\n{"ts": 1, "kind": "tick", "detail": {"reason": "en\n')
    (home / "journal" / "9999-12.jsonl").mkdir()
    # A month before the arm cannot hold this run's ticks.
    (home / "journal" / "2000-01.jsonl").write_text("not json\n", encoding="utf-8")

    body = _read(home)

    assert body["comparison"]["refusals"]["journal"] == {"lines": 1, "files": 1}
    assert [i["index"] for i in _held(body)] == [4]


# ---- the route ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "query",
    [
        "start=0&limit=1&refusal_source=both",
        "start=0&limit=1&refusal_signal=hold",
        "start=0&limit=1&refusal_code=Daily-Loss",
        "start=0&limit=1&refusal_code=",
        "start=0&limit=1&refusal_code=" + "a" * 65,
        "start=0&limit=1&refusal_start=-1",
        "start=0&limit=1&refusal_start=" + "1" * 11,
        "start=0&limit=1&refusal_source=paper&refusal_source=replay",
        "refusal_source=paper",
    ],
)
def test_a_bad_refusal_filter_is_refused_before_any_evidence_is_read(home: Path, query: str) -> None:
    app = _build_app(home)
    assert _get(app, URL + "&" + query, session=None) == (403, {"detail": "session required"})
    status, body = _get(app, URL + "&" + query, session=_session(app))
    assert status == 400 and body["code"] == "invalid_refusal_filter"


def test_the_route_serves_a_filtered_page_of_blocks(home: Path) -> None:
    _eth_engine_run(home, paused=(4,))
    _store_dataset(home, J10_ROWS)
    app = _build_app(home)
    session = _session(app)
    before = _tree(home)

    status, body = _get(app, URL + "&start=0&limit=1&refusal_code=entries_paused&refusal_signal=entry", session=session)

    assert status == 200 and len(body["bars"]) == 1
    refusals = body["comparison"]["refusals"]
    assert refusals["filter"] == {"source": None, "signal": "entry", "code": "entries_paused"}
    assert [(i["index"], i["code"], i["text"]) for i in refusals["items"]] == [
        (4, "entries_paused", CODE_TEXT["entries_paused"])
    ]
    status, unpaged = _get(app, URL, session=session)
    assert status == 200 and "comparison" not in unpaged
    assert _tree(home) == before
