"""Semantic + structural validation for the Pack DSL.

Schema (JSON Schema 2020-12) handles the structure: required keys, types,
patterns, enums, len bounds. `check()` walks the pack for the things JSON Schema
cannot express:

    * indicator operand resolution (every name is a defined indicator or a price field)
    * unused indicators (every defined indicator is referenced somewhere)
    * nesting depth (conditions can only nest 3 deep)
    * lookback budget (max lookback across indicators + 1 must be <= 600)
    * power_mean p != 0 (the schema allows any number)
    * declared sweep `parameters` (see `parameters.py`): each path exists
      and holds a literal of the declared type, values are of that type,
      distinct and ascending, no path repeats, the grid has at most 64
      variants, and `check` passes on every variant

A pack with `id` + `public_label` and no `schema_version` is legacy: `check`
returns no errors and `is_legacy` returns True. Legacy packs list but do not run.
"""

from __future__ import annotations

import json
import math
from importlib import resources
from typing import Any

import jsonschema

from . import indicators as ind
from . import parameters as sweep
from .event_contract import check_event
from .formats import EVENT_ARM_REFUSAL, JOINT_ARM_REFUSAL, PLAN_ARM_REFUSAL, UNKNOWN_REFUSAL, pack_format
from .joint import check_joint
from .modes import check_mode_contract
from .spot_plan import check_basket_allocation, check_execution

_MAX_DEPTH = 3
_MAX_LOOKBACK = 600

_SCHEMA_DOC: dict | None = None


def _schema() -> dict:
    global _SCHEMA_DOC
    if _SCHEMA_DOC is None:
        raw = resources.files("krellbot.pack").joinpath("schema.json").read_text(encoding="utf-8")
        _SCHEMA_DOC = json.loads(raw)
    return _SCHEMA_DOC


def is_legacy(pack: dict) -> bool:
    """True iff the dict has id+public_label and no schema_version."""
    return pack_format(pack) == "legacy"


def check(pack: Any, *, expand_parameters: bool = True) -> list[dict]:
    """Validate a pack dict. Returns [] on a valid pack or a legacy pack.

    On a legacy pack, callers should follow up with `is_legacy(pack)` to decide
    whether to print the "legacy: not runnable" marker.

    A pack that declares `parameters` is checked against every variant they
    make. `expand_parameters=False` still checks the pack and its declaration
    but builds and lints no variant: it is for a pack that is itself one
    variant of a grid already checked in full, such as a sweep trial, so the
    trial does not re-lint the whole grid. A pack without `parameters` gets
    the same result either way.
    """
    errors: list[dict] = []
    if not isinstance(pack, dict):
        return [{"field": "<root>", "message": "pack must be a JSON object"}]
    kind = pack_format(pack)
    if kind == "legacy":
        return []
    if kind == "event_contract":
        return [{"field": "asset_class", "message": EVENT_ARM_REFUSAL}]
    if kind == "joint":
        return [{"field": "asset_class", "message": JOINT_ARM_REFUSAL}]
    if kind == "spot_plan":
        return [{"field": "execution", "message": PLAN_ARM_REFUSAL}]
    if kind == "unknown" and "schema_version" in pack:
        return [{"field": "schema_version", "message": UNKNOWN_REFUSAL}]
    schema = _schema()
    if "venue_registry_version" in pack:
        from .venue_registry import extension_schema

        if type(pack["venue_registry_version"]) is not int or pack["venue_registry_version"] != 2:
            return [{"field": "venue_registry_version", "message": "Expected the integer registry version 2."}]
        schema = extension_schema(schema)
    validator = jsonschema.Draft202012Validator(schema)
    seen: set[tuple] = set()
    for err in validator.iter_errors(pack):
        for sub in _expand_errors(err):
            key = (tuple(sub.absolute_path), sub.validator, sub.message)
            if key in seen:
                continue
            seen.add(key)
            field = _field_for(sub)
            errors.append({"field": field, "message": sub.message})
    if errors:
        # Still refuse reserved mode ids that omit `mode` even when the rest of
        # the pack already fails schema (contract is closed for mode packs).
        errors.extend(check_mode_contract(pack))
        return errors
    errors.extend(_semantic_checks(pack))
    errors.extend(check_mode_contract(pack))
    if sweep.PARAMETERS_KEY in pack:
        errors.extend(_check_parameters(pack, pack_ok=not errors, expand=expand_parameters))
    return errors


