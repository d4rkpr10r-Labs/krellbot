"""A local buy-and-hold rule for binary contracts, using user-supplied forecasts."""

from __future__ import annotations

from decimal import Decimal, Inexact, localcontext
from fractions import Fraction
from typing import Any

from krellbot.domain.event_prices import BUY_NO, BUY_YES, EventContractBook, exact
from krellbot.pack.event_contract import pack_from_run, run_from_pack


def prepare_arm(body: dict) -> tuple[dict, dict]:
    """Return normalized inputs and the exact pack to persist for this arm."""
    imported = set(body) == {"pack"}
    if imported:
        pack = body["pack"]
        fields = run_from_pack(pack)
    else:
        pack = pack_from_run(body)
        fields = body
    config = {**fields, "source": fields["source"].strip()}
    for key in ("capital", "quantity", "minimum_edge", "probability_yes"):
        text = fields[key]
        config[key] = text.rstrip("0").rstrip(".") if "." in text else text
    # Form inputs have no independent revision. Numerically equivalent
    # inputs retain their existing idempotency; imported JSON stays exact.
    if not imported and config != body:
        pack = pack_from_run(config)
    return config, pack


def require_current_forecast(config: dict, now_ms: int) -> None:
    if not config["as_of_ms"] <= now_ms < config["expires_at_ms"]:
        raise ValueError("Use a current forecast with an expiry within 30 days of its observation.")


def parse_run(body: dict, now_ms: int) -> dict:
    config, _ = prepare_arm(body)
    require_current_forecast(config, now_ms)
    return config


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
