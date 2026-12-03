"""A local buy-and-hold rule for binary contracts, using user-supplied forecasts."""

from __future__ import annotations

import re
from decimal import Decimal, Inexact, localcontext
from fractions import Fraction
from typing import Any

from krellbot.domain.event_contract import PRODUCTION, EventContractId, strategy_owner
from krellbot.domain.event_prices import BUY_NO, BUY_YES, EventContractBook, exact

MAX_FORECAST_MS = 30 * 86400 * 1000
_FIXED = re.compile(r"(?:0|[1-9][0-9]{0,6})(?:\.[0-9]{1,6})?")


def parse_run(body: dict, now_ms: int) -> dict:
    """Accept bounded fixed-point strings. Never parse user data as binary floats."""
    fields = {
        "run_id",
        "provider",
        "market_id",
        "capital",
        "quantity",
        "minimum_edge",
        "probability_yes",
        "source",
        "as_of_ms",
        "expires_at_ms",
    }
    if set(body) != fields:
        raise ValueError("Supply exactly the required prediction run fields.")
    if body["provider"] not in ("kalshi", "polymarket"):
        raise ValueError("Choose Kalshi or Polymarket.")
    if body["provider"] == "polymarket" and (
        not isinstance(body["market_id"], str) or not re.fullmatch(r"[1-9][0-9]{0,19}", body["market_id"])
    ):
        raise ValueError("Use the numeric Polymarket market ID.")
    EventContractId(body["provider"], PRODUCTION, body["market_id"])
    strategy_owner(body["run_id"])
    source = body["source"]
    if not isinstance(source, str) or not source.strip() or len(source) > 200 or not source.isprintable():
        raise ValueError("Supply a short, printable forecast source.")
    start, end = body["as_of_ms"], body["expires_at_ms"]
    if (
        type(start) is not int
        or type(end) is not int
        or not 0 <= start <= now_ms < end
        or end - start > MAX_FORECAST_MS
    ):
        raise ValueError("Use a current forecast with an expiry within 30 days of its observation.")
    values = {}
    for key in ("capital", "quantity", "minimum_edge", "probability_yes"):
        value = body[key]
        if not isinstance(value, str) or not _FIXED.fullmatch(value):
            raise ValueError(f"{key} must be an unsigned decimal string with at most six decimal places.")
        values[key] = Decimal(value)
    if not (0 < values["capital"] <= 1_000_000 and 0 < values["quantity"] <= 1_000_000):
        raise ValueError("Capital and order quantity must be positive and at most 1,000,000.")
    if values["quantity"] % Decimal("0.01"):
        raise ValueError("Use at most two decimal places for the order quantity.")
    if not (values["minimum_edge"] < 1 and values["probability_yes"] <= 1):
        raise ValueError("The forecast and minimum edge must be probabilities; the minimum edge must be below one.")
    return {**body, "source": source.strip(), **{k: format(v.normalize(), "f") for k, v in values.items()}}


@exact
def choose_entry(config, market, book, fees, available: Decimal, now_ms: int) -> dict[str, Any]:
    """Choose the strongest qualifying after-fee edge at executable size.

    Use a single observed price level per intent. The next book may fill less
    at that limit. Limit size to both observed depth and available cash.
    """
    from krellbot.execution.event_contracts import estimate_buy_cost, estimate_buy_reserve

    if not config["as_of_ms"] <= now_ms < config["expires_at_ms"]:
        return {"status": "refused", "reason": "forecast_expired"}
    q = Decimal(config["probability_yes"])
    options = []
    for intent, probability in ((BUY_YES, q), (BUY_NO, 1 - q)):
        if isinstance(book, EventContractBook):
            if book.crossed:
                return {"status": "refused", "reason": "crossed_book"}
            levels = book.executable(intent)
        else:
            leg = book.yes if intent == BUY_YES else book.no
            if leg.crossed:
                return {"status": "refused", "reason": "crossed_book"}
            levels = leg.asks
        if not levels:
            continue
        top = levels[0]
        rule = market.quantity_rule
        upper = min(top.qty, Decimal(config["quantity"]))
        lo, hi = 0, max(0, int(upper // rule.step))
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if estimate_buy_reserve(fees, top.price, mid * rule.step, 1) <= available:
                lo = mid
            else:
                hi = mid - 1
        size = lo * rule.step
        if size < rule.minimum:
            continue
        cost = estimate_buy_cost(fees, top.price, size)
        gain = probability * size - cost
        if gain > 0 and gain >= Decimal(config["minimum_edge"]) * size:
            edge = Fraction(gain) / Fraction(size)
            options.append((edge, intent, size, top.price, cost))
    if not options:
        return {"status": "no_trade", "reason": "no_affordable_positive_edge"}
    edge, intent, size, price, cost = max(options, key=lambda item: item[0])
    with localcontext() as display_context:
        display_context.traps[Inexact] = False
        shown_edge = Decimal(edge.numerator) / Decimal(edge.denominator)
    return {
        "status": "trade",
        "reason": "forecast_exceeds_estimated_cost",
        "intent": intent,
        "quantity": format(size, "f"),
        "limit_price": format(price, "f"),
        "estimated_cost": format(cost, "f"),
        "edge_per_contract": format(shown_edge, ".8f"),
        "probability_yes": config["probability_yes"],
        "source": config["source"],
        "as_of_ms": config["as_of_ms"],
        "expires_at_ms": config["expires_at_ms"],
    }
