"""Explicitly selected historical depth, without fallback to earlier samples or paper balances."""

import re
from decimal import Decimal

from krellbot.application.observation_store import ObservationStore
from krellbot.application.spot_capture import INTERVAL_MS, _metadata
from krellbot.application.spot_variants import _digest
from krellbot.data.spot_books import DEPTH
from krellbot.domain.spot_fill_models import declaration
from krellbot.execution.spot_depth import walk, walk_queue
from krellbot.venues.paper import _fee_bps_for


def recorded_book(row):
    _metadata(row)
    book = row["sample"]
    if (
        not book
        or book["schema_version"] != "1"
        or not book["asks"]
        or not book["bids"]
        or not re.fullmatch("[0-9a-f]{64}", book["payload_sha256"])
        or book["max_levels_per_side"] != DEPTH
        or type(book["truncated"]) is not bool
        or (book["venue"] == "coinbase") != (book["source_sequence"] is not None)
    ):
        raise ValueError
    return book


def valid_study(value):
    return (
        isinstance(value, dict)
        and value.keys() == {"model", "delay_ms"}
        and value["model"] == "recorded_latency_v1"
        and type(value["delay_ms"]) is int
        and 1 <= value["delay_ms"] <= 300000
    )


def _match(book, inputs, quantity, queue):
    if queue is None:
        fill = walk(book, **inputs)
        fill["requested"] = quantity
    else:
        fill = walk_queue(book, **inputs, ahead=Decimal(queue["ahead"]), repeats=queue["repeats"])
        fill["queue"].update(ahead=queue["ahead"], order_quantity=quantity)
    return fill


def _delayed(rows, start, target_ms, inputs):
    """Only the first observed book at or after the target can be used. Never cross a hole."""
    previous = start
    for current in rows[rows.index(start) + 1 :]:
        if (
            current["sequence"] != previous["sequence"] + 1
            or current["gap"] is not None
            or not 0 < current["observed_ms"] - previous["observed_ms"] < 2 * INTERVAL_MS
        ):
            return None, "gap"
        try:
            book = recorded_book(current)
            # Check both entire sides before narrowing the visible levels.
            walk(book, **inputs)
        except (ValueError, KeyError, TypeError):
            return None, "invalid_book"
        if current["observed_ms"] >= target_ms:
            return current, None
        previous = current
    return None, "not_recorded"


def _study(options, baseline, rows, start, inputs, quantity, queue, origin):
    if not valid_study(options):
        raise ValueError
    variants = []
    delay = options["delay_ms"]
    delayed, reason = _delayed(rows, start, origin + delay, inputs)
    for requested, row in ((0, start), (delay, delayed)):
        for depth in (1, DEPTH):
            scenario = {"delay_ms": requested, "levels": depth}
            if not row:
                variants.append({**scenario, "status": "unavailable", "reason": reason})
                continue
            book = row["sample"]
            clipped = {side: book[side][:depth] for side in ("bids", "asks")}
            fill = _match(clipped, inputs, quantity, queue)
            variants.append(
                {
                    **scenario,
                    "sequence": row["sequence"],
                    "effective_delay_ms": row["observed_ms"] - origin if requested else 0,
                    "book_sha256": _digest(book),
                    "ordered_fill_sha256": _digest(fill["legs"]),
                    "ledger_delta_sha256": _digest([fill["cash_delta"], fill["quantity_delta"]]),
                    **{key: fill[key] for key in ("status", "filled", "remaining", "fee", "cash_delta")},
                }
            )
    study = {**options, "baseline_sha256": baseline, "variants": variants}
    return {**study, "study_sha256": _digest(study)}


def simulate(home, *, venue, pair, sequence, side, quantity, limit, queue=None, sensitivity=None, research=None):
    rows = ObservationStore(home, read_only=True).from_sequence(
        f"spot-{venue}", pair, sequence, limit=64 if sensitivity else 1
    )
    if not rows or rows[0]["sequence"] != sequence:
        raise ValueError
    row = rows[0]
    book = recorded_book(row)
    origin = row["observed_ms"]
    if research is not None:
        origin = research["bar_ts"]
        if (
            row["gap"] is not None
            or _digest(book) != research["book_sha256"]
            or origin - row["observed_ms"] != research["age_ms"]
        ):
            raise ValueError
    inputs = {
        "side": side,
        "quantity": Decimal(quantity),
        "limit": None if limit is None else Decimal(limit),
        "fee_bps": research["fee_bps"] if research is not None else _fee_bps_for(venue),
    }
    fill = _match(book, inputs, quantity, queue)
    model = {**declaration("depth_constrained", None), "size": "observed_depth_only"}
    receipt = {
        "schema_version": "1",
        "venue": venue,
        "pair": pair,
        "sequence": sequence,
        "observed_ms": row["observed_ms"],
        "gap": row["gap"],
        "fill_model": model,
        "book_sha256": _digest(book),
        "ordered_fill_sha256": _digest(fill["legs"]),
        "ledger_delta_sha256": _digest([fill["cash_delta"], fill["quantity_delta"]]),
        **fill,
        "limit": limit,
    }
    if research is not None:
        receipt["research"] = {
            k: research[k] for k in ("job_id", "bar_ts", "study_sha256", "run_id", "receipt_sha256", "original")
        }
    result = {**receipt, "receipt_sha256": _digest(receipt)}
    if sensitivity is not None:
        result["sensitivity"] = _study(
            sensitivity, result["receipt_sha256"], rows, row, inputs, quantity, queue, origin
        )
    return result
