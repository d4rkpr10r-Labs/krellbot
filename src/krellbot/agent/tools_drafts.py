"""MCP drafts of workstation changes: a watchlist change, a forecast, an experiment and a paper risk change.

Four ``read`` tools (plan item O-04, ADR 0611), offered to MCP clients only, as the workstation reads are
(:mod:`krellbot.agent.tools_workstation`). Each checks a change with the validator its workstation route uses and
answers what a person reviews on that screen before making the change there. None of them makes it.

- ``draft_watchlist``: save or remove entries ``{action, provider, market_id}``, each checked with the watchlist's
  own ID rule (:func:`krellbot.application.watchlist._identity`), and whether the market is saved now. Reviewed in
  Markets search, with Save or Remove.
- ``draft_forecast``: the inputs of Markets' estimate form (C-12), worked out as the form's review step works them
  out (:func:`krellbot.application.forecast_estimate.forecast`): the forecast and its sha256, which Register
  confirms. Markets offers the form only while the forecast split is unlocked, so a locked or revealed split
  refuses every draft in the same words, whatever it holds. No typed probability is taken.
- ``draft_experiment``: Research's export fields, recorded by the export its route calls
  (:func:`krellbot.application.experiment_export.export`), answered as ``{document, sha256, draft}`` like the route.
  A document too large for one result, or one the result filter would change, is left out (``document_omitted``):
  the sha256 still names the draft Research's Export makes from the same files. A spot pack meets the home's
  holdout lock, only under the locked pack's id, and an event pack the sealed forecast holdout (ADR 0829).
- ``draft_paper_risk``: a loss limit change ``{revision, limits, max_age_seconds}`` or an event family limit change
  ``{revision, limits}``, checked by the write route's own validator, beside the current values and revision, and
  ``stale`` when the revision has moved. Reviewed in Portfolio, Risk controls.

Why different? has nothing to draft: it is a read-only comparison. A rule change goes through the ``draft`` tool.

Nothing here writes to the home, arms, changes a freeze, declares a forecast, locks or reveals a split or reaches the
network; the core appends its audit record. ``tests/test_mcp_drafts_change_nothing.py`` checks statically that no
path from these handlers reaches a save, a declaration, a split lock or reveal, a freeze change or paper_arm.
Handlers import ``krellbot.application`` readers and validators, the workstation reads' family report, and one
validator on a risk path, :func:`krellbot.execution.family_risk.validate_change`, which reads and writes nothing.
"""

from __future__ import annotations

import json

from krellbot.agent.core import (
    LABEL_NOT_ADVICE,
    LABEL_PAPER,
    LABEL_SIMULATED,
    ToolContext,
    ToolSpec,
    invalid_request,
)
from krellbot.agent.tools_read import _refused, cap_result

TOOL_DRAFT_WATCHLIST = "draft_watchlist"
TOOL_DRAFT_FORECAST = "draft_forecast"
TOOL_DRAFT_EXPERIMENT = "draft_experiment"
TOOL_DRAFT_PAPER_RISK = "draft_paper_risk"
# Registration order, and the order docs/mcp.md lists them in, after the workstation reads.
DRAFT_TOOLS: tuple[str, ...] = (
    TOOL_DRAFT_WATCHLIST,
    TOOL_DRAFT_FORECAST,
    TOOL_DRAFT_EXPERIMENT,
    TOOL_DRAFT_PAPER_RISK,
)

_MCP_ONLY = frozenset({"mcp"})


def _whole(tool: str, body: dict, short: dict) -> dict:
    """``body`` as one result if it fits and the result filter leaves it as it is; otherwise ``short``.

    A draft is never answered altered: a value the filter would drop or redact, or a result too large to send
    whole, leaves the values out rather than show some of them beside a digest or revision they do not match.
    """
    result = cap_result(tool, body)
    if result.get("ok") is True and all(result.get(name) == value for name, value in body.items()):
        return result
    return cap_result(tool, short)


# ---- watchlist ----------------------------------------------------------

_ENTRY = frozenset({"action", "provider", "market_id"})
_ACTIONS = ("save", "remove")
_MAX_ENTRIES = 100
# The watchlist route's refusal of a market it cannot save or remove.
_INVALID_WATCH = {"valid": False, "code": "invalid_watch", "message": "Choose a valid prediction market."}


