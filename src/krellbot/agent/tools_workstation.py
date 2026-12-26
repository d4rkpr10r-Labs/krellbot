"""MCP reads of the workstation's own evidence: watchlist, forecasts, experiment drafts, paper risk, Why different?

Five ``read`` tools (plan item O-04), offered to MCP clients only. Krell already has these screens beside her in the
workstation, and her whole tool listing goes to her model on every request, so her listing stays as it was.

Each tool calls the reader that the workstation's own route calls, and refuses with that route's code:

- ``watchlist``: the saved markets (:func:`krellbot.application.watchlist.saved_markets`), each with its latest
  capture (:func:`krellbot.application.capture.capture_coverage`). A saved title is provider text, so it is fenced
  as untrusted data.
- ``forecasts``: the forecast registry as Markets lists it (:meth:`ForecastRegistry.rows`, masked while a split is
  sealed) and the split's assessment (ADR 1206: counts only below a coverage floor). A split is never locked or
  revealed here. Each record's source and input version are the person's own words and are left out, and so is
  the split's digest, which only the reveal needs.
- ``experiment``: an experiment draft (X-10) read as the Research inspect command reads it, then rerun in memory
  as the verify command reruns it, when the draft carries the rehearsal or the original pack and data come with
  it. Refusals use those commands' codes and fixed words, never a library's text or anything that was sent.
- ``paper_risk``: whether new entries are frozen, then paper exposure, the loss limits, protections and the event
  family limits, each as its own route reads it, or that route's code in place of a section it cannot read.
- ``why_different``: an armed paper run beside its backtest replay (V-04), one bar: the first differing decision,
  or the bar at ``index``. No job manager is started, so stored research runs are not read: no run is linked, no user
  CSV is looked for (one is found only through a research run that used it), and the dataset compared can differ
  from the workstation's. The notes, a ``no_covering_dataset`` refusal and the description say so.

The four drafts registered beside these reads are :mod:`krellbot.agent.tools_drafts`.

Nothing here writes to the home, arms, changes a freeze or reaches the network; the core appends its audit record.
Handlers call ``krellbot.application`` readers. Beside those they import only the types those readers raise or take
and the venue registry: no route module, and no run, venue, execution, key, secret, live gate or preflight module.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from collections.abc import Callable

from krellbot.agent.core import (
    LABEL_NOT_ADVICE,
    LABEL_PAPER,
    LABEL_SIMULATED,
    AgentToolCore,
    ToolContext,
    ToolSpec,
    invalid_request,
)
from krellbot.agent.tools_drafts import DRAFT_TOOLS, draft_specs
from krellbot.agent.tools_read import _PUBLIC_TEXT_NOTICE, _public_prose, _refused, _schema, cap_result

TOOL_WATCHLIST = "watchlist"
TOOL_FORECASTS = "forecasts"
TOOL_EXPERIMENT = "experiment"
TOOL_PAPER_RISK = "paper_risk"
TOOL_WHY_DIFFERENT = "why_different"
# Registration order, and the order docs/mcp.md lists them in: the five reads, then the four drafts.
WORKSTATION_TOOLS: tuple[str, ...] = (
    TOOL_WATCHLIST,
    TOOL_FORECASTS,
    TOOL_EXPERIMENT,
    TOOL_PAPER_RISK,
    TOOL_WHY_DIFFERENT,
    *DRAFT_TOOLS,
)

_MCP_ONLY = frozenset({"mcp"})
_NO_PARAMS = "This read takes no parameters."

# ---- watchlist ----------------------------------------------------------


def _watchlist(ctx: ToolContext, params: dict) -> dict:
    from krellbot.application.capture import capture_coverage
    from krellbot.application.watchlist import saved_markets
    from krellbot.predictions.public_http import PredictionReadError

    if params:
        return invalid_request(TOOL_WATCHLIST, _NO_PARAMS).to_dict()
    try:
        saved = saved_markets(ctx.home)
        captured = {(row["provider"], row["market_id"]): row["latest"] for row in capture_coverage(ctx.home)["items"]}
    except PredictionReadError as exc:
        return _refused(TOOL_WATCHLIST, exc.code, str(exc))
    except (OSError, sqlite3.Error):
        # The capture route's own answer.
        return _refused(
            TOOL_WATCHLIST, "capture_unavailable", "The local capture archive could not be read or written."
        )
    items = []
    for row in saved["items"]:
        text, cut = _public_prose(row, detail=False)
        items.append(
            {
                "provider": row["provider"],
                "market_id": row["market_id"],
                "saved_at_ms": row["saved_at_ms"],
                "public_text": text,
                "public_text_truncated": cut,
                "latest": captured.get((row["provider"], row["market_id"])),
            }
        )
    body = {"notice": _PUBLIC_TEXT_NOTICE, "coverage": saved["coverage"], "count": len(items), "items": items}
    return cap_result(TOOL_WATCHLIST, body, drop_back=("items",))


# ---- forecasts ----------------------------------------------------------

# What a registry record shows. Its source and input version are the person's own words, never sent.
_FORECAST_FIELDS: tuple[str, ...] = (
    "provider",
    "market_id",
    "horizon",
    "probability_yes",
    "skip_reason",
    "as_of_ms",
    "expires_at_ms",
    "declared_ms",
    "outcome",
    "outcome_ms",
    "target_yes",
    "decided_ms",
)
# What the forecast routes treat as unreadable records: no records at all, never unmasked ones or a partial score.
_FORECAST_FAULTS = (
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    ArithmeticError,
    RecursionError,
    sqlite3.Error,
    OSError,
)


def _forecasts(ctx: ToolContext, params: dict) -> dict:
    from krellbot.application.forecast_assessment import assess
    from krellbot.application.forecast_scores import frozen_scores
    from krellbot.application.forecasts import ForecastRegistry

    if params:
        return invalid_request(TOOL_FORECASTS, _NO_PARAMS).to_dict()
    try:
        rows = ForecastRegistry(ctx.home).rows()
        assessment = assess(frozen_scores(ctx.home))
    except _FORECAST_FAULTS:
        return _refused(TOOL_FORECASTS, "forecasts_unavailable", "The local forecast records could not be read.")
    forecasts = [{name: row[name] for name in _FORECAST_FIELDS if name in row} for row in rows]
    # The digest commits to the held-back records. Only the reveal, which this tool never makes, needs it.
    assessment.pop("sha256", None)
    body = {"count": len(forecasts), "forecasts": forecasts, "assessment": assessment}
    return cap_result(TOOL_FORECASTS, body, drop_back=("forecasts",))


# ---- experiment ---------------------------------------------------------

_EXPERIMENT_FIELDS = frozenset({"document", "pack", "data"})


def _experiment_fields(params: dict) -> tuple[dict | None, dict | None]:
    """The text fields, checked as the experiment routes check theirs: their shape, then each one's size."""
    from krellbot.application import experiment_answers as answers

    fields = dict(params)
    if set(fields) - _EXPERIMENT_FIELDS or "document" not in fields or ("pack" in fields) != ("data" in fields):
        message = "Send document, the draft's text, and optionally both pack and data, the original files' text."
        return None, invalid_request(TOOL_EXPERIMENT, message).to_dict()
    for name, value in fields.items():
        try:
            size = len(value.encode("utf-8")) if isinstance(value, str) else None
        except UnicodeEncodeError:
            # A lone surrogate: no UTF-8 file holds one.
            size = None
        if size is None:
            return None, invalid_request(TOOL_EXPERIMENT, f"{name} must be text that UTF-8 can encode.").to_dict()
        if size > answers.FILE_LIMITS[name]:
            return None, _refused(TOOL_EXPERIMENT, "too_large", answers.TOO_LARGE)
    return fields, None


