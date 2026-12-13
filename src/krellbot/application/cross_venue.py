"""Conservative, bounded cross-venue discovery. Titles can nominate, never approve."""

from __future__ import annotations

import re
from decimal import Context, Decimal, localcontext

from krellbot.application.markets import _MARKET_IDS
from krellbot.application.paired_simulation import CURRENCIES, _current_fees, _text
from krellbot.application.rule_mapping import FIELDS, VENUES, RuleReview, _known, native_leg, native_legs
from krellbot.domain.event_contract import PRODUCTION, EventContractId, trading_eligibility
from krellbot.execution.event_contracts import estimate_buy_cost
from krellbot.predictions.edge import MAX_AGE_MS
from krellbot.predictions.replay import _check_tokens, _frame

_IGNORE = frozenset(
    [
        "will",
        "is",
        "be",
        "at",
        "on",
        "the",
        "and",
        "to",
        "in",
        "of",
        "by",
        "over",
        "under",
        "stay",
        "above",
        "below",
        "exceed",
        "reach",
        "than",
        "more",
        "less",
        "not",
    ]
)


def _tokens(title):
    cleaned = re.sub(r"(?<=\d),(?=\d{3}\b)", "", title.casefold())
    words = set(re.findall(r"[^\W\d_]+", cleaned)) - _IGNORE
    numbers = tuple(re.findall(r"\d+(?:\.\d+)?", cleaned))
    return words, numbers


def _quote(frame, provider, side, at):
    book = frame.book
    asks, bids = book[side + "_asks"], book[side + "_bids"]
    if not asks:
        return None
    prices = [Decimal(v["price"]) for v in asks]
    if prices != sorted(set(prices)):
        return None
    ask = prices[0]
    if bids and max(Decimal(b["price"]) for b in bids) >= ask:
        return None
    native = 1 - ask if provider == "kalshi" and side == "no" else ask
    if not 0 < ask < 1 or not frame.market.price_grid.check(native).ok:
        return None
    size = frame.market.quantity_rule.minimum
    if frame.market.quantity_rule.check(size) is not None:
        return None
    fees = _current_fees(frame, at)
    cost = estimate_buy_cost(fees, ask, size) if fees is not None else None
    return {
        "ask": _text(ask),
        "size": _text(size),
        "fee": None if cost is None else _text(cost - size * ask),
        "cost": None if cost is None else _text(cost),
        "currency": frame.market.payoff.currency,
    }


def _quotes(provider, terms, raw, at):
    key = terms["market_id"]
    if provider == "polymarket":
        _check_tokens([raw], key)
    frame = _frame(raw, EventContractId(provider, PRODUCTION, key))
    market = frame.market
    rules = market.rules_primary
    if provider == "kalshi":
        rules = "\n\n".join(filter(None, (rules, market.rules_secondary)))
    elif market.rules_secondary != terms["source"]:
        return None
    if (
        not frame.book
        or rules != terms["rules"]
        or market.close_ts_ms != terms["cutoff_ms"]
        or frame.at_ms > at
        or market.result
        or market.settlement_value is not None
        or market.settled_ts_ms is not None
        or not trading_eligibility(market, now_ms=at).eligible
        or market.payoff.notional != 1
        or market.payoff.currency != CURRENCIES[provider]
        or at - min(market.observed_at_ms, frame.book["observed_at_ms"]) > MAX_AGE_MS
    ):
        return None
    return {side: _quote(frame, provider, side, at) for side in ("yes", "no")}


def reviewed_frames(home, contracts, observations, at_ms):
    """A new native decision needs current, independently validated snapshots."""
    if type(at_ms) is not int or at_ms < 0:
        raise ValueError("Invalid comparison time.")
    native = native_legs(contracts, observations)
    for p in VENUES:
        if _quotes(p, contracts[p], observations[p], at_ms) is None:
            raise ValueError("Unverified contract snapshot.")
    return RuleReview(home, native=native)


def _index(provider, rows, at, native):
    if not isinstance(rows, list) or len(rows) > 16:
        raise ValueError("Choose at most 16 contracts from each venue.")
    entries = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"title", "terms", "frame"}:
            raise ValueError("Invalid discovery input.")
        title, terms = row["title"], row["terms"]
        if (
            not isinstance(title, str)
            or not title.isprintable()
            or not 1 <= len(title.strip()) <= 512
            or len(title) > 512
            or not isinstance(terms, dict)
            or set(terms) != {"market_id", *FIELDS}
        ):
            raise ValueError("Incomplete candidate.")
        key = terms["market_id"]
        if not isinstance(key, str) or not _MARKET_IDS[provider].fullmatch(key) or key in entries:
            raise ValueError("Invalid or duplicate market.")
        try:
            signature = native_leg(provider, terms, row["frame"]) if native else None
            quotes = _quotes(provider, terms, row["frame"], at)
        except (TypeError, ValueError, KeyError, ArithmeticError, AttributeError):
            quotes = signature = None
        entries[key] = (terms, *_tokens(title), quotes, signature)
    return entries


def scan(home, *, kalshi, polymarket, at_ms, exclude, native=False):
    if (
        type(at_ms) is not int
        or at_ms < 0
        or not isinstance(exclude, list)
        or len(exclude) > 256
        or any(
            not isinstance(key, list)
            or len(key) != 2
            or not all(isinstance(v, str) and _MARKET_IDS[p].fullmatch(v) for p, v in zip(VENUES, key))
            for key in exclude
        )
    ):
        raise ValueError("Invalid comparison boundary or exclusion.")
    excluded = {tuple(key) for key in exclude}
    output = []
    with localcontext(Context(prec=48)):
        left = _index("kalshi", kalshi, at_ms, native)
        right = _index("polymarket", polymarket, at_ms, native)
        for a, (x, words, nums, k_quotes, k_leg) in left.items():
            for b, (y, other, values, p_quotes, p_leg) in right.items():
                common = words & other
                if (a, b) in excluded or nums != values or not common or len(common) * 2 < len(words | other):
                    continue
                legs = {"kalshi": k_leg, "polymarket": p_leg} if native else None
                review = RuleReview(home, native=legs)
                item = review.inspect({"kalshi": x, "polymarket": y})
                if item["decision"] == "reject":
                    continue
                orientation = "unknown"
                if all(_known("orientation", r["orientation"]) for r in (x, y)):
                    orientation = "same" if x["orientation"] == y["orientation"] else "inverted"
                current = k_quotes is not None and p_quotes is not None
                opposing = current and any(
                    k_quotes[k] is not None and p_quotes[p] is not None for k, p in (("yes", "no"), ("no", "yes"))
                )
                output.append(
                    {
                        "kalshi": a,
                        "polymarket": b,
                        "shared_words": sorted(common),
                        "orientation": orientation,
                        "review": item["decision"],
                        "review_scope": item["review_scope"],
                        "review_sha256": item["sha256"],
                        "blocked": item["blocked"] + ([] if current else ["unverified_frame"]),
                        "equivalent": item["equivalent"] and opposing,
                        "opposing_asks": opposing,
                        "quotes": {"kalshi": k_quotes, "polymarket": p_quotes},
                        "basis": "quote_only",
                    }
                )
    output.sort(key=lambda r: (-len(r["shared_words"]), r["kalshi"], r["polymarket"]))
    return {"candidates": output, "pairs_considered": len(left) * len(right)}
