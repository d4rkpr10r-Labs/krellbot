"""A pack may declare the numbers a sweep may vary, and lint checks every variant.

``parameters`` is an optional top-level list. Each entry names one number
literal inside ``indicators`` or ``risk`` by a dotted path, declares its type
(``integer`` or ``number``) and lists 1 to 8 values. Lint checks that the path
exists and holds a literal of that type, that the values are of that type,
distinct and strictly ascending, and that no path repeats. It then builds every variant, the full
cross-product of the declared values (at most 64), and runs ``lint.check`` on
each one. A failing variant refuses the pack, naming the parameter and value.

``parameters`` is metadata. It changes no backtest, paper tick or receipt
metric; it is part of the pack's identity (``pack_sha256``), like ``label``.
Packs without it lint, hash and run exactly as on main.

Every candle here is synthetic local data and every number a backtest
fixture, never market performance.
"""

from __future__ import annotations

import contextlib
import copy
import dataclasses
import hashlib
import io
import itertools
import json
from decimal import Decimal
from importlib import resources
from pathlib import Path

import jsonschema
import pytest

import krellbot.backtest.receipt as receipt_module
from krellbot.agent.actors import KRELL
from krellbot.agent.core import AgentToolCore
from krellbot.api.jobs import receipt_canonical_sha256
from krellbot.application import pack_library
from krellbot.application.paper import PaperService
from krellbot.application.research import ResearchService
from krellbot.application.strategy import StrategyDraftService
from krellbot.backtest.receipt import pack_sha256
from krellbot.pack import lint, load_pack
from krellbot.pack import parameters as pack_parameters
from krellbot.pack.model import Candle
from krellbot.run import tick
from krellbot.strategy_ir.v1 import strip_editor
from krellbot.venues.paper import PaperVenue, default_rules
from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app
from tests.test_research_batch_records_every_member import PINNED_DETAIL_DIGESTS
from tests.test_research_coverage_manifest import (
    PINNED_ENGINE_VERSION,
    PINNED_RECEIPT_DIGESTS,
    _assert_pinned_receipts,
    _determinism_cases,
)

REPO = Path(__file__).resolve().parent.parent

SWEEP = [
    {"path": "indicators.fast.len", "type": "integer", "values": [8, 12, 16]},
    {"path": "risk.stop.pct", "type": "number", "values": [2.5, 5]},
]


def _pack(**overrides) -> dict:
    pack = {
        "schema_version": 1,
        "id": "sweep-demo",
        "version": "1.0.0",
        "label": "Sweep demo",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {
            "fast": {"fn": "ema", "src": "close", "len": 12},
            "slow": {"fn": "sma", "src": "close", "len": 50},
            "pm": {"fn": "power_mean", "src": "close", "len": 10, "p": 2},
        },
        "entry": {"all": [["fast", "crosses_above", "slow"], ["close", ">", "pm"]]},
        "exit": ["fast", "crosses_below", "slow"],
        "risk": {"max_account_pct": 25, "stop": {"type": "pct", "pct": 5}},
        "markets": [{"venue": "kraken", "pair": "SUIUSD"}],
        "parameters": copy.deepcopy(SWEEP),
    }
    pack.update(overrides)
    return {key: value for key, value in pack.items() if value is not None}


def _declare(*entries: dict) -> dict:
    return _pack(parameters=list(entries))


def _entry(path: str, kind: str, values: list) -> dict:
    return {"path": path, "type": kind, "values": values}


def _fields(errors: list[dict]) -> list[str]:
    return [error["field"] for error in errors]


