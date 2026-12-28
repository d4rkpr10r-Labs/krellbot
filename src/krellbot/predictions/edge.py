"""Deterministic binary paper entries, sizing and optional bid-triggered exits."""

from __future__ import annotations

from decimal import ROUND_DOWN, Decimal, Inexact, localcontext
from fractions import Fraction
from typing import Any

from krellbot.domain.event_contract import PRODUCTION, EventContractId, trading_eligibility
from krellbot.domain.event_prices import BUY_NO, BUY_YES, SELL_NO, SELL_YES, EventContractBook, exact, intent_outcome
from krellbot.pack.event_contract import pack_from_run, run_from_pack
from krellbot.predictions.fees import FeeSchedule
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


def _budget(sizing, available, probability, fees, price):
    """Kelly stake for a binary payout, using estimated all-in cost per contract."""
    from krellbot.execution.event_contracts import estimate_buy_cost

    if not sizing:
        return available
    if sizing["kind"] == "percent":
        return available * Decimal(sizing["percent"]) / 100
    cost = estimate_buy_cost(fees, price, Decimal(1))
    if cost >= probability:
        return Decimal(0)
    with localcontext() as ctx:
        ctx.traps[Inexact] = False
        ctx.rounding = ROUND_DOWN
        return (available * Decimal(sizing["fraction"]) * (probability - cost) / (1 - cost)).quantize(Decimal("1e-12"))


def _entry_check(entry, price, history, stamp):
    if entry["kind"] == "threshold" and price > Decimal(entry["max_price"]):
        return "ask_above_threshold"
    if entry["kind"] == "mean_reversion":
        if history and stamp <= history[-1]["at_ms"]:
            return "awaiting_newer_ask"
        count = entry["lookback"]
        if len(history) < count:
            return "collecting_prior_asks"
        # Exclude the current observation. Compare sums to avoid rounding the mean.
        total = sum(Decimal(h["ask"]) for h in history[-count:])
        if (price + Decimal(entry["drop"])) * count > total:
            return "ask_drop_too_small"
    return None


@exact
def decide(
    pack,
    market,
    book,
    fees,
    now_ms: int,
    *,
    book_observed_ms: int,
    available: Decimal,
    history=(),
    shared_budget: Decimal | None = None,
) -> dict[str, Any]:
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
    model_version = fees.model_version if is_kalshi else "polymarket-usdc-taker-v1"
    available = min(available, Decimal(config["capital"]))

    if not config["as_of_ms"] <= now_ms < config["expires_at_ms"]:
        return {"status": "refused", "reason": "forecast_expired"}
    if book.crossed:
        return {"status": "refused", "reason": "crossed_book"}
    entry = pack.get("entry", {"kind": "best_edge"})
    if entry["kind"] == "closing_window" and market.close_ts_ms - now_ms > entry["minutes"] * 60_000:
        return {"status": "no_trade", "reason": "outside_closing_window"}
    sizing = pack["risk"].get("sizing")
    q = Decimal(config["probability_yes"])
    options = []
    has_depth = False
    for intent, probability in ((BUY_YES, q), (BUY_NO, 1 - q)):
        if "leg" in entry and entry["leg"] != intent_outcome(intent):
            continue
        levels = book.executable(intent)
        if not levels:
            continue
        has_depth = True
        top = levels[0]
        reason = _entry_check(entry, top.price, history, book_observed_ms)
        if reason:
            return {"status": "no_trade", "reason": reason, "ask": format(top.price, "f")}
        budget = _budget(sizing, available, probability, fees, top.price)
        if shared_budget is not None:
            budget = min(shared_budget, budget)
        rule = market.quantity_rule
        upper = min(top.qty, Decimal(config["quantity"]))
        lo, hi = 0, max(0, int(upper // rule.step))
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if estimate_buy_reserve(fees, top.price, mid * rule.step, 1) <= budget:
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
            options.append((edge, intent, size, top.price, cost, budget))
    if not has_depth:
        return {"status": "refused", "reason": "empty_book"}
    if not options:
        return {"status": "no_trade", "reason": "no_affordable_positive_edge", "fee_model": model_version}
    edge, intent, size, price, cost, budget = max(options, key=lambda item: item[0])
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
        "spend_limit": format(budget, "f"),
        "sizing": sizing["kind"] if sizing else "fixed",
        "entry": entry["kind"],
        "fee_model": model_version,
        "edge_per_contract": format(shown_edge, ".8f"),
        "probability_yes": config["probability_yes"],
        "source": config["source"],
        "as_of_ms": config["as_of_ms"],
        "expires_at_ms": config["expires_at_ms"],
    }


@exact
def decide_exit(risk, position, book, quantity_rule):
    """Reduce only owned inventory. A trigger creates a sell limit, never a guaranteed stop."""
    if book.crossed:
        return {"status": "refused", "reason": "crossed_book"}
    intent = SELL_YES if position["leg"] == "yes" else SELL_NO
    bids = book.executable(intent)
    if not bids:
        return {"status": "holding", "reason": "no_exit_bid"}
    top = bids[0]
    if "take_profit" in risk and top.price >= Decimal(risk["take_profit"]):
        reason = "take_profit"
    elif "stop_loss" in risk and top.price <= Decimal(risk["stop_loss"]):
        reason = "stop_loss"
    else:
        return {"status": "holding", "reason": "exit_not_triggered", "bid": format(top.price, "f")}
    size = quantity_rule.floor(min(top.qty, Decimal(position["quantity"]), Decimal(risk["per_order_contracts"])))
    if size < quantity_rule.minimum:
        return {"status": "holding", "reason": "insufficient_exit_depth"}
    return {
        "status": "trade",
        "reason": reason,
        "intent": intent,
        "quantity": format(size, "f"),
        "limit_price": format(top.price, "f"),
    }