def _draft_watchlist(ctx: ToolContext, params: dict) -> dict:
    from krellbot.application.watchlist import _identity, saved_markets
    from krellbot.predictions.public_http import PredictionReadError

    entries = params.get("entries")
    if set(params) != {"entries"} or not isinstance(entries, list) or not 1 <= len(entries) <= _MAX_ENTRIES:
        message = "Send entries: 1 to 100 objects, each with action (save or remove), provider and market_id."
        return invalid_request(TOOL_DRAFT_WATCHLIST, message).to_dict()
    checked: list[tuple[str, str, str] | None] = []
    for entry in entries:
        try:
            if not isinstance(entry, dict) or entry.keys() != _ENTRY or entry["action"] not in _ACTIONS:
                raise ValueError
            checked.append((entry["action"], *_identity(entry)))
        except (KeyError, ValueError, TypeError):
            # The route's own answer to a body it cannot save or remove. Nothing that was sent is repeated.
            checked.append(None)
    saved: set[tuple[str, str]] = set()
    if any(checked):
        try:
            saved = {(row["provider"], row["market_id"]) for row in saved_markets(ctx.home)["items"]}
        except PredictionReadError as exc:
            return _refused(TOOL_DRAFT_WATCHLIST, exc.code, str(exc))
    rows = [
        dict(_INVALID_WATCH)
        if item is None
        else {"action": item[0], "provider": item[1], "market_id": item[2], "valid": True, "saved": item[1:] in saved}
        for item in checked
    ]
    short = [{name: row[name] for name in ("valid", "saved", "code", "message") if name in row} for row in rows]
    return _whole(TOOL_DRAFT_WATCHLIST, {"entries": rows}, {"entries": short, "values_omitted": True})


# ---- forecast -----------------------------------------------------------

_SPLIT_FROZEN = (
    "Markets offers an estimate only until the forecast split is locked. This split has been locked, so nothing is "
    "drafted."
)


def _draft_forecast(ctx: ToolContext, params: dict) -> dict:
    from krellbot.agent.tools_workstation import _FORECAST_FAULTS
    from krellbot.application.forecast_estimate import digest, forecast
    from krellbot.application.forecast_scores import frozen_scores
    from krellbot.application.forecasts import ForecastRegistry

    try:
        # The state the Markets screen reads before it offers the estimate form.
        state = frozen_scores(ctx.home)["state"]
    except _FORECAST_FAULTS:
        return _refused(TOOL_DRAFT_FORECAST, "forecasts_unavailable", "The local forecast records could not be read.")
    if state != "unlocked":
        # One answer for a locked or a revealed split, before any input is read, so it says nothing held back.
        return _refused(TOOL_DRAFT_FORECAST, "split_frozen", _SPLIT_FROZEN)
    try:
        # At the clock the estimate route reads.
        item = forecast(params, ForecastRegistry(ctx.home).clock())
    except ValueError:
        return _refused(
            TOOL_DRAFT_FORECAST, "invalid_estimate", "Check the contract, the counts, the source and both times."
        )
    body = {"forecast": item, "sha256": digest(item)}
    return _whole(TOOL_DRAFT_FORECAST, body, {"sha256": body["sha256"], "forecast_omitted": True})


# ---- experiment ---------------------------------------------------------

_EXPORT_FIELDS = (
    "Send source and only the text fields its export takes: rehearsal alone; event with pack and data; spot with "
    "pack, data, starting_cash, fee_bps, slippage_bps and slippage_mult."
)


def _draft_experiment(ctx: ToolContext, params: dict) -> dict:
    from krellbot.application import experiment_answers as answers
    from krellbot.application import experiment_export

    # The export route's checks, in its order: the shape, each field's size, then the source's own fields.
    if frozenset(params) not in experiment_export.EXPORTS.values() or not all(
        isinstance(value, str) for value in params.values()
    ):
        return _refused(TOOL_DRAFT_EXPERIMENT, "invalid_request", _EXPORT_FIELDS)
    for name, value in params.items():
        try:
            size = len(value.encode("utf-8"))
        except UnicodeEncodeError:
            # A lone surrogate: no UTF-8 file holds one.
            return _refused(TOOL_DRAFT_EXPERIMENT, "invalid_request", _EXPORT_FIELDS)
        if size > experiment_export.LIMITS[name]:
            return _refused(TOOL_DRAFT_EXPERIMENT, "too_large", answers.TOO_LARGE)
    if frozenset(params) != experiment_export.EXPORTS.get(params["source"]):
        return _refused(TOOL_DRAFT_EXPERIMENT, "invalid_request", _EXPORT_FIELDS)
    try:
        made = experiment_export.export(ctx.home, dict(params))
    except experiment_export.Refused as refusal:
        _status, code, message = refusal.args
        return _refused(TOOL_DRAFT_EXPERIMENT, code, message)
    short = {"sha256": made["sha256"], "draft": made["draft"], "document_omitted": True}
    return _whole(TOOL_DRAFT_EXPERIMENT, made, short)


