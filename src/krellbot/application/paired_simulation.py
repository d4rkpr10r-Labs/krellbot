"""A paired, immediate research sweep at two independently recorded books. No orders or ledger writes."""

from __future__ import annotations

from dataclasses import asdict
from decimal import Context, Decimal, localcontext

from krellbot.application.rule_mapping import VENUES, RuleReview, comparison, native_identity
from krellbot.domain.event_contract import PRODUCTION, EventContractId, trading_eligibility
from krellbot.execution.event_contracts import PRECISION
from krellbot.predictions.edge import MAX_AGE_MS
from krellbot.predictions.fees import NO_WAIVER_MODEL, TAKER, FeeSchedule, OrderFeeState, estimate_fill
from krellbot.predictions.replay import _check_tokens, _digest, _frame, _number

# Each venue settles in its own cash. The study never adds the two together.
CURRENCY = {"kalshi": "USD", "polymarket": "pUSD"}


def _text(value):
    return format(value.normalize(), "f")


def _fee_terms(fees):
    # The record a paper order keeps, so a zero fee shows the waiver behind it.
    return {k: str(v) for k, v in (fees.terms() if isinstance(fees, FeeSchedule) else asdict(fees)).items()}


def recorded_leg(provider, terms, raw, at):
    """Check one captured frame against the reviewed terms at the study time.

    Returns the first refusal, or None, with the parsed frame. A malformed frame raises.
    """
    key = terms["market_id"]
    if provider == "polymarket":
        _check_tokens([raw], key)
    frame = _frame(raw, EventContractId(provider, PRODUCTION, key))
    market = frame.market
    rules = market.rules_primary
    if provider == "kalshi":
        rules = "\n\n".join(filter(None, (rules, market.rules_secondary)))
    elif market.rules_secondary != terms["source"]:
        return "source_change", frame
    if rules != terms["rules"] or market.close_ts_ms != terms["cutoff_ms"]:
        return "terms_change", frame
    if frame.at_ms > at or not trading_eligibility(market, now_ms=at).eligible or market.payoff.notional != 1:
        return "ineligible", frame
    if market.payoff.currency != CURRENCY[provider]:
        return "currency_mismatch", frame
    if market.result or market.settled_ts_ms is not None or market.settlement_value is not None:
        return "settlement", frame
    if not frame.book:
        return "no_depth", frame
    oldest = min(frame.book["observed_at_ms"], market.observed_at_ms)
    if at - oldest > MAX_AGE_MS:
        return "stale", frame
    # A recent read from before opening is not current evidence (ADR 1164). Each venue's reads face its own opening.
    # The capture and `at` are no earlier than these reads, so they are at or after opening too.
    if oldest < market.open_ts_ms:
        return "ineligible", frame
    return None, frame


def _identity(provider, terms, raw, at):
    """What one capture is (`native_identity`), or None when it cannot be read. A failed check does not hide it."""
    try:
        return native_identity(recorded_leg(provider, terms, raw, at)[1])
    except (TypeError, ValueError, KeyError, ArithmeticError, AttributeError, RecursionError):
        return None


def fee_status(fees, at):
    """Why recorded fee terms cannot price a buy at the study time, or None."""
    if fees is None:
        return "fees_unknown"
    if isinstance(fees, FeeSchedule):
        # Unversioned Kalshi terms cannot show whether a waiver applied.
        if fees.model_version == NO_WAIVER_MODEL:
            return "fees_unverified"
        # A waiver end or known fee change before the study time voids the recorded terms.
        if not fees.current(at):
            return "fees_expired"
    return None