def _experiment(ctx: ToolContext, params: dict) -> dict:
    from krellbot.application import experiment_answers as answers
    from krellbot.application import experiment_transfer as transfer
    from krellbot.application.experiment_verifier import csv_attachment, verify

    fields, refusal = _experiment_fields(params)
    if refusal is not None:
        return refusal
    document = fields["document"].encode("utf-8")
    try:
        draft = transfer.inspect(document)
    except answers.REFUSED_INPUT as exc:
        return _refused(TOOL_EXPERIMENT, "invalid_draft", answers.public(exc, answers.DRAFT_INVALID))
    result = None
    if draft["embedded"] or "pack" in fields:
        try:
            files = {}
            if "pack" in fields:
                pack, text = answers.parsed(fields["pack"]), fields["data"]
                data = csv_attachment(pack, text) if answers.is_research_csv(pack, text) else answers.parsed(text)
                files = {"pack": pack, "data": data}
            body, data = transfer.attach(document, **files)
            result = verify(ctx.home, body, data)
        except answers.FileRefused:
            return _refused(TOOL_EXPERIMENT, "invalid_file", answers.INVALID_FILE)
        except answers.REFUSED_INPUT as exc:
            return _refused(TOOL_EXPERIMENT, "invalid_draft", answers.public(exc, answers.VERIFY_INVALID))
        if result["status"] == "refused":
            result = answers.refused_result(result)
    body = {"sha256": hashlib.sha256(document).hexdigest(), "draft": draft, "result": result}
    return cap_result(TOOL_EXPERIMENT, body)


