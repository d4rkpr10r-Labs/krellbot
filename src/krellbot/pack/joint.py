"""Joint pack 3: one BTC/USD spot input bound to one event-contract pack (ADR 1305).

Lint only. Nothing here runs a strategy, and no engine can arm, schedule or
backtest this format: `krellbot.application.joint_paper` replays a valid pack
in isolated paper through the frozen BTC study. The event pack must carry the
integer schema version 2 that the replay runs. The spot input is checked by the
BTC family's own mapping rules (`btc_events`), so every mapping lint accepts is
well formed for `bind`. Lint is stricter in one way: the reference, like the
forecast's free text, must be public text. A placeholder reference is well
formed, as it is for `bind`: the replay reports it as the named skip
`unknown_reference`. The clocks must keep the order that `bind` and the study
refuse to break. Cutoffs, closes, freshness and depth stay the replay's named
skips and blocks.
"""

from __future__ import annotations

import re
from decimal import ROUND_HALF_EVEN, Context, DivisionByZero, InvalidOperation, Overflow, localcontext

from .event_contract import check_event
from .spot_plan import _PRIVATE

MODEL = "btc_threshold_blend_v1"
FIELDS = frozenset(
    {
        "schema_version",
        "asset_class",
        "id",
        "model",
        "decision_ms",
        "as_of_ms",
        "spot_input",
        "event_contract",
        "rules_digest",
    }
)
_DIGEST = re.compile(r"[0-9a-f]{64}")
_INVALID = "invalid joint pack field"
_CLOCKS = "order the prior, the source time and the decision before the prior expires"
_PUBLIC = "use public text without paths or credentials"


def _context() -> Context:
    """Fixed Decimal settings, so the caller's context cannot change a verdict. A new object per call."""
    return Context(
        prec=28,
        rounding=ROUND_HALF_EVEN,
        Emin=-999999,
        Emax=999999,
        capitals=1,
        clamp=0,
        flags=[],
        traps=[InvalidOperation, DivisionByZero, Overflow],
    )


def check_joint(pack: object) -> list[dict]:
    """Validate a joint pack for inspection and distribution. Messages are fixed and never repeat a value."""
    with localcontext(_context()):
        return _lint(pack)


def _invalid(field: str) -> list[dict]:
    return [{"field": field, "message": _INVALID}]


def _lint(pack: object) -> list[dict]:
    if (
        not isinstance(pack, dict)
        or set(pack) != FIELDS
        or type(pack["schema_version"]) is not int
        or pack["schema_version"] != 3
        or pack["asset_class"] != "joint"
        or pack["model"] != MODEL
        or not isinstance(pack["rules_digest"], str)
        or not _DIGEST.fullmatch(pack["rules_digest"])
    ):
        return _invalid("<root>")
    event = pack["event_contract"]
    errors = check_event(event)
    if errors:
        return [
            {**error, "field": "event_contract" + ("" if error["field"] == "<root>" else "." + error["field"])}
            for error in errors
        ]
    if type(event["schema_version"]) is not int:
        # The event pack's own lint accepts 2.0 as 2, but the replay runs only the integer version.
        return _invalid("event_contract.schema_version")
    # Imported here: the BTC family imports this package, so a module-level import would be circular.
    from krellbot.application import btc_events

    terms = pack["spot_input"]
    if not isinstance(terms, dict) or set(terms) != btc_events._MAPPING:
        return _invalid("spot_input")
    try:
        btc_events._check(terms)
    except (TypeError, ValueError):
        return _invalid("spot_input")
    forecast = event["forecast"]
    for field, text in (
        ("spot_input.reference", terms["reference"]),
        ("event_contract.forecast.source", forecast["source"]),
        ("event_contract.forecast.input_version", forecast["input_version"]),
    ):
        if _PRIVATE.search(text):
            errors.append({"field": field, "message": _PUBLIC})
    if errors:
        return errors
    if pack["id"] != event["id"]:
        return _invalid("id")
    for field in ("decision_ms", "as_of_ms"):
        try:
            btc_events._integer(pack[field])
        except ValueError:
            return _invalid(field)
    # The source time is at or before the decision, as `bind` requires, and the prior is known by the
    # source time and current at the decision, as the frozen study requires.
    if not forecast["as_of_ms"] <= pack["as_of_ms"] <= pack["decision_ms"] < forecast["expires_at_ms"]:
        return [{"field": "decision_ms", "message": _CLOCKS}]
    return []
