"""A local buy-and-hold rule for binary contracts, using user-supplied forecasts."""

from __future__ import annotations

from decimal import Decimal, Inexact, localcontext
from fractions import Fraction
from typing import Any

from krellbot.domain.event_contract import PRODUCTION, EventContractId, trading_eligibility
from krellbot.domain.event_prices import BUY_NO, BUY_YES, EventContractBook, exact
from krellbot.pack.event_contract import pack_from_run, run_from_pack
from krellbot.predictions.fees import FEE_MODEL_VERSION, FeeSchedule
from krellbot.predictions.polymarket_fees import PaperFeeRate

MAX_AGE_MS = 60_000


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
def decide(pack, market, book, fees, now_ms: int, *, book_observed_ms: int, available: Decimal) -> dict[str, Any]:
    """Choose the strongest qualifying after-fee edge at executable size.

    Use a single observed price level per intent. The next book may fill less
    at that limit. Limit size to both observed depth and available cash.
    """
    from krellbot.execution.event_contracts import OutcomeBooks, estimate_buy_cost, estimate_buy_reserve

    try:
        config = run_from_pack(pack)
    except ValueError:
        return {"status": "refused", "reason": "invalid_prediction_pack"}
    if market.id != EventContractId(config["provider"], PRODUCTION, config["market_id"]):
        return {"status": "refused", "reason": "market_identity_mismatch"}
    if not 0 <= now_ms - market.observed_at_ms <= MAX_AGE_MS:
        return {"status": "refused", "reason": "stale_market"}
    if not 0 <= now_ms - book_observed_ms <= MAX_AGE_MS:
        return {"status": "refused", "reason": "stale_book"}
    eligible = trading_eligibility(market, now_ms=now_ms)
    if not eligible.eligible:
        return {"status": "refused", "reason": eligible.reasons[0]}
    is_kalshi = config["provider"] == "kalshi"
    if not isinstance(fees, FeeSchedule if is_kalshi else PaperFeeRate):
        return {"status": "refused", "reason": "fee_schedule_unavailable"}
    if isinstance(fees, FeeSchedule) and not fees.current(now_ms):
        return {"status": "refused", "reason": "fee_schedule_expired"}
    if not isinstance(book, EventContractBook if is_kalshi else OutcomeBooks):
        return {"status": "refused", "reason": "native_book_required"}
    model_version = FEE_MODEL_VERSION if is_kalshi else "polymarket-usdc-taker-v1"
    available = min(available, Decimal(config["capital"]))

    if not config["as_of_ms"] <= now_ms < config["expires_at_ms"]:
        return {"status": "refused", "reason": "forecast_expired"}
    q = Decimal(config["probability_yes"])
    options = []
    has_depth = False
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
        has_depth = True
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
    if not has_depth:
        return {"status": "refused", "reason": "empty_book"}
    if not options:
        return {"status": "no_trade", "reason": "no_affordable_positive_edge", "fee_model": model_version}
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
        "fee_model": model_version,
        "edge_per_contract": format(shown_edge, ".8f"),
        "probability_yes": config["probability_yes"],
        "source": config["source"],
        "as_of_ms": config["as_of_ms"],
        "expires_at_ms": config["expires_at_ms"],
    }
