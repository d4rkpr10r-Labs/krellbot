"""Score forecasts made after the fact from one document, in memory (ADR 1205).

Nothing in the home is read or written: not the forecast registry, the frozen
split or the capture archive. A reading gives a midpoint only if it passes the
checks the lock makes on one reading, and the frozen scorer computes every score
(ADR 1203). The document chooses its readings and declares what they hold, as it
declares times, probabilities, events and outcomes.
"""

from __future__ import annotations

import json
import re
import time
from decimal import localcontext

from krellbot.application.forecast_scores import _CONTEXT, sample_baseline, score
from krellbot.application.forecast_split import _groups, _identity
from krellbot.application.forecasts import HORIZONS, _valid
from krellbot.application.markets import PROVIDERS
from krellbot.domain.event_contract import _TICKER, PRODUCTION, EventContractId
from krellbot.predictions.replay import FORMAT, _check_tokens, _digest, _frame

HISTORY = "forecast-history/v1"
MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 2000
# What each part of the answer rests on. A digest only identifies the bytes that
# were read: the document's and each reading's observation. Everything a reading
# holds (prices, capture times, source label) is declared like the rest, and so
# are the midpoints worked out from it. A typed-in book pairs like a captured one.
BASIS = {
    "document_bytes": "sha256",
    "reading_bytes": "sha256",
    "reading_contents": "declared",
    "midpoints": "declared",
    "times": "declared",
    "probabilities": "declared",
    "outcomes": "declared",
    "events": "declared",
}
_HISTORY_FIELDS = frozenset({"declared_ms", "close_ms", "event_ticker", "family", "result", "outcome_ms", "reading"})
_TARGETS = {"yes": "1", "no": "0", "void": None, "pending": None}
_FAMILY = re.compile(r"[A-Za-z0-9_-]{1,80}")
_READING = {"format", "provider", "market_id", "source", "observations"}


def _canonical(payload):
    """The document as UTF-8 JSON. NaN, an infinite number or a lone surrogate anywhere refuses it."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False, ensure_ascii=False).encode()


def _reading(reading, provider, market):
    """One recorded observation of the row's own contract, read as replay reads a recording."""
    if reading is None:
        return None
    if not isinstance(reading, dict) or reading.keys() != _READING:
        raise ValueError("Invalid reading fields.")
    if (
        reading["format"] != FORMAT
        or reading["provider"] != provider
        or reading["market_id"] != market
        or reading["source"] not in ("Fixture", PROVIDERS[provider] + " public data")
        or not isinstance(reading["observations"], list)
        or len(reading["observations"]) != 1
    ):
        raise ValueError("A reading must hold one observation of its own contract.")
    if provider == "polymarket":
        _check_tokens(reading["observations"], market)
    _frame(reading["observations"][0], EventContractId(provider, PRODUCTION, market))
    return reading


def _row(item, now):
    if not isinstance(item, dict) or not _HISTORY_FIELDS <= item.keys():
        raise ValueError("Missing historical fields.")
    forecast = {k: v for k, v in item.items() if k not in _HISTORY_FIELDS}
    declared, close, outcome, result = item["declared_ms"], item["close_ms"], item["outcome_ms"], item["result"]
    # The forecast's own fields, as the registry checks them, with the declared decision time as now.
    if type(declared) is not int or type(close) is not int or not _valid(forecast, declared):
        raise ValueError("Invalid forecast or decision time.")
    if not declared < close <= now or declared + HORIZONS[forecast["horizon"]] > close:
        raise ValueError("A forecast must come at least its horizon before a past close.")
    if not isinstance(result, str) or result not in _TARGETS:
        raise ValueError("Invalid result.")
    if (outcome is not None) if result == "pending" else (type(outcome) is not int or not close <= outcome <= now):
        raise ValueError("Invalid outcome time.")
    event, family = item["event_ticker"], item["family"]
    if not (
        isinstance(event, str) and _TICKER.fullmatch(event) and isinstance(family, str) and _FAMILY.fullmatch(family)
    ):
        raise ValueError("Invalid event or family.")
    reading = _reading(item["reading"], forecast["provider"], forecast["market_id"])
    return {**forecast, "declared_ms": declared, "close_ms": close, "event_ticker": event}, reading


def historical_scores(payload, *, clock_ms=None):
    """Scores for one forecast-history document. A document that is not valid raises ValueError.

    Every decimal step runs in the scorer's private context, so the caller's
    context cannot change a result.
    """
    now = (clock_ms or (lambda: time.time_ns() // 1_000_000))()
    try:
        with localcontext(_CONTEXT):
            return _scores(payload, now)
    except (TypeError, LookupError, AttributeError, ArithmeticError, RecursionError) as exc:
        raise ValueError("Invalid forecast history.") from exc


def _scores(payload, now):
    if (
        not isinstance(payload, dict)
        or payload.keys() != {"format", "rows"}
        or payload["format"] != HISTORY
        or not isinstance(payload["rows"], list)
        or not 1 <= len(payload["rows"]) <= MAX_ROWS
        or len(_canonical(payload)) > MAX_BYTES
    ):
        raise ValueError("Expected a bounded forecast history.")
    parsed = [_row(item, now) for item in payload["rows"]]
    seen, contracts, links = set(), {}, []
    for (row, _), item in zip(parsed, payload["rows"], strict=True):
        if _identity(row) in seen:
            raise ValueError("Duplicate forecast.")
        seen.add(_identity(row))
        # Every horizon of one contract declares the same event, family and outcome.
        evidence = (row["event_ticker"], item["family"], row["close_ms"], item["result"], item["outcome_ms"])
        if contracts.setdefault((row["provider"], row["market_id"]), evidence) != evidence:
            raise ValueError("Inconsistent history for one contract.")
        links.append([row["provider"] + ":" + row["event_ticker"], "family:" + item["family"]])
    # A shared provider event or family joins rows into one event group, as the split does.
    group = _groups(links)
    excluded = dict.fromkeys(("skipped", "pending", "void"), 0)
    scored, readings = [], []
    for (row, reading), item, (event, _) in zip(parsed, payload["rows"], links, strict=True):
        target = _TARGETS[item["result"]]
        if row["probability_yes"] is None:
            excluded["skipped"] += 1
            continue
        if target is None:
            excluded[item["result"]] += 1
            continue
        saved = sample_baseline(row, reading) if reading is not None else None
        if saved is not None:
            provider, market, horizon = _identity(row)
            readings.append(
                {"provider": provider, "market_id": market, "horizon": horizon, "frame_sha256": saved["frame_sha256"]}
            )
        scored.append({**row, "outcome": "settled", "target_yes": target, "group": group(event), "baseline": saved})
    data = {
        "format": "forecast-history-scores/v1",
        "made": "after_the_fact",
        "registry": "untouched",
        "basis": dict(BASIS),
        "input_sha256": _digest(payload),
        "excluded": excluded,
        "readings": sorted(readings, key=lambda r: (r["provider"], r["market_id"], r["horizon"])),
        "scores": score(scored),
    }
    return {**data, "result_sha256": _digest(data)}