# ---- paper risk ---------------------------------------------------------

# Each write route's body limit in bytes, and the words its screen gives a change the route refuses.
_LOSS_BYTES = 4096
_FAMILY_BYTES = 65536
_INVALID_LOSS = "Check the age, each currency and amount."
_INVALID_FAMILIES = "Check the event IDs, caps and currencies."
_UNREADABLE = {
    "paper_loss_unknown": "Krellbot could not read the saved loss limits.",
    "family_risk_unknown": "Krellbot could not read the saved event family limits.",
    "store_busy": "The local store is busy. Try again shortly.",
}


def _body_bytes(value: object) -> int:
    """The size of ``value`` as the Risk controls screen sends it: compact JSON in UTF-8."""
    text = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    # A lone surrogate is sent escaped, as six bytes.
    return len(text.encode("utf-8", "backslashreplace"))


def _current_loss(home) -> dict | str:
    from krellbot.application import global_loss

    try:
        policy = global_loss._policy(home)
    except (ValueError, TypeError, OSError, ArithmeticError):
        return "paper_loss_unknown"
    return {name: policy[name] for name in ("revision", "limits", "max_age_seconds")}


def _current_families(home) -> dict | str:
    from krellbot.agent.tools_workstation import _families

    report = _families(home)
    if "code" in report:
        return report["code"]
    return {"revision": report["revision"], "limits": report["limits"]}


def _draft_paper_risk(ctx: ToolContext, params: dict) -> dict:
    from krellbot.application import global_loss
    from krellbot.execution import family_risk

    tool = TOOL_DRAFT_PAPER_RISK
    if len(params) != 1 or not set(params) <= {"loss", "families"}:
        return invalid_request(tool, "Send exactly one of loss or families.").to_dict()
    ((kind, change),) = params.items()
    # The route's checks, in its order: the body's size, that it is one object, then its validator.
    if _body_bytes(change) > (_LOSS_BYTES if kind == "loss" else _FAMILY_BYTES):
        return _refused(tool, "payload_too_large", "The submitted data is too large.")
    if not isinstance(change, dict):
        return _refused(tool, "invalid_request", "Expected a JSON object with unique properties.")
    try:
        if kind == "loss":
            global_loss._validate(change)
        else:
            family_risk.validate_change(change)
    except (TypeError, ValueError):
        if kind == "loss":
            return _refused(tool, "invalid_loss_policy", _INVALID_LOSS)
        return _refused(tool, "invalid_family_limits", _INVALID_FAMILIES)
    current = _current_loss(ctx.home) if kind == "loss" else _current_families(ctx.home)
    if isinstance(current, str):
        return _refused(tool, current, _UNREADABLE[current])
    # Where the route would answer that the settings changed elsewhere.
    stale = change["revision"] != current["revision"]
    body = {kind: change, "current": current, "stale": stale}
    short = {"current": {"revision": current["revision"]}, "stale": stale, "values_omitted": True}
    return _whole(tool, body, short)


# ---- registration -------------------------------------------------------


