"""Declared sweep parameters: path lookup and the variant grid.

A pack may carry an optional top-level ``parameters`` list. Each entry names
one number literal inside ``indicators`` or ``risk`` by a dotted ``path``,
declares its ``type`` (``integer`` or ``number``) and lists 1 to 8
``values``, strictly ascending, so the value next to another in the list is
one step away from it. The schema (``schema.json`` ``$defs/parameter``) admits exactly
three path shapes, so a path can never reach ``entry``, ``exit``,
``markets``, ``mode`` or the metadata, and has no wildcard or index:

    indicators.<indicator name>.<key>
    risk.<key>
    risk.stop.<key>

Dots only separate keys: indicator names and keys never contain one.

The variants are the full cross-product of the declared values, in declared
order (the first entry varies slowest). Each variant is the pack with every
declared literal replaced by one of its values; every other key, and
``parameters`` itself, is the pack's own. When the pack's own numbers are
among the values, one variant is the pack itself. ``lint.check`` refuses a
pack whose declaration does not hold or whose grid exceeds
:data:`MAX_VARIANTS`, so :func:`variants` expects a schema_version 1 pack
lint already passed; it refuses a legacy pack, which lint passes with any
``parameters``.

Linting a grid: ``check(pack)`` lints the pack and every variant once. A
caller that then runs each variant on its own (a sweep trial) lints it with
``check(variant, expand_parameters=False)``, which checks the variant and
its declaration without re-linting the whole grid for every trial.

``parameters`` is metadata: the engine reads only the literals, so a pack
runs exactly as it would without the list. The list is part of the pack's
identity (``backtest.receipt.pack_sha256`` over ``strip_editor(pack)``), as
it is of the draft and installed revision ids.
"""

from __future__ import annotations

import copy
import itertools
import math
from typing import Any

PARAMETERS_KEY = "parameters"
PARAMETER_TYPES = ("integer", "number")
# Per entry; the schema enforces both.
MAX_VALUES = 8
MAX_PARAMETERS = 8
# The cross-product of the declared values. The planned sweep (M29.9) caps
# its trials at 64, so any declared grid fits one sweep at a single cost
# scenario; it should import this rather than define a second 64.
MAX_VARIANTS = 64

# What :func:`resolve` returns for a path the pack does not have.
MISSING = object()


def resolve(pack: dict, path: str) -> Any:
    """The value at dotted ``path`` in ``pack``, or :data:`MISSING` when a key is absent."""
    node: Any = pack
    for key in path.split("."):
        if not isinstance(node, dict) or key not in node:
            return MISSING
        node = node[key]
    return node


def is_number(value: Any) -> bool:
    """A JSON number literal: an int or a float, never a bool."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def is_of_type(value: Any, kind: str) -> bool:
    """True when ``value`` is a literal of the declared ``kind``.

    ``integer`` is a JSON integer written without a decimal point (a Python
    ``int``), so ``12.0`` is not one. ``number`` is any finite JSON number,
    integers included.
    """
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        if not is_number(value):
            return False
        try:
            return math.isfinite(float(value))
        except OverflowError:
            return False
    return False


def grid_size(parameters: list[dict]) -> int:
    """How many variants the declared values make (their cross-product)."""
    return math.prod(len(entry["values"]) for entry in parameters)


def substitute(pack: dict, assignment: dict[str, Any]) -> dict:
    """A deep copy of ``pack`` with each ``path`` in ``assignment`` set to its value.

    Every path must already exist (``lint.check`` refuses one that does not).
    """
    variant = copy.deepcopy(pack)
    for path, value in assignment.items():
        *parents, leaf = path.split(".")
        node = variant
        for key in parents:
            node = node[key]
        if leaf not in node:
            raise KeyError(path)
        node[leaf] = value
    return variant


def variants(pack: dict) -> list[tuple[dict[str, Any], dict]]:
    """Every ``(assignment, variant)`` of the declared grid, in declared order.

    ``assignment`` maps each declared path to its value in that variant. A
    pack without ``parameters`` has no variants. ``pack`` must be a
    schema_version 1 pack that ``lint.check`` passed: anything else, a legacy
    pack included, raises ``ValueError`` instead of guessing at a grid.
    """
    if not isinstance(pack, dict) or pack.get("schema_version") != 1 or isinstance(pack.get("schema_version"), bool):
        raise ValueError("only a schema_version 1 pack has variants; this is a legacy or unknown pack")
    declared = pack.get(PARAMETERS_KEY) or []
    paths = [entry["path"] for entry in declared]
    out: list[tuple[dict[str, Any], dict]] = []
    for values in itertools.product(*(entry["values"] for entry in declared)):
        assignment = dict(zip(paths, values, strict=True))
        out.append((assignment, substitute(pack, assignment)))
    return out


__all__ = [
    "MAX_PARAMETERS",
    "MAX_VALUES",
    "MAX_VARIANTS",
    "MISSING",
    "PARAMETERS_KEY",
    "PARAMETER_TYPES",
    "grid_size",
    "is_number",
    "is_of_type",
    "resolve",
    "substitute",
    "variants",
]
