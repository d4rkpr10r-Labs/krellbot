"""Explicitly selected historical depth, without fallback to earlier samples or paper balances."""

import re
from decimal import Decimal

from krellbot.application.observation_store import ObservationStore
from krellbot.application.spot_capture import _metadata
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
        or book["schema_version"] not in ("1", "stream/1")
        or not book["asks"]
        or not book["bids"]
        or not re.fullmatch("[0-9a-f]{64}", book["payload_sha256"])
        or book["max_levels_per_side"] != DEPTH
        or type(book["truncated"]) is not bool
        or (book["venue"] == "coinbase" and book["schema_version"] == "1") != (book["source_sequence"] is not None)
    ):
        raise ValueError
    return book


def simulate(home, *, venue, pair, sequence, side, quantity, limit, queue=None):
    rows = ObservationStore(home, read_only=True).history(f"spot-{venue}", pair, limit=64)
    row = next((r for r in rows if r["sequence"] == sequence), None)
    if row is None:
        raise ValueError
    book = recorded_book(row)
    inputs = {
        "side": side,
        "quantity": Decimal(quantity),
        "limit": None if limit is None else Decimal(limit),
        "fee_bps": _fee_bps_for(venue),
    }
    if queue is None:
        fill = walk(book, **inputs)
        fill["requested"] = quantity
    else:
        fill = walk_queue(book, **inputs, ahead=Decimal(queue["ahead"]), repeats=queue["repeats"])
        fill["queue"].update(ahead=queue["ahead"], order_quantity=quantity)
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
    return {**receipt, "receipt_sha256": _digest(receipt)}
