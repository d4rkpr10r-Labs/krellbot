"""How the experiment commands read their files and the fixed words they answer in (X-10; ADRs 0952 and 0953).

Research's experiment routes (:mod:`krellbot.api.experiments`) and the MCP ``experiment`` read
(:mod:`krellbot.agent.tools_workstation`) both read a pack or data file here and answer in these words, so the two
never differ. Answers use fixed words, never exception text or anything that was sent.
"""

from __future__ import annotations

import json

from krellbot.pack.formats import pack_format
from krellbot.research import experiment_manifest as manifest

# Each file's limit in UTF-8 bytes, checked before it is parsed. A draft keeps its reader's own limit. A pack's
# canonical form holds at most 256 KiB, and its file may be indented.
FILE_LIMITS = {"document": manifest.MAX_BYTES, "pack": 1024 * 1024, "data": manifest.MAX_BYTES}
TOO_LARGE = "Each experiment file can hold at most 24 MiB, and a pack at most 1 MiB."
INVALID_FILE = "The pack and the data must each be one JSON file."
DRAFT_INVALID = "Invalid experiment draft."
VERIFY_INVALID = "Krellbot could not check this draft with these files."
# A Research CSV starts with its first column's name, which no JSON text can. A byte order mark before it still
# makes it a CSV, so the CSV's own check refuses it in its own words.
CSV_STARTS = ("ts_ms", "\ufeffts_ms")
# Only these words from the libraries may leave: each is fixed text that names no input.
PUBLIC_MESSAGES = frozenset(
    {
        # experiment_transfer
        "Invalid experiment draft bytes.",
        "Invalid experiment draft.",
        "Invalid experiment draft window.",
        "Experiment draft hash mismatch.",
        "Unrecognized embedded example.",
        "Choose the original pack and input data.",
        "The original pack or data hash does not match.",
        "Use the embedded example without extra attachments.",
        # experiment_verifier, and the manifest it seals and reads with
        "Unsupported experiment pack.",
        "Invalid experiment data.",
        "Invalid experiment candle.",
        (
            "Use the CSV exactly as Research saved it: its first line ts_ms,open,high,low,close,volume, then one row"
            " per bar, each ending in a line break."
        ),
        "A CSV names no market, so its pack must list exactly one. Use a krellbot.candles.v1 file with this pack.",
        "Invalid experiment settings.",
        "Invalid spot settings.",
        "Experiment needs more work than v1 allows.",
        "Experiment too large.",
        "Invalid experiment document.",
    }
)
# Why a home refuses a run. The library's own words name the pack's id, which can be the sender's text.
REFUSALS = {
    "holdout_overlap": "This data overlaps a holdout locked on this workstation",
    "holdout_lock_changed": "This workstation locked this strategy's holdout to other dates",
    "holdout_locks_unreadable": "Krellbot cannot read this workstation's holdout locks",
    "numeric_out_of_range": "The run went past the supported number range",
    # The sealed forecast holdout, in watch export's words (ADR 0829).
    "forecast_withheld": "The frozen forecast evaluation withholds this market until it is revealed",
    "forecasts_unavailable": "The local forecast records could not be read",
}
REFUSED = "This workstation refused the run"
# What the libraries raise for input they refuse. They promise ValueError; the rest is defence.
REFUSED_INPUT = (ValueError, RecursionError, TypeError, LookupError, AttributeError, ArithmeticError)


class FileRefused(Exception):
    """A pack or data file that is not one JSON file (:data:`INVALID_FILE`)."""


def public(exc: Exception, fallback: str) -> str:
    return str(exc) if str(exc) in PUBLIC_MESSAGES else fallback


def refusal(code: str, outcome: str) -> str:
    return f"{REFUSALS.get(code, REFUSED)}, so {outcome}."


def refused_result(result: dict) -> dict:
    """A refused verification in fixed words: a known reason keeps its code, and the message never comes from it."""
    code = result["reason"]
    return {
        **result,
        "reason": code if code in REFUSALS else "refused",
        "message": refusal(code, "it was not verified"),
    }


def no_number(_text):
    raise ValueError("Unsupported number.")


def parsed(text: str):
    """A pack or data file, read as the manifest reads JSON: object count first, then unique keys."""
    raw = text.encode("utf-8")
    if raw.count(b"{") + raw.count(b"[") > manifest._MAX_CONTAINERS:
        raise FileRefused
    try:
        return json.loads(text, object_pairs_hook=manifest._unique, parse_constant=no_number)
    except (ValueError, RecursionError):
        raise FileRefused from None


def is_research_csv(pack, text: str) -> bool:
    """Whether ``text`` is a spot pack's Research CSV, read as the attachment it stands for, rather than JSON."""
    return pack_format(pack) == "spot" and text.startswith(CSV_STARTS)
