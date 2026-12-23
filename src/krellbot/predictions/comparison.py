"""Read local paper checks in execution order. Compare evidence, never infer causation."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from itertools import zip_longest

from krellbot.application.markets import _clean
from krellbot.storage.read_only import read_sqlite_snapshot

_DIMENSIONS = ("data", "timing", "gate", "fill", "cost", "settlement")
# Evidence is a by-product of a check. Input it cannot hash leaves the check unmatched, never refused.
_UNHASHABLE = (KeyError, TypeError, ValueError, AttributeError, RecursionError)


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def observe_market(trace, market, native_ids):
    try:
        # Hash the fields as a recording stores them. Capture strips control characters from provider prose.
        fields = _clean(market.to_dict())
        outcome = {
            k: fields.pop(k) for k in ("result", "settled_ts_ms", "settlement_value", "lifecycle", "provider_status")
        }
        trace.update(
            version=1,
            provider=market.id.provider,
            market_id=market.id.market_ticker,
            event=market.event_ticker,
            native_sha256=_digest(native_ids) if native_ids else None,
            market_ms=fields.pop("observed_at_ms"),
            market_sha256=_digest(fields),
            outcome_sha256=_digest(outcome),
            books=[],
        )
    except _UNHASHABLE:
        trace.clear()


def observe_book(trace, raw, native_ids):
    if "books" not in trace:
        return
    try:
        if trace["provider"] == "polymarket" and trace["native_sha256"] != _digest(native_ids):
            trace["native_sha256"] = None
        sides = ("yes_asks", "yes_bids", "no_asks", "no_bids")
        # Hash only native data consumed by the paper engine. The Kalshi NO leg is derived.
        levels = [
            [(str(row["price"]), str(row["quantity"])) for row in raw[side]]
            for side in sides
            if side in raw and (trace["provider"] == "polymarket" or side.startswith("yes"))
        ]
        trace["books"].append({"at_ms": raw["observed_at_ms"], "sha256": _digest(levels)})
    except _UNHASHABLE:
        trace.clear()


def _summary(decision):
    """Exclude user text, local order identifiers and provider payloads."""
    if not decision or "comparison" not in decision:
        return None
    trace = decision["comparison"]
    stamps = [trace["checked_ms"], trace["market_ms"], *(b["at_ms"] for b in trace["books"])]
    digests = [
        decision["pack_revision"],
        trace["market_sha256"],
        trace["outcome_sha256"],
        *(b["sha256"] for b in trace["books"]),
    ]
    if trace["provider"] == "polymarket":
        digests.append(trace["native_sha256"])
    if (
        type(trace["version"]) is not int
        or trace["version"] != 1
        or trace["provider"] not in ("kalshi", "polymarket")
        or (trace["provider"] == "kalshi" and trace["native_sha256"] is not None)
        or any(type(stamp) is not int or not 0 <= stamp <= 253402300799999 for stamp in stamps)
        or any(not isinstance(h, str) or not re.fullmatch("[0-9a-f]{64}", h) for h in digests)
        or any(not isinstance(decision[key], str) for key in ("status", "reason"))
        or any(not isinstance(trace[key], str) for key in ("provider", "market_id", "event"))
    ):
        return None
    order = decision.get("order") or {}
    position = decision.get("position") or {}
    return {
        "provider": trace["provider"],
        "market_id": trace["market_id"],
        "event": trace["event"],
        "native_sha256": trace["native_sha256"],
        "pack_revision": decision["pack_revision"],
        "at_ms": trace["checked_ms"],
        "status": decision["status"],
        "reason": decision["reason"],
        "intent": decision.get("intent"),
        "quantity": decision.get("quantity"),
        "price": decision.get("limit_price"),
        "filled": order.get("filled"),
        "fee": order.get("fee"),
        "cash_change": order.get("cash_change"),
        "payout": position.get("payout"),
    }


def _dimensions(decision):
    trace = decision["comparison"]
    order = decision.get("order") or {}
    position = decision.get("position") or {}
    return {
        "data": (trace["market_sha256"], [b["sha256"] for b in trace["books"]]),
        "timing": (
            trace["checked_ms"],
            trace["market_ms"],
            [b["at_ms"] for b in trace["books"]],
            decision.get("decision_book_ms"),
        ),
        "gate": (decision["status"], decision["reason"]),
        "fill": (
            decision.get("intent"),
            decision.get("quantity"),
            decision.get("limit_price"),
            order.get("intent"),
            order.get("requested"),
            order.get("filled"),
            [(f["quantity"], f["price"]) for f in order.get("fills", [])],
        ),
        "cost": (
            decision.get("fee_model"),
            decision.get("fee_schedule"),
            decision.get("estimated_cost"),
            order.get("fee"),
            order.get("cash_change"),
            position.get("fees"),
        ),
        "settlement": (
            trace["outcome_sha256"],
            position.get("status"),
            position.get("settled_quantity"),
            position.get("payout"),
            position.get("realized_pnl"),
        ),
    }


def _differs(key, left, right):
    if key != "data":
        return left != right
    # Compare the market and the books both checks read, in order. A book only one side read differs in timing.
    (market, books), (other, other_books) = left, right
    return market != other or any(x != y for x, y in zip(books, other_books, strict=False))


def _paper(raw):
    try:
        decision = json.loads(raw)
        if _summary(decision) is None:
            return None
        _dimensions(decision)
        return decision
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
        return None


def _read(home, run_id, limit):
    def select(db):
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='prediction_ticks'").fetchone():
            return [], 0
        count = db.execute("SELECT COUNT(*) FROM prediction_ticks WHERE run_id=?", (run_id,)).fetchone()[0]
        rows = db.execute(
            "SELECT request_id,decision FROM prediction_ticks WHERE run_id=? ORDER BY rowid LIMIT ?", (run_id, limit)
        )
        return [(_paper(raw), rid) for rid, raw in rows], count

    try:
        return read_sqlite_snapshot(home / "ops.sqlite", select, missing=([], 0))
    except (OSError, sqlite3.Error) as exc:
        raise ValueError("Paper history unavailable.") from exc


def compare(home, run_id, decisions):
    """Ordinal comparison. Read one extra paper row for the first unmatched tail."""
    rows, n = _read(home, run_id, len(decisions) + 1)
    total = max(n, len(decisions))
    counts = dict.fromkeys((*_DIMENSIONS, "unmatched"), 0)
    counts["unmatched"] = n - len(rows)
    first = None
    earliest = {}
    same = 0
    for index, (row, replay) in enumerate(zip_longest(rows, decisions)):
        paper, rid = row or (None, None)
        a, b = _summary(paper), _summary(replay)
        categories = []
        if a and b:
            left, right = _dimensions(paper), _dimensions(replay)
            categories.extend(k for k in _DIMENSIONS if _differs(k, left[k], right[k]))
        if (
            not a
            or not b
            or paper.get("request_id") != rid
            or any(a[k] != b[k] for k in ("provider", "market_id", "event", "native_sha256", "pack_revision"))
        ):
            categories.append("unmatched")
        if categories:
            for category in categories:
                counts[category] += 1
                earliest.setdefault(category, index)
            if first is None:
                first = {"index": index, "categories": categories, "paper": a, "replay": b}
        else:
            same += 1
    return {
        "version": 1,
        "run_id": run_id,
        "paper_count": n,
        "replay_count": len(decisions),
        "total": total,
        "same": same,
        "counts": counts,
        "first_difference": first,
        # A difference in one category can sit behind an earlier one in another, such as timing.
        "first_divergence": {k: earliest.get(k) for k in _DIMENSIONS},
        "first_unknown": earliest.get("unmatched"),
    }