def depth_status(provider, market, book, side):
    """Why one side of a recorded book cannot be bought, or None. One bad level refuses the side."""
    asks = book[side + "_asks"]
    bids = book[side + "_bids"]
    if not asks:
        return "no_depth"
    for rows, descending in ((asks, False), (bids, True)):
        prices = [Decimal(row["price"]) for row in rows]
        if prices != sorted(set(prices), reverse=descending) or any(
            not market.price_grid.check(1 - price if provider == "kalshi" and side == "no" else price).ok
            or not 0 < price < 1
            for price in prices
        ):
            return "invalid_depth"
    if bids and Decimal(bids[0]["price"]) >= Decimal(asks[0]["price"]):
        return "crossed"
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
    reason, frame = recorded_leg(provider, terms, raw, at)
    reason = reason or fee_status(frame.fees, at)
    if reason:
        return unfilled(reason)
    market = frame.market
    rule = market.quantity_rule
    if rule.check(quantity) is not None:
        return unfilled("quantity_rule")
    reason = depth_status(provider, market, frame.book, side)
    if reason:
        return unfilled(reason)
    asks = frame.book[side + "_asks"]
    # One immediate buy sweeps the recorded asks. Fees round per fill as one paper order does.
    state = OrderFeeState(precision=PRECISION)
    filled = fee = notional = Decimal(0)
    levels = []
    for row in asks:
        price, size = Decimal(row["price"]), Decimal(row["quantity"])
        if size <= 0:
            return unfilled("invalid_depth")
        count = rule.floor(min(quantity - filled, size))
        if count <= 0:
            continue
        if isinstance(frame.fees, FeeSchedule):
            charge = estimate_fill(
                frame.fees,
                state,
                price=Decimal(_text(price)),
                count=Decimal(_text(count)),
                liquidity=TAKER,
                buy=True,
            ).charge
            charged, state = charge.net_fee, charge.state_after
        else:
            charged = frame.fees.charge(price, count)
        levels.append(
            {
                "price": _text(price),
                "quantity": _text(count),
                "fee": _text(charged),
                "debit": _text(count * price + charged),
            }
        )
        filled += count
        fee += charged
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
        "fee": _text(fee),
        "debit": _text(notional + fee),
        "levels": levels,
        "currency": market.payoff.currency,
        "fee_model": frame.fees.model_version if isinstance(frame.fees, FeeSchedule) else "polymarket-usdc-taker-v1",
        "fee_schedule": _fee_terms(frame.fees),
        "depth_ms": frame.book["observed_at_ms"],
    }


def simulate(home, *, contracts, observations, at_ms, quantity, kalshi_side, native=False, sha256=None):
    """Both legs as one immediate buy each, at their recorded books.

    `native` needs the version 2 approval named by `sha256`, which the study reproduces from what both captures are.
    Version 1 needs the approval of the declarations alone. Prices, sizes and fees are checked here either way.
    """
    if native:
        if not isinstance(observations, dict) or set(observations) != set(VENUES):
            raise ValueError("Two named legs and one direction are required.")
        comparison(contracts)
        with localcontext(Context(prec=48)):
            identities = {p: _identity(p, contracts[p], observations[p], at_ms) for p in VENUES}
        # Each leg is checked again below, at use, and shows its own refusal, so the review does not block on it.
        reviewer = RuleReview(home, native=identities, current=True)
    elif sha256 is not None:
        raise ValueError("Review these exact contracts first.")
    else:
        reviewer = RuleReview(home)
    review = reviewer.inspect(contracts)
    if not review["equivalent"] or (native and review["sha256"] != sha256):
        raise ValueError("Review these exact contracts first.")
    if not isinstance(observations, dict) or set(observations) != set(VENUES) or kalshi_side not in ("yes", "no"):
        raise ValueError("Two named legs and one direction are required.")
    with localcontext(Context(prec=48)):
        requested = _number("quantity", quantity)
        if not 0 < requested <= 1_000_000 or type(at_ms) is not int or not 0 <= at_ms <= 253402300799999:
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
        if native:
            # Inside the hashed data, so a version 2 result never reads as version 1. Version 1 keeps its bytes.
            data.update(format="paired-research/v2", review_scope=review["format"])
        return {**data, "result_sha256": _digest(data)}
