"""Isolated inventory-backed maker quotes on a contiguous run of public snapshots."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Context, Decimal, localcontext

from krellbot.application.observation_store import ObservationStore
from krellbot.application.spot_capture import INTERVAL_MS
from krellbot.application.spot_depth import recorded_book
from krellbot.application.spot_variants import _digest
from krellbot.data.spot_books import _AMOUNT, supported
from krellbot.domain.spot_fill_models import declaration
from krellbot.execution.spot_depth import walk
from krellbot.venues.paper import _fee_bps_for

ZERO = Decimal(0)
_AMOUNTS = {"cash", "inventory", "max_inventory", "quantity"}
_INTS = {"first", "last", "lifetime", "reprice_bps"}


def validate(plan):
    if (
        not isinstance(plan, dict)
        or set(plan) != _AMOUNTS | _INTS | {"venue", "pair", "frozen"}
        or not supported(plan["venue"], plan["pair"])
        or any(type(plan[k]) is not int for k in _INTS)
        or not (0 < plan["first"] < plan["last"] <= plan["first"] + 63)
        or not 1 <= plan["lifetime"] <= 63
        or not 0 <= plan["reprice_bps"] <= 10000
        or any(not isinstance(plan[k], str) or not _AMOUNT.fullmatch(plan[k]) for k in _AMOUNTS)
        or not 0 < Decimal(plan["quantity"]) <= Decimal(plan["max_inventory"])
        or Decimal(plan["inventory"]) > Decimal(plan["max_inventory"])
        or not isinstance(plan["frozen"], list)
        or any(type(i) is not int or not plan["first"] <= i <= plan["last"] for i in plan["frozen"])
        or len(plan["frozen"]) != len(set(plan["frozen"]))
    ):
        raise ValueError("invalid maker scenario")


def native_sequence(source, *, legacy_close=False):
    """Only Coinbase REST supplies a positive uint64. A stream has no native number."""
    if source is None:
        return None
    if not isinstance(source, str) or not 1 <= len(source) <= 20 or not source.isascii() or not source.isdecimal():
        raise ValueError("invalid book sequence")
    number = int(source)
    if not 0 < number < 2**64:
        if legacy_close:
            # The old book check admitted digit strings outside the native range.
            # They cannot establish order, even on a reduction.
            return None
        raise ValueError("invalid book sequence")
    return number


def _window(home, plan):
    rows = ObservationStore(home, read_only=True).history("spot-" + plan["venue"], plan["pair"], limit=64)
    rows = [r for r in rows if plan["first"] <= r["sequence"] <= plan["last"]]
    if [r["sequence"] for r in rows] != list(range(plan["first"], plan["last"] + 1)):
        raise ValueError("incomplete recording")
    previous_ms = None
    previous_source = 0
    seen = set()
    for row in rows:
        book = recorded_book(row)
        source = native_sequence(book["source_sequence"])
        observed = row["observed_ms"]
        if (
            row["gap"]
            or book["payload_sha256"] in seen
            or (previous_ms is not None and not 0 < observed - previous_ms < 2 * INTERVAL_MS)
            or (source is not None and source <= previous_source)
        ):
            raise ValueError("missing or repeated depth")
        # Validate *every* level on each book, including the initial opening quote.
        walk(book, side="buy", quantity=Decimal(plan["quantity"]), limit=None, fee_bps=0)
        seen.add(book["payload_sha256"])
        previous_ms = observed
        if source is not None:
            previous_source = source
    return rows


def _text(value):
    return format(value, "f")


@dataclass
class Quote:
    number: int
    opened: int
    side: str
    price: Decimal
    left: Decimal

    def crossed(self, book):
        # At equal prices the trader's queue priority is unknown. Only a
        # strictly better opposing level can support a passive fill.
        if self.side == "buy":
            return {**book, "asks": [r for r in book["asks"] if Decimal(r[0]) < self.price]}
        return {**book, "bids": [r for r in book["bids"] if Decimal(r[0]) > self.price]}


def simulate(home, plan):
    with localcontext(Context(prec=80)):
        validate(plan)
        return _execute(plan, _window(home, plan), _fee_bps_for(plan["venue"]))


def _execute(plan, rows, fee_bps, *, continuing=None, gap=False):
    fee_rate = Decimal(fee_bps) / 10000
    cash, inventory = Decimal(plan["cash"]), Decimal(plan["inventory"])
    cap, lot = Decimal(plan["max_inventory"]), Decimal(plan["quantity"])
    next_id = 0
    orders: dict[str, Quote] = {}
    if continuing:
        cash, inventory = Decimal(continuing["cash"]), Decimal(continuing["inventory"])
        next_id = continuing["next_id"]
        for o in continuing["orders"]:
            orders[o["side"]] = Quote(o["number"], o["opened"], o["side"], Decimal(o["price"]), Decimal(o["left"]))
    events, fills, ledger = [], [], []

    def event(order, status, reason):
        events.append(
            {
                "sequence": sequence,
                "order": order.number,
                "side": order.side,
                "price": _text(order.price),
                "remaining": _text(order.left),
                "status": status,
                "reason": reason,
            }
        )

    def cancel(side, reason):
        if side in orders:
            event(orders.pop(side), "cancelled", reason)

    for row in rows:
        sequence = row["sequence"]
        frozen = sequence in plan["frozen"]
        book = row["sample"]
        target = {"buy": Decimal(book["bids"][0][0]), "sell": Decimal(book["asks"][0][0])}
        if gap:
            cancel("buy", "gap")
            cancel("sell", "gap")
        if frozen:
            cancel("buy", "frozen")
        for side, order in list(orders.items()):
            execution = walk(order.crossed(book), side=side, quantity=order.left, limit=order.price, fee_bps=0)
            quantity = Decimal(execution["filled"])
            if quantity:
                # The original maker price is the conservative execution price.
                # M-03 supplies opposing quantity only. Charge the paper fee once.
                notional = quantity * order.price
                fee = notional * fee_rate
                cash += (notional if side == "sell" else -notional) - fee
                inventory += quantity if side == "buy" else -quantity
                order.left -= quantity
                fills.append(
                    {
                        "sequence": sequence,
                        "order": order.number,
                        "side": side,
                        "price": _text(order.price),
                        "quantity": _text(quantity),
                        "fee": _text(fee),
                        "cash": _text(cash),
                    }
                )
                event(order, "partial" if order.left else "filled", "cross")
                if not order.left:
                    del orders[side]
        for side, order in list(orders.items()):
            moved = abs(order.price - target[side])
            if continuing is None and sequence == plan["last"]:
                cancel(side, "end")
            elif sequence - order.opened >= plan["lifetime"]:
                cancel(side, "expired")
            elif moved and moved * 10000 >= order.price * plan["reprice_bps"]:
                cancel(side, "reprice")

        if continuing is not None or sequence < plan["last"]:
            for side, price in target.items():
                if side in orders or (side == "buy" and frozen):
                    continue
                if (
                    side == "buy"
                    and "sell" in orders
                    and price >= orders["sell"].price
                    or side == "sell"
                    and "buy" in orders
                    and price <= orders["buy"].price
                ):
                    continue
                size = min(lot, cap - inventory if side == "buy" else inventory)
                if not size or (side == "buy" and size * price * (1 + fee_rate) > cash):
                    continue
                next_id += 1
                orders[side] = Quote(next_id, sequence, side, price, size)
                event(orders[side], "open", "join")
        bid, ask = orders.get("buy"), orders.get("sell")
        ledger.append(
            {
                "sequence": sequence,
                "observed_ms": row["observed_ms"],
                "frozen": frozen,
                "cash": _text(cash),
                "inventory": _text(inventory),
                "reserved_cash": _text(bid.left * bid.price * (1 + fee_rate) if bid else ZERO),
                "reserved_units": _text(ask.left if ask else ZERO),
                "equity_at_bid": _text(cash + inventory * target["buy"]),
            }
        )
    if continuing is not None:
        return {
            **ledger[-1],
            "events": events,
            "fills": fills,
            "next_id": next_id,
            "orders": [
                {**vars(order), "price": _text(order.price), "left": _text(order.left)} for order in orders.values()
            ],
        }
    receipt = {
        "model": "maker_cross_v1",
        "mode": "paper_replay",
        "queue": "unknown",
        "plan": plan,
        "fill_model": {**declaration("depth_constrained", None), "size": "observed_depth_only"},
        "fee_bps": fee_bps,
        "events": events,
        "fills": fills,
        "ledger": ledger,
        "cash": _text(cash),
        "inventory": _text(inventory),
        "pnl_at_bid": _text(Decimal(ledger[-1]["equity_at_bid"]) - Decimal(ledger[0]["equity_at_bid"])),
        "books_sha256": _digest([r["sample"] for r in rows]),
        "ordered_events_sha256": _digest(events),
        "ordered_fill_sha256": _digest(fills),
        "ledger_sha256": _digest(ledger),
    }
    return {**receipt, "receipt_sha256": _digest(receipt)}