def _expand_errors(err):
    """Yield a primary error plus any sub-errors in its context.

    jsonschema aggregates oneOf/anyOf failures at the parent path; the actual
    violation may live deeper in `err.context`. We want the deepest field name.
    """
    yield err
    context = getattr(err, "context", None)
    if not context:
        return
    for sub in context:
        yield from _expand_errors(sub)


def _field_for(err) -> str:
    """Return the most specific field name for an error.

    additionalProperties errors come back with an empty path but name the
    offending key in the message; pull it into the field for callers.
    """
    path = _format_path(err.absolute_path)
    if err.validator == "additionalProperties" and not path:
        msg = err.message
        # Format: "Additional properties are not allowed ('leverage' was unexpected)"
        if "'" in msg:
            name = msg.split("'")[1]
            return name
        return "additionalProperties"
    return path or err.validator or "<root>"


def _format_path(path) -> str:
    parts = [str(p) for p in path]
    return ".".join(parts)


def _semantic_checks(pack: dict) -> list[dict]:
    errors: list[dict] = []
    guard = pack["risk"].get("protections", {}).get("stoploss_guard")
    if guard and guard["stops"] > guard["trades"]:
        errors.append({"field": "risk.protections.stoploss_guard.stops", "message": "must fit the trade window"})
    errors.extend(_check_indicators(pack))
    errors.extend(_check_operands(pack))
    for kind in ("entry", "exit"):
        errors.extend(_check_numeric_operands(pack.get(kind), kind))
    errors.extend(_check_depth(pack))
    errors.extend(_check_lookback(pack))
    errors.extend(_check_power_mean_p(pack))
    return errors


def _check_indicators(pack: dict) -> list[dict]:
    errors: list[dict] = []
    indicators_map = pack.get("indicators", {})
    used = _used_indicator_names(pack)
    for name in list(indicators_map):
        if name not in used:
            errors.append(
                {
                    "field": f"indicators.{name}",
                    "message": f"unused indicator `{name}` is not allowed",
                }
            )
    return errors


def _check_operands(pack: dict) -> list[dict]:
    errors: list[dict] = []
    indicators_map = pack.get("indicators", {})
    for kind in ("entry", "exit"):
        cond = pack.get(kind)
        for path_token, name in _walk_operands(cond):
            if name in ind.PRICE_FIELDS:
                continue
            if isinstance(name, str) and name in indicators_map:
                continue
            errors.append(
                {
                    "field": f"{kind}.{path_token}",
                    "message": f"operand `{name}` is not a price field or a defined indicator",
                }
            )
    return errors


def _check_numeric_operands(condition: Any, path: str) -> list[dict]:
    errors: list[dict] = []
    if isinstance(condition, dict):
        for key in ("all", "any"):
            for index, child in enumerate(condition.get(key, [])):
                errors.extend(_check_numeric_operands(child, f"{path}.{key}[{index}]"))
    elif isinstance(condition, list) and len(condition) == 3:
        for index in (0, 2):
            operand = condition[index]
            if not isinstance(operand, (int, float)):
                continue
            try:
                finite = math.isfinite(float(operand))
            except OverflowError:
                finite = False
            if not finite:
                errors.append(
                    {
                        "field": f"{path}[{index}]",
                        "message": "numeric operand must be finite in the float64 execution domain",
                    }
                )
    return errors


def _walk_operands(condition: Any, prefix: str = "") -> list[tuple[str, str]]:
    """Yield (path_token, operand_name) for every string operand in the tree."""
    out: list[tuple[str, str]] = []
    if isinstance(condition, dict):
        for key in ("all", "any"):
            for i, sub in enumerate(condition.get(key, [])):
                out.extend(_walk_operands(sub, f"{prefix}{key}[{i}]."))
    elif isinstance(condition, list) and len(condition) == 3:
        for idx, operand in enumerate((condition[0], condition[2])):
            if isinstance(operand, str):
                out.append((f"{prefix}[{idx}]", operand))
    return out