# ---- paper risk ---------------------------------------------------------


def _section(read: Callable[[], dict], faults: tuple[type[BaseException], ...], code: str) -> dict:
    try:
        return read()
    except faults:
        return {"code": code}


def _families(home) -> dict:
    from krellbot.application.exposure import family_report
    from krellbot.storage.database import OperationalStore, StoreBusy, StoreError

    try:
        return family_report(OperationalStore(home / "ops.sqlite"))
    except StoreBusy:
        return {"code": "store_busy"}
    except (StoreError, sqlite3.Error, ValueError, TypeError, KeyError, ArithmeticError, OSError, RecursionError):
        return {"code": "family_risk_unknown"}


def _paper_risk(ctx: ToolContext, params: dict) -> dict:
    from krellbot.application import global_loss
    from krellbot.application.exposure import paper_exposure
    from krellbot.application.paper import paper_entry_generation
    from krellbot.application.protection_report import protection_report

    if params:
        return invalid_request(TOOL_PAPER_RISK, _NO_PARAMS).to_dict()
    home = ctx.home
    body = {
        # No entry generation while new entries are frozen: the freeze the loss route reports.
        "frozen": paper_entry_generation(home) is None,
        "exposure": paper_exposure(home),
        "loss": _section(
            lambda: global_loss.report(home), (ValueError, TypeError, OSError, ArithmeticError), "paper_loss_unknown"
        ),
        "protections": _section(
            lambda: protection_report(home),
            (OSError, ValueError, TypeError, ArithmeticError),
            "protections_unavailable",
        ),
        "families": _families(home),
    }
    # No list is shortened: a partial risk view could read as a complete one, so one too large is refused.
    return cap_result(TOOL_PAPER_RISK, body)


# ---- why different? -----------------------------------------------------

# The replay comparison route's pair rule.
_PAIR_RE = re.compile(r"[A-Z0-9][A-Z0-9-]{2,23}")
# The route's start: at most 10 digits.
_INDEX_LIMIT = 10**10


def _why_different(ctx: ToolContext, params: dict) -> dict:
    from krellbot.application.paper_replay_compare import ComparisonPage, project_replay_compare
    from krellbot.pack.venue_registry import paper_venues

    if set(params) - {"venue", "pair", "index"}:
        return invalid_request(TOOL_WHY_DIFFERENT, "Send venue, pair and optionally index, nothing else.").to_dict()
    venue, pair, index = params.get("venue"), params.get("pair"), params.get("index")
    if not isinstance(venue, str) or venue not in paper_venues(2):
        return invalid_request(TOOL_WHY_DIFFERENT, "venue must be a known venue id, e.g. coinbase").to_dict()
    if not isinstance(pair, str) or _PAIR_RE.fullmatch(pair) is None:
        return invalid_request(TOOL_WHY_DIFFERENT, "pair must be a pair id such as ETH-USD or BTCUSDT").to_dict()
    if index is not None and (type(index) is not int or not 0 <= index < _INDEX_LIMIT):
        return invalid_request(TOOL_WHY_DIFFERENT, "index must be a whole number from 0, the bar to open.").to_dict()
    try:
        report = project_replay_compare(ctx.home, venue=venue, pair=pair, page=ComparisonPage(index, 1))
    except Exception:  # noqa: BLE001 - as the route: any failure reads "unavailable", never its text.
        return _refused(TOOL_WHY_DIFFERENT, "replay_compare_unavailable", "Krellbot could not compare this paper run.")
    if report is None:
        return _refused(TOOL_WHY_DIFFERENT, "no_paper_arm", "No paper run is armed on this market.")
    # One bar, so nothing is shortened: a report too large is refused rather than cut.
    return cap_result(TOOL_WHY_DIFFERENT, {"report": report})