def _schema() -> dict:
    return json.loads(resources.files("krellbot.pack").joinpath("schema.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# 1. The shape
# ---------------------------------------------------------------------------


def test_a_pack_that_declares_parameters_passes_lint() -> None:
    assert lint.check(_pack()) == []


def test_parameters_are_optional() -> None:
    assert lint.check(_pack(parameters=None)) == []


def test_every_other_key_stays_closed() -> None:
    assert _fields(lint.check(_pack(leverage=3))) == ["leverage"]
    extra = _declare({**SWEEP[0], "step": 4})
    assert any("'step' was unexpected" in error["message"] for error in lint.check(extra))

    def closed(node: object) -> bool:
        if isinstance(node, dict):
            if ("properties" in node or "patternProperties" in node) and node.get("additionalProperties") is not False:
                return False
            return all(closed(value) for value in node.values())
        if isinstance(node, list):
            return all(closed(item) for item in node)
        return True

    schema = _schema()
    assert schema["additionalProperties"] is False
    assert closed(schema)
    assert "parameters" not in schema["required"]


def test_the_schema_and_the_grid_module_agree_on_the_limits() -> None:
    schema = _schema()
    listed = schema["properties"]["parameters"]
    entry = schema["$defs"]["parameter"]

    assert listed["items"] == {"$ref": "#/$defs/parameter"}
    assert (listed["minItems"], listed["maxItems"]) == (1, pack_parameters.MAX_PARAMETERS) == (1, 8)
    values = entry["properties"]["values"]
    assert (values["minItems"], values["maxItems"]) == (1, pack_parameters.MAX_VALUES) == (1, 8)
    assert tuple(entry["properties"]["type"]["enum"]) == pack_parameters.PARAMETER_TYPES
    assert entry["required"] == ["path", "type", "values"]


@pytest.mark.parametrize(
    "path",
    [
        "entry.all.0.2",
        "exit",
        "exit.0",
        "markets.0.pair",
        "id",
        "label",
        "timeframe",
        "schema_version",
        "mode.levels",
        "parameters.0.values",
        "indicators.*.len",
        "indicators.fast.*",
        "indicators..len",
        "indicators.fast",
        "indicators.fast.len.x",
        "indicators.fast[0]",
        "indicators.fast.0",
        "indicators/fast/len",
        "Indicators.fast.len",
        " indicators.fast.len",
        "risk",
        "risk.stop.pct.x",
        "risk.stop.stop.pct",
        "risk..pct",
        "../risk.stop.pct",
        "",
        "entry.all",
        "exit.any",
        "markets.pair",
        "mode.kind",
        "label.x",
    ],
)
def test_a_path_can_only_name_a_key_inside_indicators_or_risk(path: str) -> None:
    errors = lint.check(_declare(_entry(path, "integer", [2, 3])))

    # The schema's path pattern refuses it, not a later lookup in the pack.
    assert errors == [_pattern_refusal(path)]


def _pattern_refusal(path: str) -> dict:
    pattern = _schema()["$defs"]["parameter"]["properties"]["path"]["pattern"]
    return {"field": "parameters.0.path", "message": f"{path!r} does not match {pattern!r}"}


@pytest.mark.parametrize(
    "relative, path, holds_a_number",
    [
        ("src/krellbot/packs/modes/mode-grid.json", "mode.levels", True),
        ("src/krellbot/packs/modes/mode-grid.json", "mode.kind", False),
        ("src/krellbot/packs/modes/mode-rebalance.json", "mode.threshold_pct", True),
        ("src/krellbot/packs/modes/mode-rebalance.json", "mode.targets", False),
        ("src/krellbot/packs/modes/mode-dca.json", "mode.kind", False),
    ],
)
def test_a_shipped_mode_pack_cannot_declare_a_mode_key(relative: str, path: str, holds_a_number: bool) -> None:
    pack = json.loads((REPO / relative).read_text(encoding="utf-8"))
    assert lint.check(pack) == []
    # Where the key holds a number, only the pattern stands between it and a sweep.
    assert pack_parameters.is_number(pack_parameters.resolve(pack, path)) is holds_a_number

    errors = lint.check({**pack, "parameters": [_entry(path, "number", [5, 10, 20])]})

    assert errors == [_pattern_refusal(path)]


@pytest.mark.parametrize(
    "parameters",
    [
        [],
        [_entry("indicators.fast.len", "integer", [])],
        [_entry("indicators.fast.len", "integer", list(range(2, 11)))],
        [_entry("indicators.fast.len", "integer", ["12"])],
        [_entry("indicators.fast.len", "integer", [True])],
        [_entry("indicators.fast.len", "integer", [None])],
        [_entry("indicators.fast.len", "float", [12])],
        [{"path": "indicators.fast.len", "values": [12]}],
        [{"path": "indicators.fast.len", "type": "integer"}],
        [{"type": "integer", "values": [12]}],
        {"indicators.fast.len": [8, 12]},
        [_entry("indicators.fast.len", "integer", [8, 12])] * 9,
    ],
)
def test_the_schema_bounds_the_declaration(parameters) -> None:
    errors = lint.check(_pack(parameters=parameters))

    assert errors
    assert all(error["field"].startswith("parameters") for error in errors), errors


# ---------------------------------------------------------------------------
# 2. The declaration
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    ["indicators.medium.len", "indicators.fast.smooth", "indicators.slow.p", "risk.stop.len", "risk.stop.mult"],
)
def test_a_path_must_exist_in_the_pack(path: str) -> None:
    errors = lint.check(_declare(_entry(path, "integer", [2, 3])))

    assert errors == [{"field": "parameters.0.path", "message": f"`{path}` is not in this pack"}]


@pytest.mark.parametrize(
    "path, holds",
    [
        ("indicators.fast.fn", "a string"),
        ("indicators.fast.src", "a string"),
        ("risk.stop.type", "a string"),
        ("risk.stop", "an object"),
    ],
)
def test_a_path_must_hold_a_number_literal(path: str, holds: str) -> None:
    errors = lint.check(_declare(_entry(path, "number", [2, 3])))

    assert errors == [{"field": "parameters.0.path", "message": f"`{path}` holds {holds}, not a number"}]


def test_the_literal_must_be_of_the_declared_type() -> None:
    decimal_stop = _pack(
        risk={"max_account_pct": 25, "stop": {"type": "pct", "pct": 2.5}},
        parameters=[_entry("risk.stop.pct", "integer", [2, 3])],
    )
    assert lint.check(decimal_stop) == [
        {"field": "parameters.0.type", "message": "`risk.stop.pct` holds 2.5, not an integer"}
    ]
    # A number includes the integers.
    assert lint.check(_declare(_entry("risk.stop.pct", "number", [2.5, 5]))) == []
    assert lint.check(_declare(_entry("risk.max_account_pct", "number", [20, 25]))) == []
    assert lint.check(_declare(_entry("indicators.pm.p", "number", [-1, 0.5, 2]))) == []


@pytest.mark.parametrize(
    "kind, values, index, message",
    [
        ("integer", [8, 12.5], 1, "12.5 is not an integer"),
        ("integer", [8, 12.0], 1, "12.0 is not an integer"),
        ("number", [2.5, float("inf")], 1, "Infinity is not a finite number"),
        ("number", [float("nan"), 2.5], 0, "NaN is not a finite number"),
    ],
)
def test_values_must_be_of_the_declared_type(kind: str, values: list, index: int, message: str) -> None:
    path = "indicators.fast.len" if kind == "integer" else "risk.stop.pct"
    errors = lint.check(_declare(_entry(path, kind, values)))

    assert errors == [{"field": f"parameters.0.values.{index}", "message": message}]


@pytest.mark.parametrize(
    "kind, path, values, index, shown",
    [
        ("integer", "indicators.fast.len", [8, 12, 8], 2, "8"),
        ("number", "risk.stop.pct", [2.5, 5, 2.5], 2, "2.5"),
        ("number", "risk.stop.pct", [5, 5.0], 1, "5.0"),
    ],
)
def test_values_may_not_repeat(kind: str, path: str, values: list, index: int, shown: str) -> None:
    errors = lint.check(_declare(_entry(path, kind, values)))

    assert errors == [{"field": f"parameters.0.values.{index}", "message": f"{shown} is listed more than once"}]


@pytest.mark.parametrize(
    "kind, path, values, index, later, earlier",
    [
        ("integer", "indicators.fast.len", [40, 10, 20], 1, "10", "40"),
        ("integer", "indicators.fast.len", [8, 16, 12], 2, "12", "16"),
        ("integer", "indicators.fast.len", [12, 1], 1, "1", "12"),
        ("number", "risk.stop.pct", [2.5, 2], 1, "2", "2.5"),
        ("number", "indicators.pm.p", [2, -1, 0.5], 1, "-1", "2"),
    ],
)
def test_values_must_be_strictly_ascending(
    kind: str, path: str, values: list, index: int, later: str, earlier: str
) -> None:
    errors = lint.check(_declare(_entry(path, kind, values)))

    # Only the first break is reported, and no variant is linted until the order holds.
    assert errors == [
        {
            "field": f"parameters.0.values.{index}",
            "message": f"values for `{path}` must go from smallest to largest: {later} comes after {earlier}",
        }
    ]


def test_the_order_rule_names_the_entry_it_breaks() -> None:
    errors = lint.check(
        _declare(
            _entry("indicators.fast.len", "integer", [8, 12, 16]),
            _entry("risk.stop.pct", "number", [5, 2.5]),
        )
    )

    assert errors == [
        {
            "field": "parameters.1.values.1",
            "message": "values for `risk.stop.pct` must go from smallest to largest: 2.5 comes after 5",
        }
    ]


def test_ascending_values_pass_including_negative_and_single_values() -> None:
    assert lint.check(_declare(_entry("indicators.pm.p", "number", [-2, -0.5, 1, 2]))) == []
    assert lint.check(_declare(_entry("risk.stop.pct", "number", [0.5, 2, 2.5, 5]))) == []
    assert lint.check(_declare(_entry("indicators.fast.len", "integer", [12]))) == []


def test_a_path_may_not_be_declared_twice() -> None:
    errors = lint.check(
        _declare(
            _entry("indicators.fast.len", "integer", [8, 12]),
            _entry("risk.stop.pct", "number", [5]),
            _entry("indicators.fast.len", "integer", [16]),
        )
    )

    assert errors == [{"field": "parameters.2.path", "message": "`indicators.fast.len` is declared more than once"}]


def test_the_declared_values_make_at_most_64_variants() -> None:
    eight_by_eight = _declare(
        _entry("indicators.fast.len", "integer", list(range(5, 13))),
        _entry("indicators.slow.len", "integer", list(range(40, 48))),
    )
    assert pack_parameters.MAX_VARIANTS == 64
    assert lint.check(eight_by_eight) == []
    assert len(pack_parameters.variants(eight_by_eight)) == 64

    one_more = _declare(
        _entry("indicators.fast.len", "integer", list(range(5, 13))),
        _entry("indicators.slow.len", "integer", list(range(40, 48))),
        _entry("risk.stop.pct", "number", [2.5, 5]),
    )
    assert lint.check(one_more) == [
        {"field": "parameters", "message": "the declared values make 128 variants; at most 64 are allowed"}
    ]


def test_single_values_do_not_grow_the_grid_but_entries_stay_capped_at_8() -> None:
    eight = [
        _entry("indicators.fast.len", "integer", [12]),
        _entry("indicators.slow.len", "integer", [50]),
        _entry("indicators.pm.len", "integer", [10]),
        _entry("indicators.pm.p", "number", [2]),
        _entry("risk.max_account_pct", "integer", [25]),
        _entry("risk.stop.pct", "number", [5]),
        _entry("indicators.fast.len", "integer", [8]),
        _entry("indicators.slow.len", "integer", [40]),
    ]
    errors = lint.check(_pack(parameters=eight))
    # Eight entries pass the schema; the repeats are refused by name.
    assert _fields(errors) == ["parameters.6.path", "parameters.7.path"]
    assert len(pack_parameters.variants(_pack(parameters=eight[:6]))) == 1
    assert lint.check(_pack(parameters=eight[:6])) == []


# ---------------------------------------------------------------------------
# 3. Every variant is linted
# ---------------------------------------------------------------------------


def test_variants_are_the_cross_product_in_declared_order() -> None:
    pack = _pack()
    variants = pack_parameters.variants(pack)

    expected = [
        {"indicators.fast.len": fast, "risk.stop.pct": pct}
        for fast, pct in itertools.product(SWEEP[0]["values"], SWEEP[1]["values"])
    ]
    assert [assignment for assignment, _variant in variants] == expected
    for assignment, variant in variants:
        assert variant["indicators"]["fast"]["len"] == assignment["indicators.fast.len"]
        assert variant["risk"]["stop"]["pct"] == assignment["risk.stop.pct"]
        # Everything else, `parameters` included, is the pack's own.
        rest = copy.deepcopy(variant)
        rest["indicators"]["fast"]["len"] = 12
        rest["risk"]["stop"]["pct"] = 5
        assert rest == pack
    # Building variants never changes the pack.
    assert pack == _pack()


def test_lint_runs_check_on_every_variant(monkeypatch) -> None:
    real_check = lint.check
    seen: list[dict] = []

    def spy(pack):
        seen.append(copy.deepcopy(pack))
        return real_check(pack)

    monkeypatch.setattr(lint, "check", spy)
    assert lint.check(_pack()) == []

    pack, *variant_checks = seen
    assert pack == _pack()
    assert len(variant_checks) == 6
    for (_assignment, variant), checked in zip(pack_parameters.variants(_pack()), variant_checks, strict=True):
        assert "parameters" not in checked
        assert checked == {key: value for key, value in variant.items() if key != "parameters"}


@pytest.mark.parametrize(
    "entry, index, reason",
    [
        (_entry("indicators.fast.len", "integer", [1, 12]), 0, "1 is less than the minimum of 2"),
        (_entry("indicators.fast.len", "integer", [12, 601]), 1, "601 is greater than the maximum of 600"),
        (_entry("risk.max_account_pct", "integer", [25, 150]), 1, "150 is greater than the maximum of 100"),
        (_entry("risk.stop.pct", "number", [0, 5]), 0, "0 is less than or equal to the minimum of 0"),
        (_entry("indicators.pm.p", "number", [0, 2]), 0, "power_mean p must be non-zero"),
        (_entry("indicators.fast.len", "number", [12, 12.5]), 1, "12.5 is not of type 'integer'"),
    ],
)
def test_a_value_that_fails_lint_refuses_the_pack_by_name(entry: dict, index: int, reason: str) -> None:
    pack = _declare(entry)
    path = entry["path"]
    value = entry["values"][index]
    errors = lint.check(pack)

    assert errors == [
        {
            "field": f"parameters.0.values.{index}",
            "message": f"setting `{path}` to {json.dumps(value)} fails lint: {reason}",
        }
    ]


def test_a_failing_value_is_named_once_across_the_grid() -> None:
    pack = _declare(
        _entry("indicators.fast.len", "integer", [1, 12]),
        _entry("risk.stop.pct", "number", [2.5, 5, 7.5]),
    )
    errors = lint.check(pack)

    assert errors == [
        {
            "field": "parameters.0.values.0",
            "message": "setting `indicators.fast.len` to 1 fails lint: 1 is less than the minimum of 2",
        }
    ]


def test_a_failure_lint_cannot_pin_on_one_path_names_the_whole_variant() -> None:
    # The lookback rule reports on `indicators`, not on the path that broke it.
    pack = _declare(
        _entry("indicators.fast.len", "integer", [8, 12]),
        _entry("indicators.slow.len", "integer", [50, 600]),
    )
    errors = lint.check(pack)

    assert errors == [
        {
            "field": "parameters",
            "message": (
                "setting `indicators.fast.len` to 8 and `indicators.slow.len` to 600 fails lint: "
                "indicators: lookback 601 exceeds max 600; lower an indicator `len` (or `smooth`)"
                "; 1 more variant fails on a rule no single declared path explains"
            ),
        }
    ]


def test_named_and_unnamed_failures_are_reported_and_counted_apart() -> None:
    # (1, 600) fails on `fast.len` itself; (8, 600) and (12, 600) fail only the lookback budget.
    pack = _declare(
        _entry("indicators.fast.len", "integer", [1, 8, 12]),
        _entry("indicators.slow.len", "integer", [600]),
    )
    errors = lint.check(pack)

    assert errors == [
        {
            "field": "parameters.0.values.0",
            "message": "setting `indicators.fast.len` to 1 fails lint: 1 is less than the minimum of 2",
        },
        {
            "field": "parameters",
            "message": (
                "setting `indicators.fast.len` to 8 and `indicators.slow.len` to 600 fails lint: "
                "indicators: lookback 601 exceeds max 600; lower an indicator `len` (or `smooth`)"
                "; 1 more variant fails on a rule no single declared path explains"
            ),
        },
    ]
    # The named variant's own lookback failure stays hidden behind its schema error,
    # as any pack's semantic checks wait for the schema; the count leaves it out.
    named = {"indicators.fast.len": 1, "indicators.slow.len": 600}
    variant = next(v for assignment, v in pack_parameters.variants(pack) if assignment == named)
    fields = _fields(lint.check({key: value for key, value in variant.items() if key != "parameters"}))
    assert "indicators.fast.len" in fields and "indicators" not in fields


def test_a_broken_pack_reports_its_own_errors_without_variant_noise() -> None:
    pack = _pack(exit=["fast", "crosses_below", "nowhere"])
    errors = lint.check(pack)

    assert _fields(errors) == ["exit.[1]"]
    # The declaration is still checked.
    assert _fields(lint.check({**pack, "parameters": [_entry("indicators.gone.len", "integer", [2])]})) == [
        "exit.[1]",
        "parameters.0.path",
    ]


def _counting_check(monkeypatch) -> list[dict]:
    real_check = lint.check
    calls: list[dict] = []

    def spy(pack, **kwargs):
        calls.append({"pack": copy.deepcopy(pack), **kwargs})
        return real_check(pack, **kwargs)

    monkeypatch.setattr(lint, "check", spy)
    return calls


def test_a_trial_lints_without_re_linting_the_grid(monkeypatch) -> None:
    base = _pack()
    assert lint.check(base) == []
    calls = _counting_check(monkeypatch)

    for _assignment, trial in pack_parameters.variants(base):
        assert lint.check(trial, expand_parameters=False) == []

    # One check per trial: no trial built or linted a variant of its own.
    assert len(calls) == 6
    assert all(call["expand_parameters"] is False for call in calls)


def test_expand_parameters_false_still_checks_the_pack_and_its_declaration(monkeypatch) -> None:
    def refusal(*entries: dict, **overrides) -> list[dict]:
        pack = _declare(*entries) if not overrides else _pack(parameters=list(entries), **overrides)
        return lint.check(pack, expand_parameters=False)

    # A value that only fails as a variant is the full check's job.
    bad_value = _declare(_entry("indicators.fast.len", "integer", [1, 12]))
    assert _fields(lint.check(bad_value)) == ["parameters.0.values.0"]
    assert lint.check(bad_value, expand_parameters=False) == []

    # The declaration and the pack itself are still checked.
    assert refusal(_entry("indicators.gone.len", "integer", [2, 3])) == [
        {"field": "parameters.0.path", "message": "`indicators.gone.len` is not in this pack"}
    ]
    assert _fields(refusal(_entry("indicators.fast.len", "integer", [16, 8]))) == ["parameters.0.values.1"]
    assert _fields(refusal(_entry("indicators.fast.len", "integer", [8, 8]))) == ["parameters.0.values.1"]
    assert _fields(
        refusal(
            _entry("indicators.fast.len", "integer", list(range(5, 13))),
            _entry("indicators.slow.len", "integer", list(range(40, 48))),
            _entry("risk.stop.pct", "number", [2.5, 5]),
        )
    ) == ["parameters"]
    assert _fields(refusal(SWEEP[0], exit=["fast", "crosses_below", "nowhere"])) == ["exit.[1]"]
    assert _fields(refusal(_entry("mode.levels", "integer", [2, 3]))) == ["parameters.0.path"]

    calls = _counting_check(monkeypatch)
    lint.check(bad_value, expand_parameters=False)
    assert len(calls) == 1


def test_variants_refuse_a_legacy_or_unknown_pack_plainly() -> None:
    legacy = {"id": "old", "public_label": "Old", "parameters": "garbage"}
    # Lint passes any legacy pack, so `variants` must refuse it itself.
    assert lint.is_legacy(legacy) and lint.check(legacy) == []
    with pytest.raises(ValueError, match="only a schema_version 1 pack has variants; this is a legacy or unknown pack"):
        pack_parameters.variants(legacy)
    for unknown in ({**_pack(), "schema_version": 2}, {**_pack(), "schema_version": True}, {"parameters": SWEEP}, []):
        with pytest.raises(ValueError, match="only a schema_version 1 pack has variants"):
            pack_parameters.variants(unknown)


# ---------------------------------------------------------------------------
# 4. Identity
# ---------------------------------------------------------------------------

# Computed on main (dc6fdd1) before `parameters` existed: the sha256 of each
# pack's `json.dumps(lint.check(pack), sort_keys=True)`, the error count, and
# the receipt identity `pack_sha256(strip_editor(pack))`.
NO_ERRORS = "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"
MAIN_BASELINE = {
    "docs/example-pack.json": (NO_ERRORS, 0, "f968bd4891af0364464366bd27b30c6b28a95e84532b17a706bbc202a9f99fb9"),
    "src/krellbot/packs/examples/starter-dual-ma-crossover.json": (
        NO_ERRORS,
        0,
        "b4977cae9db7091018c34a901900ee1455c0b96265b0719a3b7663074c6b9b74",
    ),
    "src/krellbot/packs/examples/starter-mean-reversion-band.json": (
        NO_ERRORS,
        0,
        "2ce0d614f4f960da7a08d687d8bf2c83836c3f9ed01bfe127a57e4824a555182",
    ),
    "src/krellbot/packs/examples/starter-range-breakout.json": (
        NO_ERRORS,
        0,
        "9bc4dca7bf419fd3f2b3a40e3c1d7e1880fbd58ff57cb9a4dcc02c86d80df1d2",
    ),
    "src/krellbot/packs/launch/paid-launch-dca.json": (
        NO_ERRORS,
        0,
        "827cd73891e1d357bd0cbe36009b87684c11c9b18d7ac56f7b80fcf8bd9731f0",
    ),
    "src/krellbot/packs/modes/mode-dca.json": (
        NO_ERRORS,
        0,
        "c53cc55392cb2a1bd8b74ef3f3884cc4dfea497c5104e09bf62c0b7cdc7b11a3",
    ),
    "src/krellbot/packs/modes/mode-grid.json": (
        NO_ERRORS,
        0,
        "097ba9ee04687f6d78dd306405cca4c954670d2fa58143a3e003eac1fdd4491f",
    ),
    "src/krellbot/packs/modes/mode-rebalance.json": (
        NO_ERRORS,
        0,
        "fb45266e35392d5f4639844766a451cc878ef54a826ce2a14de54f71eed4d3f3",
    ),
    "tests/fixtures/packs/bad_id.json": (
        "96683cdecfa5713fa42fee9167a5b47595674d88bc4aa673068ba42ab1e92c06",
        1,
        "7ab8df44f3f143727e0124d74bac6d604cfbb85e733738c4413699972a7d4145",
    ),
    "tests/fixtures/packs/bad_lookback_601.json": (
        "7f059ca8f50296043d4390991be7b34087d4c5e3442e2b652f8a813f7d6b56fc",
        9,
        "d11974180d64bf5abb1fa2b2605d48d02cd6f375bafe3e69b70288f631f682f2",
    ),
    "tests/fixtures/packs/bad_nested_depth.json": (
        "7059fa723fc0d7d2a011bf4e89008c91997a4c299b07f72ee18407791907daad",
        1,
        "91899c1da1c784bcec7c4170de6b313a711378cd1d0045f93c220f25a202a129",
    ),
    "tests/fixtures/packs/bad_pair.json": (
        "7f9fa57a5b291cd9a695bf89fb5775d3edec9a35ae212892752532df8fd8c1db",
        1,
        "fbacfbea01b04892e981fb2f18e5897e734bab278cd942dfb68aef827a5b5d40",
    ),
    "tests/fixtures/packs/bad_power_mean_p_zero.json": (
        "5006844b144638d65757e8816d0a121702a6b3b87b45435c2830c580e3fa5f77",
        1,
        "6effe2c358df50c54efa2a7b4af4ab048b12485bbc3febad5b39200d6f4a883c",
    ),
    "tests/fixtures/packs/bad_short.json": (
        "ee8e9d71ab2f4c9083374ee1b9d9d4b27631707157ece9bf225946a76b101425",
        1,
        "0315bdab24c252a39938ef0b5c08b98ea6786f499d74593cbb4965b67e53be00",
    ),
    "tests/fixtures/packs/bad_undefined_operand.json": (
        "5a3bd9f77f67208f4970ec248a786a10266d06209fa0db9380b6062b6ccfe263",
        1,
        "6c5049ece73ac30adcb2214b43d6c7646c858cdf5819bf285dc44550d5616d49",
    ),
    "tests/fixtures/packs/bad_unknown.json": (
        "08fde5c5e6ef5ae60f1add71c651aef109935e84a2924abc31742fea4d70bb16",
        1,
        "2ad590f1b19aff96938e20d5db2baae87a96f13539449b0fa5cbffe637fbb07a",
    ),
    "tests/fixtures/packs/bad_unused_indicator.json": (
        "0789b8f45273c0461ba33351a70cc5bead2ed8ddbf8947792966e6b7ea994230",
        1,
        "3e35a53d5acd2410ba60755c5fb0fea99e27ffac25d62cf1ad38d3bd872050b8",
    ),
    "tests/fixtures/packs/cross_first_bar.json": (
        NO_ERRORS,
        0,
        "252c2d9045e70c5273e812adf7b3b6dace27372bbf8ec2d0fa159f6ad1604e4d",
    ),
    "tests/fixtures/packs/deep_ok.json": (
        NO_ERRORS,
        0,
        "21f576f86d40a5ae50a19a4f5ad0c9e4abdb1d418a84f3965b995238ab2a3070",
    ),
    "tests/fixtures/packs/exit_overrides.json": (
        NO_ERRORS,
        0,
        "0ac910e8c7aa1eda33cbd4b9927b4c4a250a0f6edb499c72fc37d365f8d55c1e",
    ),
    "tests/fixtures/packs/flat_only.json": (
        NO_ERRORS,
        0,
        "a0356de20c0bba0d9eea664d147bc99c2cb0d6ad43186b588e456fdd2b7d6828",
    ),
    "tests/fixtures/packs/legacy.json": (
        NO_ERRORS,
        0,
        "f5614f8e901177f32886738c6d4fb030e5a7339064fc2d1cf7947d99600e2a98",
    ),
    "tests/fixtures/packs/sma_cross.json": (
        NO_ERRORS,
        0,
        "8d4f0f61b3bedda41722440ce92d89fd8cbadbad32fb340dc8e038215f439883",
    ),
    "tests/fixtures/packs/valid.json": (
        NO_ERRORS,
        0,
        "8aa686ea3ac8babc477a611793b1a360add3d755c691a9e519b6d86c30b3424b",
    ),
    "tests/fixtures/packs/valid_atr.json": (
        NO_ERRORS,
        0,
        "fd4df3d296ab1c98f5c937c3f2eb16c8d283e72a772fd8a853a06318318e59f9",
    ),
}


@pytest.mark.parametrize("relative", sorted(MAIN_BASELINE))
def test_packs_without_parameters_lint_and_hash_exactly_as_on_main(relative: str) -> None:
    pack = json.loads((REPO / relative).read_text(encoding="utf-8"))
    errors = lint.check(pack)
    lint_digest, count, identity = MAIN_BASELINE[relative]

    assert "parameters" not in pack
    assert len(errors) == count
    assert hashlib.sha256(json.dumps(errors, sort_keys=True).encode("utf-8")).hexdigest() == lint_digest
    assert pack_sha256(strip_editor(pack)) == identity
    # The trial switch changes nothing for a pack without `parameters`.
    assert lint.check(pack, expand_parameters=False) == errors


def test_the_fixture_set_is_every_shipped_and_fixture_pack() -> None:
    found = {
        path.relative_to(REPO).as_posix()
        for pattern in (
            "tests/fixtures/packs/*.json",
            "src/krellbot/packs/examples/starter-*.json",
            "src/krellbot/packs/modes/*.json",
            "src/krellbot/packs/launch/*.json",
        )
        for path in REPO.glob(pattern)
    }
    assert found | {"docs/example-pack.json"} == set(MAIN_BASELINE)


def test_parameters_are_part_of_the_pack_identity() -> None:
    def identity(pack: dict) -> str:
        return pack_sha256(strip_editor(pack))

    declared = _pack()
    plain = _pack(parameters=None)
    assert identity(declared) != identity(plain)
    assert identity(declared) == identity(_pack())
    wider = _declare(SWEEP[0], {**SWEEP[1], "values": [2.5, 5, 7.5]})
    assert identity(wider) != identity(declared)
    # Editor keys are still stripped; `parameters` is not an editor key.
    assert identity({**declared, "editor": {"layout": {"fast": [1, 2]}}}) == identity(declared)
    assert "parameters" in strip_editor(declared)


def test_the_variant_at_the_pack_own_literals_is_the_pack_itself() -> None:
    pack = _pack()
    own = {"indicators.fast.len": 12, "risk.stop.pct": 5}
    matches = [variant for assignment, variant in pack_parameters.variants(pack) if assignment == own]

    assert matches == [pack]
    assert pack_sha256(strip_editor(matches[0])) == pack_sha256(strip_editor(pack))

    # Only then: lint does not require the pack's own numbers among the values.
    elsewhere = _declare(_entry("indicators.fast.len", "integer", [8, 16]))
    assert lint.check(elsewhere) == []
    assert all(variant != elsewhere for _assignment, variant in pack_parameters.variants(elsewhere))


# ---------------------------------------------------------------------------
# 5. Runs do not change
# ---------------------------------------------------------------------------

DETERMINISM_SWEEP = [
    _entry("indicators.sma2.len", "integer", [2, 3, 5]),
    _entry("risk.stop.pct", "number", [25, 50]),
]


def _declared_copy(pack_path: Path) -> Path:
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    declared = pack_path.with_name("sma_cross_declared.json")
    declared.write_text(json.dumps({**pack, "parameters": DETERMINISM_SWEEP}, indent=2), encoding="utf-8")
    return declared


def test_a_pack_with_parameters_backtests_exactly_as_without_them(home: Path, monkeypatch) -> None:
    monkeypatch.setattr(receipt_module, "ENGINE_VERSION", PINNED_ENGINE_VERSION)
    # Existing receipts and details are byte-identical to main's.
    _assert_pinned_receipts(home)
    service = ResearchService(home)
    cases = _determinism_cases(home)
    for name, request in cases.items():
        assert receipt_canonical_sha256(service.run(request).detail) == PINNED_DETAIL_DIGESTS[name], name

    declared_path = _declared_copy(cases["full"].pack_path)
    plain_identity = pack_sha256(strip_editor(json.loads(cases["full"].pack_path.read_text(encoding="utf-8"))))
    declared_identity = pack_sha256(strip_editor(json.loads(declared_path.read_text(encoding="utf-8"))))
    assert declared_identity != plain_identity
    for name, request in cases.items():
        plain = service.run(request)
        declared = service.run(dataclasses.replace(request, pack_path=declared_path))
        assert declared.ok, (name, declared.refusal)
        assert declared.legacy_receipt["pack_sha256"] == declared_identity
        # The declared literals are the values used: with the identity put
        # back, the receipt, the detail and the fills are main's bytes.
        receipt = {**declared.legacy_receipt, "pack_sha256": plain_identity}
        assert receipt == plain.legacy_receipt
        assert receipt_canonical_sha256(receipt) == PINNED_RECEIPT_DIGESTS[name], name
        detail = json.loads(json.dumps(declared.detail).replace(declared_identity, plain_identity))
        assert receipt_canonical_sha256(detail) == PINNED_DETAIL_DIGESTS[name], name
        assert declared.fills == plain.fills


def _bars() -> list[Candle]:
    closes = [10, 11, 12, 13]
    return [
        Candle(i * 3_600_000, Decimal(c), Decimal(c), Decimal(c), Decimal(c), Decimal(100))
        for i, c in enumerate(closes)
    ]


def _paper_tick(home: Path, pack: dict, monkeypatch) -> dict:
    home.mkdir(parents=True)
    monkeypatch.setenv("KRELLBOT_HOME", str(home))
    path = home / "pack.json"
    path.write_text(json.dumps(pack), encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()):
        armed = PaperService(home=home).arm(path, venue="kraken", mode="paper", paper_balance=Decimal(1000))
        assert armed.ok, armed
        paper = PaperVenue(
            "kraken",
            rules_provider=default_rules,
            candle_reader=lambda *_: _bars(),
            home=home,
            starting_cash=Decimal(1000),
        )
        assert tick(venue="kraken", venue_obj=paper, reader=lambda *_: _bars(), home=home) == 0
    state = json.loads((home / "run" / "paper-kraken.json").read_text(encoding="utf-8"))
    for row in state["open_orders"] + state["recent_fills"]:
        row.pop("ts_ms")  # wall clock
    journal = [
        {key: value for key, value in json.loads(line).items() if key != "ts"}
        for path in sorted((home / "journal").glob("*.jsonl"))
        for line in path.read_text(encoding="utf-8").splitlines()
    ]
    return {"state": state, "journal": journal}


def test_a_pack_with_parameters_ticks_paper_exactly_as_without_them(home: Path, monkeypatch) -> None:
    pack = {
        **_pack(parameters=None),
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", ">=", "sma2"],
        "exit": ["close", "<", "sma2"],
        "risk": {"max_account_pct": 50, "stop": {"type": "pct", "pct": 5}},
    }
    declared = {**pack, "parameters": DETERMINISM_SWEEP}
    assert lint.check(pack) == lint.check(declared) == []

    plain = _paper_tick(home / "plain", pack, monkeypatch)
    swept = _paper_tick(home / "declared", declared, monkeypatch)

    assert plain["state"]["recent_fills"], plain
    assert swept == plain


# ---------------------------------------------------------------------------
# 6. Every reader keeps `parameters`
# ---------------------------------------------------------------------------


def test_load_pack_reads_a_pack_with_parameters(tmp_path: Path) -> None:
    path = tmp_path / "sweep-demo.json"
    path.write_text(json.dumps(_pack()), encoding="utf-8")

    assert load_pack(path) == ("dsl", _pack())
    path.write_text(json.dumps(_declare(_entry("indicators.fast.len", "integer", [1]))), encoding="utf-8")
    with pytest.raises(ValueError, match="setting `indicators.fast.len` to 1 fails lint"):
        load_pack(path)


def _api_put(app, csrf: str, session: str, path: str, payload: dict) -> tuple[int, dict]:
    headers = [("Host", f"127.0.0.1:{TEST_PORT}"), ("Content-Type", "application/json"), *_auth_headers(csrf, session)]
    status, _headers, body, _cookies = asgi_call(
        app, method="PUT", path=path, body=json.dumps(payload).encode("utf-8"), headers=headers
    )
    return status, json.loads(body)


def _api_post(app, csrf: str, session: str, path: str, payload: dict) -> tuple[int, dict]:
    headers = [("Host", f"127.0.0.1:{TEST_PORT}"), ("Content-Type", "application/json"), *_auth_headers(csrf, session)]
    status, _headers, body, _cookies = asgi_call(
        app, method="POST", path=path, body=json.dumps(payload).encode("utf-8"), headers=headers
    )
    return status, json.loads(body)


def _api_get(app, csrf: str, session: str, path: str) -> tuple[int, dict]:
    headers = [("Host", f"127.0.0.1:{TEST_PORT}"), *_auth_headers(csrf, session)]
    status, _headers, body, _cookies = asgi_call(app, method="GET", path=path, headers=headers)
    return status, json.loads(body)


def test_the_editor_save_round_trips_parameters(home: Path) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    status, created = _api_post(app, csrf, session, "/api/v1/strategies/drafts", {"pack": _pack()})
    assert status == 200 and created["pack"]["parameters"] == SWEEP
    # A Studio or Editor save PUTs the whole pack; a label edit keeps the declaration.
    revision = created["revision_id"]
    status, edited = _api_put(
        app, csrf, session, f"/api/v1/strategies/drafts/{revision}", {"pack": _pack(label="Sweep demo, renamed")}
    )
    assert status == 200 and edited["outcome"] == "created"
    status, validated = _api_post(app, csrf, session, f"/api/v1/strategies/drafts/{edited['revision_id']}/validate", {})
    assert status == 200 and validated["state"] == "validated" and validated["errors"] == []
    # A layout save writes `editor` beside the pack and keeps the declaration.
    status, laid_out = _api_post(
        app,
        csrf,
        session,
        f"/api/v1/strategies/drafts/{edited['revision_id']}/editor",
        {"editor": {"layout": {"fast": {"x": 1, "y": 2}}}},
    )
    assert status == 200 and laid_out["pack"]["parameters"] == SWEEP
    status, read = _api_get(app, csrf, session, f"/api/v1/strategies/drafts/{edited['revision_id']}")
    assert status == 200
    assert read["pack"]["parameters"] == SWEEP
    assert read["pack"]["label"] == "Sweep demo, renamed"


def test_a_studio_delete_that_strands_a_parameter_is_refused_at_validate(home: Path) -> None:
    service = StrategyDraftService(home)
    created = service.create(_pack())
    # The Studio removes the `fast` indicator and rewires its operands.
    stranded = _pack(
        indicators={
            "slow": {"fn": "sma", "src": "close", "len": 50},
            "pm": {"fn": "power_mean", "src": "close", "len": 10, "p": 2},
        },
        entry={"all": [["close", ">", "slow"], ["close", ">", "pm"]]},
        exit=["close", "<", "slow"],
    )
    edited = service.edit(created["revision_id"], stranded)
    result = service.validate(edited["revision_id"])

    assert result["state"] == "draft" and result["runnable"] is False
    assert result["errors"] == [{"field": "parameters.0.path", "message": "`indicators.fast.len` is not in this pack"}]
    # Nothing was dropped: the declaration is stored as sent.
    assert service.get(edited["revision_id"])["pack"]["parameters"] == SWEEP


def test_the_agent_draft_tool_saves_and_validates_parameters(home: Path) -> None:
    core = AgentToolCore(home)
    spec = next(spec for spec in core.specs(KRELL) if spec.name == "draft")
    jsonschema.Draft202012Validator(spec.input_schema["properties"]["pack"]).validate(_pack())
    assert "parameters" not in spec.input_schema["properties"]["pack"]["required"]

    result = core.call(KRELL, "draft", {"pack": _pack()})
    assert result["ok"] is True, result
    assert result["result"]["runnable"] is True
    stored = StrategyDraftService(home).get(result["result"]["revision_id"])
    assert stored["pack"]["parameters"] == SWEEP

    refused = core.call(KRELL, "draft", {"pack": _declare(_entry("indicators.fast.len", "integer", [1, 12]))})
    assert refused["ok"] is True and refused["result"]["runnable"] is False
    assert refused["result"]["errors"] == [
        {
            "field": "parameters.0.values.0",
            "message": "setting `indicators.fast.len` to 1 fails lint: 1 is less than the minimum of 2",
        }
    ]


def test_a_pack_update_keeps_parameters(home: Path) -> None:
    packs = home / "packs"
    packs.mkdir(parents=True, exist_ok=True)
    (packs / "sweep-demo.json").write_text(json.dumps(_pack()), encoding="utf-8")

    path = pack_library.update_pack(home, "sweep-demo", "1.1.0")
    updated = json.loads(path.read_text(encoding="utf-8"))

    assert updated == {**_pack(), "version": "1.1.0"}
    assert lint.check(updated) == []


def test_the_documented_example_lints_and_declares_six_variants() -> None:
    text = (REPO / "docs" / "pack-format.md").read_text(encoding="utf-8")
    blocks = [block.split("```", 1)[0] for block in text.split("```json\n")[1:]]
    example = json.loads(next(block for block in blocks if '"parameters"' in block))

    assert lint.check(example) == []
    assert len(pack_parameters.variants(example)) == 6
    assert example["indicators"]["sma20"]["len"] == 20 and example["risk"]["stop"]["pct"] == 5