def _used_indicator_names(pack: dict) -> set[str]:
    used: set[str] = set()
    for kind in ("entry", "exit"):
        for _, name in _walk_operands(pack.get(kind)):
            if name not in ind.PRICE_FIELDS:
                used.add(name)
    return used


def _check_depth(pack: dict) -> list[dict]:
    errors: list[dict] = []
    for kind in ("entry", "exit"):
        depth = _depth(pack.get(kind))
        if depth > _MAX_DEPTH:
            errors.append(
                {
                    "field": kind,
                    "message": f"condition nesting depth {depth} exceeds max {_MAX_DEPTH}",
                }
            )
    return errors


def _depth(condition: Any) -> int:
    if isinstance(condition, dict):
        depths = [_depth(sub) for sub in condition.get("all", []) + condition.get("any", [])]
        if not depths:
            return 1
        return 1 + max(depths)
    if isinstance(condition, list) and len(condition) == 3:
        return 1
    return 0


def _check_lookback(pack: dict) -> list[dict]:
    indicators_map = pack.get("indicators", {})
    if not indicators_map:
        return []
    max_look = max(ind.lookback(p) for p in indicators_map.values())
    if max_look + 1 > _MAX_LOOKBACK:
        return [
            {
                "field": "indicators",
                "message": (
                    f"lookback {max_look + 1} exceeds max {_MAX_LOOKBACK}; lower an indicator `len` (or `smooth`)"
                ),
            }
        ]
    return []


def _check_power_mean_p(pack: dict) -> list[dict]:
    errors: list[dict] = []
    for name, params in pack.get("indicators", {}).items():
        if params.get("fn") == "power_mean" and float(params.get("p", 0)) == 0.0:
            errors.append(
                {
                    "field": f"indicators.{name}.p",
                    "message": "power_mean p must be non-zero",
                }
            )
    return errors


def _check_parameters(pack: dict, *, pack_ok: bool, expand: bool) -> list[dict]:
    """Errors for the declared `parameters`, then for every variant they make.

    The schema has already admitted the shape. Variants are linted only when
    asked (`expand`) and when the pack itself and the declaration are clean,
    so a broken pack reports its own errors once instead of once per variant.
    """
    declared = pack[sweep.PARAMETERS_KEY]
    errors = _check_declaration(pack, declared)
    if errors or not pack_ok or not expand:
        return errors
    return _check_variants(pack, declared)


def _check_declaration(pack: dict, declared: list[dict]) -> list[dict]:
    errors: list[dict] = []
    seen_paths: set[str] = set()
    for index, entry in enumerate(declared):
        path, kind = entry["path"], entry["type"]
        where = f"parameters.{index}"
        if path in seen_paths:
            errors.append({"field": f"{where}.path", "message": f"`{path}` is declared more than once"})
        else:
            seen_paths.add(path)
            errors.extend(_check_literal(pack, path, kind, where))
        errors.extend(_check_values(path, entry["values"], kind, where))
    size = sweep.grid_size(declared)
    if size > sweep.MAX_VARIANTS:
        errors.append(
            {
                "field": "parameters",
                "message": f"the declared values make {size} variants; at most {sweep.MAX_VARIANTS} are allowed",
            }
        )
    return errors


def _check_literal(pack: dict, path: str, kind: str, where: str) -> list[dict]:
    literal = sweep.resolve(pack, path)
    if literal is sweep.MISSING:
        return [{"field": f"{where}.path", "message": f"`{path}` is not in this pack"}]
    if not sweep.is_number(literal):
        return [{"field": f"{where}.path", "message": f"`{path}` holds {_kind_name(literal)}, not a number"}]
    if not sweep.is_of_type(literal, kind):
        return [{"field": f"{where}.type", "message": f"`{path}` holds {json.dumps(literal)}, not {_type_name(kind)}"}]
    return []


