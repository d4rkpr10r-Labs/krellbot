"""Score untrusted historical inputs in memory, independent of the local registry."""

from __future__ import annotations

import hashlib
import json
import re
import time
from decimal import Context, Decimal, localcontext

from krellbot.application.forecast_scores import _text, score
from krellbot.application.forecasts import HORIZONS, _valid
from krellbot.predictions.edge import MAX_AGE_MS

_METADATA = {"declared_ms", "close_ms", "outcome_ms", "result", "family", "quote"}


def _quote(quote, as_of, declared):
    if quote is None:
        return None
    if not isinstance(quote, dict) or set(quote) != {"at_ms", "yes_bid", "yes_ask"}:
        raise ValueError("Invalid quote fields.")
    at = quote["at_ms"]
    prices = (quote["yes_bid"], quote["yes_ask"])
    if (
        type(at) is not int
        or at < 0
        or not all(isinstance(p, str) and re.fullmatch(r"(?:0(?:\.[0-9]{1,18})?|1(?:\.0{1,18})?)", p) for p in prices)
    ):
        raise ValueError("Invalid quote.")
    bid, ask = map(Decimal, prices)
    if bid >= ask or at > as_of or not 0 < declared - at <= MAX_AGE_MS:
        return None
    with localcontext(Context(prec=48)):
        return {"midpoint": _text((bid + ask) / 2), "spread": _text(ask - bid)}


def _row(item, now):
    if not isinstance(item, dict) or not _METADATA <= item.keys():
        raise ValueError("Missing historical fields.")
    forecast = {k: v for k, v in item.items() if k not in _METADATA}
    declared, close, end = item["declared_ms"], item["close_ms"], item["outcome_ms"]
    if (
        type(declared) is not int
        or type(close) is not int
        or not 0 <= declared < close <= now
        or not _valid(forecast, declared)
        or declared + HORIZONS[forecast["horizon"]] > close
    ):
        raise ValueError("Invalid forecast timing or source.")
    result = item["result"]
    if result not in ("yes", "no", "void", "pending") or (
        (end is not None) if result == "pending" else (type(end) is not int or not close <= end <= now)
    ):
        raise ValueError("Invalid result or outcome time.")
    family = item["family"]
    if not isinstance(family, str) or not re.fullmatch("[A-Za-z0-9_-]{1,80}", family):
        raise ValueError("Invalid event family.")
    target = {"yes": "1", "no": "0"}.get(result)
    return {
        **forecast,
        "group": family,
        "outcome": "settled" if target is not None else result,
        "target_yes": target,
        "baseline": _quote(item["quote"], forecast["as_of_ms"], declared),
    }


def historical_scores(payload):
    if (
        not isinstance(payload, dict)
        or set(payload) != {"format", "rows"}
        or payload["format"] != "forecast-history/v1"
        or not isinstance(payload["rows"], list)
        or not 1 <= len(payload["rows"]) <= 2000
    ):
        raise ValueError("Expected a bounded v1 history.")
    now = time.time_ns() // 1_000_000
    contracts = {}
    rows = []
    for item in payload["rows"]:
        row = _row(item, now)
        key = (row["provider"], row["market_id"])
        identity = (row["group"], item["close_ms"], item["result"], item["outcome_ms"])
        if contracts.setdefault(key, identity) != identity:
            raise ValueError("Inconsistent history for one contract.")
        rows.append(row)
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()
    return {"origin": "unverified_history", "input_sha256": digest, "scores": score(rows)}