# ---- registration -------------------------------------------------------


def _closed(schema: dict) -> dict:
    """``schema`` with no other properties allowed: each handler refuses any other field too."""
    return {**schema, "additionalProperties": False}


def workstation_specs() -> tuple[ToolSpec, ...]:
    """The workstation read tool specifications, in registration order. MCP clients only."""

    def spec(name: str, schema: dict, labels: tuple[str, ...], cost: str, description: str, handler) -> ToolSpec:
        return ToolSpec(
            name=name,
            effect="read",
            cost=cost,
            input_schema=schema,
            labels=labels,
            description=description,
            handler=handler,
            actors=_MCP_ONLY,
        )

    return (
        spec(
            TOOL_WATCHLIST,
            _closed(_schema()),
            (),
            "light",
            "Saved prediction markets by provider, each with its latest capture; titles are fenced provider text.",
            _watchlist,
        ),
        spec(
            TOOL_FORECASTS,
            _closed(_schema()),
            (LABEL_NOT_ADVICE,),
            "light",
            "Your forecast records as Markets lists them, held-back outcomes withheld, and the split's assessment "
            "(counts only below a coverage floor). Never locks or reveals a split.",
            _forecasts,
        ),
        spec(
            TOOL_EXPERIMENT,
            _closed(
                _schema(
                    {
                        "document": {
                            "type": "string",
                            "description": "An experiment draft's text, as Research saves it.",
                        },
                        "pack": {"type": "string", "description": "The original pack file's text, sent with data."},
                        "data": {
                            "type": "string",
                            "description": "The original data file's text, or a spot pack's Research CSV.",
                        },
                    },
                    ["document"],
                )
            ),
            (LABEL_SIMULATED,),
            "heavy",
            "Read what an experiment draft claims, then rerun it in memory if it carries the rehearsal or comes "
            "with its original pack and data. Writes nothing.",
            _experiment,
        ),
        spec(
            TOOL_PAPER_RISK,
            _closed(_schema()),
            (LABEL_PAPER,),
            "light",
            "Whether new entries are frozen, paper exposure per pool, the loss limits, protections and event family "
            "limits.",
            _paper_risk,
        ),
        spec(
            TOOL_WHY_DIFFERENT,
            _closed(
                _schema(
                    {
                        "venue": {"type": "string", "description": "Venue id, for example coinbase."},
                        "pair": {"type": "string", "description": "Pair id, for example ETH-USD."},
                        "index": {
                            "type": "integer",
                            "minimum": 0,
                            "description": "The bar to open, from 0. Leave out for the first differing decision.",
                        },
                    },
                    ["venue", "pair"],
                )
            ),
            (LABEL_PAPER, LABEL_SIMULATED),
            "heavy",
            "An armed paper run beside a backtest replay of the same bars, one bar at a time: the first differing "
            "decision, or the bar at index. Stored research runs are not read, so no run is linked, no user CSV is "
            "looked for, and the dataset can differ from Why different? in the workstation.",
            _why_different,
        ),
    )


def register_workstation_tools(core: AgentToolCore) -> None:
    """Register the workstation reads and drafts on ``core``. Idempotent (``core.has``)."""
    for spec in (*workstation_specs(), *draft_specs()):
        if not core.has(spec.name):
            core.register(spec)


__all__ = [
    "TOOL_EXPERIMENT",
    "TOOL_FORECASTS",
    "TOOL_PAPER_RISK",
    "TOOL_WATCHLIST",
    "TOOL_WHY_DIFFERENT",
    "WORKSTATION_TOOLS",
    "register_workstation_tools",
    "workstation_specs",
]
