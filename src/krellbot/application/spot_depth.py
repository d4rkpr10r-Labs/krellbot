"""Explicitly selected historical depth, without fallback to earlier samples or paper balances."""

import json
import re
from contextlib import closing
from decimal import Decimal

from krellbot.application.observation_store import ObservationStore
from krellbot.application.spot_capture import _metadata
from krellbot.application.spot_variants import _digest
from krellbot.data.spot_books import DEPTH
from krellbot.domain.spot_fill_models import declaration
from krellbot.execution.spot_depth import walk, walk_queue
from krellbot.venues.paper import _fee_bps_for

# Only a book among the pair's latest observations can be chosen.
WINDOW = 64


def _chosen(home, venue, pair, sequence):
    """The chosen row, if it is among the pair's latest WINDOW observations.

    Only that row's sample is parsed, so an unreadable row elsewhere in the window refuses nothing else.
    """
    with closing(ObservationStore(home, read_only=True)._connect()) as conn:
        row = conn.execute(
            """SELECT * FROM (SELECT * FROM observation_v1 WHERE provider=? AND market_id=?
               ORDER BY sequence DESC LIMIT ?) WHERE sequence=?""",
            (f"spot-{venue}", pair, WINDOW, sequence),
        ).fetchone()
    if row is None:
        raise ValueError
    return {**row, "sample": None if row["sample"] is None else json.loads(row["sample"])}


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


def simulate(home, *, venue, pair, sequence, side, quantity, limit, queue=None):
    row = _chosen(home, venue, pair, sequence)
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
