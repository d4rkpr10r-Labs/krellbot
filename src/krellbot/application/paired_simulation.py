"""A paired, immediate research sweep at two independently recorded books. No orders or ledger writes."""

from __future__ import annotations

from decimal import Context, Decimal, localcontext

from krellbot.application.rule_mapping import NATIVE, VENUES, RuleReview, native_legs
from krellbot.domain.event_contract import PRODUCTION, EventContractId, trading_eligibility
from krellbot.execution.event_contracts import estimate_buy_cost
from krellbot.predictions.edge import MAX_AGE_MS
from krellbot.predictions.fees import FeeSchedule
from krellbot.predictions.replay import _check_tokens, _digest, _frame, _number

CURRENCIES = {"kalshi": "USD", "polymarket": "pUSD"}


def _text(value):
    return format(value.normalize(), "f")


def _current_fees(frame, at):
    # A fresh book can outlive the observed waiver or next scheduled change.
    fees = frame.fees
    return None if isinstance(fees, FeeSchedule) and not fees.current(at) else fees


def _observation_issue(frame, at):
    """Use the same trading window for candidate quotes, native review and paired fills."""
    market = frame.market
    if frame.at_ms > at or not trading_eligibility(market, now_ms=at).eligible or market.payoff.notional != 1:
        return "ineligible"
    if market.result or market.settled_ts_ms is not None or market.settlement_value is not None:
        return "settlement"
    if not frame.book:
        return "no_depth"
    # The parser requires both source times <= capture. Capture <= at < close above.
    oldest = min(frame.book["observed_at_ms"], market.observed_at_ms)
    if at - oldest > MAX_AGE_MS:
        return "stale"
    if oldest < market.open_ts_ms:
        return "ineligible"
    return None


def _leg(provider, terms, raw, side, at, quantity):
    def unfilled(reason, **extra):
        return {"side": side, "filled": "0", "status": reason, "debit": None, "fee": None, **extra}

    if raw is None:
        return unfilled("missing")
    if not isinstance(raw, dict):
        return unfilled("invalid")
    if set(raw) == {"quote", "observed_ms"}:
        quote = _number("quote", raw["quote"])
        stamp = raw["observed_ms"]
        if type(stamp) is not int or stamp < 0 or not 0 <= at - stamp <= MAX_AGE_MS or not 0 < quote < 1:
            return unfilled("invalid_quote")
        return unfilled("quote_only", quoted_price=_text(quote))
    key = terms["market_id"]
    if provider == "polymarket":
        _check_tokens([raw], key)
    frame = _frame(raw, EventContractId(provider, PRODUCTION, key))
    market = frame.market
    if market.payoff.currency != CURRENCIES[provider]:
        return unfilled("unsupported_currency")
    rules = market.rules_primary
    if provider == "kalshi":
        rules = "\n\n".join(filter(None, (rules, market.rules_secondary)))
    elif market.rules_secondary != terms["source"]:
        return unfilled("source_change")
    if rules != terms["rules"] or market.close_ts_ms != terms["cutoff_ms"]:
        return unfilled("terms_change")
    issue = _observation_issue(frame, at)
    if issue is not None:
        return unfilled(issue)
    fees = _current_fees(frame, at)
    if fees is None:
        return unfilled("fees_unknown")
    rule = market.quantity_rule
    if rule.check(quantity) is not None:
        return unfilled("quantity_rule")
    asks = frame.book[side + "_asks"]
    bids = frame.book[side + "_bids"]
    if not asks:
        return unfilled("no_depth")
    for rows, descending in ((asks, False), (bids, True)):
        prices = [Decimal(row["price"]) for row in rows]
        if prices != sorted(set(prices), reverse=descending) or any(
            not market.price_grid.check(1 - price if provider == "kalshi" and side == "no" else price).ok
            or not 0 < price < 1
            for price in prices
        ):
            return unfilled("invalid_depth")
    if bids and Decimal(bids[0]["price"]) >= Decimal(asks[0]["price"]):
        return unfilled("crossed")
    filled = debit = notional = Decimal(0)
    levels = []
    stopped = {}
    for row in asks:
        price, size = Decimal(row["price"]), Decimal(row["quantity"])
        if size <= 0:
            return unfilled("invalid_depth")
        # Each level starts a new buy. Its request must meet the minimum,
        # even though the available depth can give that buy a smaller fill.
        remaining = quantity - filled
        if remaining < rule.minimum:
            stopped = {"next_order_minimum": _text(rule.minimum)}
            break
        count = rule.floor(min(remaining, size))
        if count <= 0:
            continue
        cost = estimate_buy_cost(fees, price, count)
        levels.append({"price": _text(price), "quantity": _text(count), "debit": _text(cost)})
        filled += count
        debit += cost
        notional += count * price
        if filled == quantity:
            break
    if not filled:
        return unfilled("no_depth")
    return {
        "side": side,
        "status": "filled" if filled == quantity else "partial",
        "filled": _text(filled),
        "notional": _text(notional),
        "fee": _text(debit - notional),
        "debit": _text(debit),
        "levels": levels,
        "currency": market.payoff.currency,
        "depth_ms": frame.book["observed_at_ms"],
        **stopped,
    }


def simulate(home, *, contracts, observations, at_ms, quantity, kalshi_side, sha256=None):
    native = None if sha256 is None else native_legs(contracts, observations)
    review = RuleReview(home, native=native).inspect(contracts)
    if not review["equivalent"] or (native is not None and review["sha256"] != sha256):
        raise ValueError("Review these exact contracts first.")
    if not isinstance(observations, dict) or set(observations) != set(VENUES) or kalshi_side not in ("yes", "no"):
        raise ValueError("Two named legs and one direction are required.")
    with localcontext(Context(prec=48)):
        requested = _number("quantity", quantity)
        if not 0 < requested <= 1_000_000 or type(at_ms) is not int or at_ms < 0:
            raise ValueError("Invalid paired study.")
        legs = {}
        for provider in VENUES:
            side = kalshi_side if provider == "kalshi" else ("no" if kalshi_side == "yes" else "yes")
            try:
                result = _leg(provider, contracts[provider], observations[provider], side, at_ms, requested)
            except (ValueError, TypeError, KeyError, ArithmeticError, AttributeError, RecursionError):
                result = {"status": "invalid", "side": side, "filled": "0", "debit": None, "fee": None}
            legs[provider] = result
        matched = min(Decimal(row["filled"]) for row in legs.values())
        residual = {p: _text(Decimal(leg["filled"]) - matched) for p, leg in legs.items()}
        statuses = {leg["status"] for leg in legs.values()}
        basis = "quote_only" if "quote_only" in statuses else ("recorded_depth" if matched else "unmatched")
        data = {
            "format": "paired-research/v1",
            "basis": basis,
            "at_ms": at_ms,
            "requested": _text(requested),
            "review_sha256": review["sha256"],
            "input_sha256": _digest(observations),
            "legs": legs,
            "matched": _text(matched),
            "unmatched": residual,
        }
        # Keep v1 result digests reproducible. The versioned native result binds the scope itself.
        if native is not None:
            data.update(format="paired-research/v2", review_scope=NATIVE)
        return {**data, "review_scope": review["review_scope"], "result_sha256": _digest(data)}
