"""Depth-constrained spot orders against one supplied snapshot, without any wallet access."""

from decimal import (
    ROUND_HALF_EVEN,
    Context,
    Decimal,
    DivisionByZero,
    Inexact,
    InvalidOperation,
    Overflow,
    localcontext,
)

from krellbot.data.spot_books import _AMOUNT, DEPTH

# Never the caller's context, so its rounding cannot turn 2 - 2 into -0 or shorten a product.
# Amounts have at most 30 digits and fees at most 5, so 72 digits hold every result exactly.
# Inexact is trapped: a result that would need rounding raises instead.
_DEPTH_CONTEXT = Context(
    prec=72,
    rounding=ROUND_HALF_EVEN,
    Emin=-999999,
    Emax=999999,
    capitals=1,
    clamp=0,
    flags=[],
    traps=[InvalidOperation, DivisionByZero, Overflow, Inexact],
)


def _positive(number: Decimal) -> bool:
    return (
        isinstance(number, Decimal)
        and number.is_finite()
        and number > 0
        and number.adjusted() < 12
        and number.as_tuple().exponent >= -18
    )


def _side(rows, ascending):
    if not isinstance(rows, list) or len(rows) > DEPTH:
        raise ValueError
    previous = None
    for pair in rows:
        if (
            not isinstance(pair, list)
            or len(pair) != 2
            or not all(isinstance(v, str) and _AMOUNT.fullmatch(v) and Decimal(v) > 0 for v in pair)
        ):
            raise ValueError
        price = Decimal(pair[0])
        if previous is not None and (previous >= price if ascending else previous <= price):
            raise ValueError
        previous = price


def walk(book: dict, *, side: str, quantity: Decimal, limit: Decimal | None, fee_bps: int) -> dict:
    """Cross best-first until size or limit. The residual can feed another order on this same book."""
    if (
        side not in ("buy", "sell")
        or not _positive(quantity)
        or (limit is not None and not _positive(limit))
        or type(fee_bps) is not int
        or not 0 <= fee_bps <= 10_000
    ):
        raise ValueError
    _side(book.get("asks"), True)
    _side(book.get("bids"), False)
    if book["asks"] and book["bids"] and Decimal(book["bids"][0][0]) >= Decimal(book["asks"][0][0]):
        raise ValueError
    buy = side == "buy"
    take = "asks" if buy else "bids"
    residual = {s: [list(level) for level in book[s]] for s in ("asks", "bids")}
    legs = []
    left = quantity
    fee = total = Decimal(0)
    with localcontext(_DEPTH_CONTEXT):
        residual[take] = []
        for p, q in book[take]:
            price, size = Decimal(p), Decimal(q)
            if left and (limit is None or (price <= limit if buy else price >= limit)):
                fill = min(left, size)
                notional = price * fill
                cost = notional * fee_bps / 10000
                legs.append({"price": p, "quantity": format(fill, "f"), "fee": format(cost, "f")})
                total += notional
                fee += cost
                left -= fill
                size -= fill
            if size:
                residual[take].append([p, format(size, "f")])
        filled = quantity - left
        # Size left over stopped at the limit when the last recorded level is at or beyond the limit, since
        # any deeper level is beyond it too. Otherwise the recorded levels ran out first, and liquidity past
        # them is unknown. Neither is filled.
        last = Decimal(book[take][-1][0]) if book[take] else None
        limited = limit is not None and last is not None and (last >= limit if buy else last <= limit)
        because = None if not left else "limit_price" if limited else "end_of_recorded_depth"
        return {
            "side": side,
            "status": "unfilled" if not legs else "partial" if left else "filled",
            "requested": format(quantity, "f"),
            "filled": format(filled, "f"),
            "remaining": format(left, "f"),
            "unfilled_because": because,
            "limit": format(limit, "f") if limit is not None else None,
            "fee_bps": fee_bps,
            "fee": format(fee, "f"),
            "notional": format(total, "f"),
            "cash_delta": format((-total if buy else total) - fee, "f"),
            "quantity_delta": format(filled if buy else -filled, "f"),
            "legs": legs,
            "remaining_depth": residual,
        }


def walk_queue(
    book: dict, *, side: str, quantity: Decimal, limit: Decimal | None, fee_bps: int, ahead: Decimal, repeats: int
) -> dict:
    """FIFO takers on a shared snapshot. The preceding order belongs to another trader."""
    if (
        type(repeats) is not int
        or not 1 <= repeats <= 16
        or not isinstance(ahead, Decimal)
        or not ahead.is_finite()
        or not (ahead.is_zero() or _positive(ahead))
    ):
        raise ValueError
    residual = book
    preceding = []
    ahead_filled = "0"
    if ahead:
        prior = walk(book, side=side, quantity=ahead, limit=None, fee_bps=0)
        preceding = prior["legs"]
        ahead_filled = prior["filled"]
        residual = prior["remaining_depth"]
    orders = []
    legs = []
    for position in range(1, repeats + 1):
        order = walk(residual, side=side, quantity=quantity, limit=limit, fee_bps=fee_bps)
        residual = order.pop("remaining_depth")
        legs.extend({**leg, "order": position} for leg in order["legs"])
        orders.append(order)
    # Earlier orders can take every recorded level, so the residual no longer shows where the recorded
    # levels ended. Size left over is judged against the snapshot's own last level, as one order would be.
    shown = book["asks" if side == "buy" else "bids"]
    last = Decimal(shown[-1][0]) if shown else None
    limited = limit is not None and last is not None and (last >= limit if side == "buy" else last <= limit)
    because = "limit_price" if limited else "end_of_recorded_depth"
    for order in orders:
        if order["unfilled_because"] is not None:
            order["unfilled_because"] = because
    # The same fixed context as each walk, never the caller's. The orders share one book, so the sums stay
    # within what a single walk of the whole book could reach, and stay exact.
    with localcontext(_DEPTH_CONTEXT):
        totals = {
            key: format(sum(Decimal(o[key]) for o in orders), "f")
            for key in ("requested", "filled", "remaining", "notional", "fee", "quantity_delta", "cash_delta")
        }
    left = Decimal(totals["remaining"])
    return {
        **totals,
        "status": "unfilled" if not legs else "partial" if left else "filled",
        "unfilled_because": because if left else None,
        "side": side,
        "limit": orders[0]["limit"],
        "fee_bps": fee_bps,
        "queue": {
            "model": "fifo_takers_v1",
            "ahead": format(ahead, "f"),
            "ahead_filled": ahead_filled,
            "ahead_legs": preceding,
            "order_quantity": format(quantity, "f"),
            "repeats": repeats,
            "orders": orders,
        },
        "legs": legs,
        "remaining_depth": residual,
    }