def _check_values(path: str, values: list, kind: str, where: str) -> list[dict]:
    """Each value is of the declared type and listed once, and the list rises.

    Values must be strictly ascending, so "one step away" in a sweep has one
    meaning. The order is checked once every value is valid and distinct,
    and only its first break is reported.
    """
    errors: list[dict] = []
    kept: list = []
    for index, value in enumerate(values):
        field = f"{where}.values.{index}"
        if not sweep.is_of_type(value, kind):
            errors.append({"field": field, "message": f"{json.dumps(value)} is not {_type_name(kind)}"})
        elif any(value == earlier for earlier in kept):
            errors.append({"field": field, "message": f"{json.dumps(value)} is listed more than once"})
        else:
            kept.append(value)
    if errors:
        return errors
    for index in range(1, len(values)):
        if values[index] < values[index - 1]:
            return [
                {
                    "field": f"{where}.values.{index}",
                    "message": (
                        f"values for `{path}` must go from smallest to largest: "
                        f"{json.dumps(values[index])} comes after {json.dumps(values[index - 1])}"
                    ),
                }
            ]
    return errors


def _check_variants(pack: dict, declared: list[dict]) -> list[dict]:
    """Run `check` on every variant, with `parameters` removed, and name what fails.

    Each failing variant is reported one of two ways:

    * Named: an error is filed under a declared path. Lint names that
      parameter and value, once however many variants it breaks, and reports
      nothing else about that variant.
    * Unnamed: no error is filed under a declared path (the lookback budget
      reports on `indicators`). Lint names every value in the first such
      variant and counts the other unnamed ones; named variants are not in
      that count.

    One error can hide another: a variant that fails the schema is never
    checked further, as for any pack, and a named variant's other errors are
    not reported. Lint again after a fix.
    """
    position = {entry["path"]: index for index, entry in enumerate(declared)}
    named: dict[tuple[int, int], dict] = {}
    unnamed: list[tuple[dict, dict]] = []
    for assignment, variant in sweep.variants(pack):
        failures = check({key: value for key, value in variant.items() if key != sweep.PARAMETERS_KEY})
        if not failures:
            continue
        blamed = False
        for path, value in assignment.items():
            reason = next((failure["message"] for failure in failures if failure["field"] == path), None)
            if reason is None:
                continue
            blamed = True
            index = position[path]
            value_index = declared[index]["values"].index(value)
            named.setdefault(
                (index, value_index),
                {
                    "field": f"parameters.{index}.values.{value_index}",
                    "message": f"setting `{path}` to {json.dumps(value)} fails lint: {reason}",
                },
            )
        if not blamed:
            unnamed.append((assignment, failures[0]))
    errors = [named[key] for key in sorted(named)]
    if unnamed:
        assignment, first = unnamed[0]
        setting = _and([f"`{path}` to {json.dumps(value)}" for path, value in assignment.items()])
        message = f"setting {setting} fails lint: {first['field']}: {first['message']}"
        more = len(unnamed) - 1
        if more:
            variants = "1 more variant fails" if more == 1 else f"{more} more variants fail"
            message += f"; {variants} on a rule no single declared path explains"
        errors.append({"field": "parameters", "message": message})
    return errors


def _type_name(kind: str) -> str:
    return "an integer" if kind == "integer" else "a finite number"


def _kind_name(value: Any) -> str:
    if isinstance(value, dict):
        return "an object"
    if isinstance(value, list):
        return "a list"
    if isinstance(value, str):
        return "a string"
    if isinstance(value, bool):
        return "a boolean"
    if value is None:
        return "null"
    return type(value).__name__


def _and(parts: list[str]) -> str:
    if len(parts) <= 1:
        return "".join(parts)
    return f"{', '.join(parts[:-1])} and {parts[-1]}"


def check_document(pack: object) -> list[dict]:
    """Lint for inspection and distribution. Execution keeps the original check() gate."""
    kind = pack_format(pack)
    if kind == "event_contract":
        return check_event(pack)
    if kind == "joint":
        return check_joint(pack)
    if kind != "spot_plan":
        return check(pack)

    # Reuse all v1 semantic checks and sweep validation. This temporary copy is
    # never persisted, hashed or sent to the evaluator.
    base = {**pack, "schema_version": 1}
    base.pop("execution", None)
    errors = check_execution(pack) + check(base)
    if not errors and "basket" in pack["execution"]:
        return check_basket_allocation(pack)
    return errors


def lint_pack(path) -> list[dict]:
    """Load a pack from `path` and validate it. Returns [] if valid or legacy."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return check_document(data)