def draft_specs() -> tuple[ToolSpec, ...]:
    """The draft tool specifications, in registration order. MCP clients only."""

    def spec(name: str, schema: dict, labels: tuple[str, ...], cost: str, description: str, handler) -> ToolSpec:
        return ToolSpec(
            name=name,
            effect="read",
            cost=cost,
            input_schema={**schema, "additionalProperties": False},
            labels=labels,
            description=description,
            handler=handler,
            actors=_MCP_ONLY,
        )

    return (
        spec(
            TOOL_DRAFT_WATCHLIST,
            {
                "type": "object",
                "properties": {
                    "entries": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": _MAX_ENTRIES,
                        "description": "The watchlist changes to check, in order.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "action": {"type": "string", "enum": list(_ACTIONS), "description": "save or remove."},
                                "provider": {"type": "string", "description": "kalshi or polymarket."},
                                "market_id": {"type": "string", "description": "The market's ID at that provider."},
                            },
                            "required": ["action", "provider", "market_id"],
                            "additionalProperties": False,
                        },
                    }
                },
                "required": ["entries"],
            },
            (),
            "light",
            "Check watchlist saves and removes with the watchlist's own ID rule, and whether each market is saved "
            "now. Changes nothing: save or remove in Markets.",
            _draft_watchlist,
        ),
        spec(
            TOOL_DRAFT_FORECAST,
            {
                "type": "object",
                "properties": {
                    "provider": {"type": "string", "description": "kalshi or polymarket."},
                    "market_id": {"type": "string", "description": "The contract's market ID."},
                    "cases": {"type": "integer", "minimum": 1, "description": "Comparable resolved cases."},
                    "yes": {"type": "integer", "minimum": 0, "description": "Of those, the cases that resolved YES."},
                    "source": {"type": "string", "description": "Where the counts come from, in your words."},
                    "as_of_ms": {"type": "integer", "description": "When the counts were taken (Unix ms), not later."},
                    "expires_at_ms": {
                        "type": "integer",
                        "description": "When the estimate expires (Unix ms): after now, within 30 days of as_of_ms.",
                    },
                },
                "required": ["provider", "market_id", "cases", "yes", "source", "as_of_ms", "expires_at_ms"],
            },
            (LABEL_NOT_ADVICE,),
            "light",
            "Work out the forecast Markets' estimate form would review from counts of past outcomes, and its sha256. "
            "Registers nothing: review and register it in Markets. Refused once the forecast split is locked.",
            _draft_forecast,
        ),
        spec(
            TOOL_DRAFT_EXPERIMENT,
            {
                "type": "object",
                "properties": {
                    "source": {
                        "type": "string",
                        "enum": ["rehearsal", "spot", "event"],
                        "description": "rehearsal alone, or spot or event with the files' text.",
                    },
                    "pack": {"type": "string", "description": "The pack file's text."},
                    "data": {"type": "string", "description": "The data file's text, or a spot pack's Research CSV."},
                    "starting_cash": {"type": "string", "description": "Spot only: the starting cash, e.g. 10000."},
                    "fee_bps": {"type": "string", "description": "Spot only: the fee in basis points, as digits."},
                    "slippage_bps": {"type": "string", "description": "Spot only: slippage in basis points."},
                    "slippage_mult": {"type": "string", "description": "Spot only: the slippage multiplier."},
                },
                "required": ["source"],
            },
            (LABEL_SIMULATED,),
            "heavy",
            "Record an experiment draft as Research's Export does: the document, its sha256 and what it claims. "
            "Saves nothing: a document too large to send is left out, and Export gives it from the same files.",
            _draft_experiment,
        ),
        spec(
            TOOL_DRAFT_PAPER_RISK,
            {
                "type": "object",
                "properties": {
                    "loss": {
                        "type": "object",
                        "description": "A loss limit change, as Risk controls saves it.",
                        "properties": {
                            "revision": {"type": "integer", "description": "The revision the change starts from."},
                            "limits": {
                                "type": "object",
                                "description": "Each currency's loss limit as a decimal string, such as pUSD.",
                            },
                            "max_age_seconds": {"type": "integer", "description": "The oldest price used, seconds."},
                        },
                    },
                    "families": {
                        "type": "object",
                        "description": "An event family limit change, as Risk controls saves it.",
                        "properties": {
                            "revision": {"type": "integer", "description": "The revision the change starts from."},
                            "limits": {
                                "type": "array",
                                "description": "Each family's events, max_loss and max_markets.",
                            },
                        },
                    },
                },
            },
            (LABEL_PAPER,),
            "light",
            "Check a loss limit or event family limit change (exactly one of loss or families) with its route's own "
            "validator, beside the current values; stale if the revision moved. Changes nothing: save it in Portfolio.",
            _draft_paper_risk,
        ),
    )


__all__ = [
    "DRAFT_TOOLS",
    "TOOL_DRAFT_EXPERIMENT",
    "TOOL_DRAFT_FORECAST",
    "TOOL_DRAFT_PAPER_RISK",
    "TOOL_DRAFT_WATCHLIST",
    "draft_specs",
]
