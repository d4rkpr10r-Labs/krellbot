"""Conservative, bounded cross-venue discovery. Titles can nominate, never approve."""

from __future__ import annotations

import re
import unicodedata
from decimal import Context, Decimal, localcontext

from krellbot.application.markets import _MARKET_IDS
from krellbot.application.paired_simulation import _fee_terms, _text, depth_status, fee_status, recorded_leg
from krellbot.application.rule_mapping import (
    FIELDS,
    VENUES,
    RuleReview,
    _canonical,
    _known,
    comparison,
    native_identity,
)
from krellbot.execution.event_contracts import estimate_buy_cost

# Filler, comparison and negation words do not count, so a question and its opposite still pair up for review.
_IGNORE = frozenset(
    [
        "not",
        "no",
        "never",
        "cannot",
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
    ]
)
# A sign only where the dash does not join two words or numbers, as in 2026-12-31.
# A scale or percent belongs to its number, so 100k is 100,000 and 5% is not 5.
_NUMBER = re.compile(
    r"(?:(?<![\w.])([-\u2212\u2013]))?(\d+(?:\.\d+)?|(?<!\d)\.\d+)"
    r"(?:(k|m|bn|b)\b|\s?(thousand|million|billion|trillion)\b)?(\s?(?:%|percent\b|pct\b))?"
)
_SCALE = {"k": 3, "thousand": 3, "m": 6, "million": 6, "b": 9, "bn": 9, "billion": 9, "trillion": 12}
# A word ending in n't, such as won't or isn’t, is a negation like "not". Its letters are not extra words.
# A search starts only where a word starts, so each word is read once and a long title costs no more than its length.
_NEGATION = re.compile(r"(?<![^\W\d_])[^\W\d_]+n['\u2019\u02bc]t(?![^\W\d_])")


def _tokens(title):
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", title.casefold())
    numbers = []
    for sign, digits, short, word, percent in _NUMBER.findall(text):
        # Built from its digits, so no Decimal context can round two numbers together.
        value = Decimal(digits).as_tuple()
        scale = _SCALE.get(short or word, 0)
        numbers.append((Decimal((int(bool(sign)), value.digits, value.exponent + scale)), bool(percent)))
    found = re.findall(r"[^\W\d_]+", _NEGATION.sub(" ", _NUMBER.sub(" ", text)))
    return set(found) - _IGNORE, tuple(numbers)


def _quotes(provider, terms, raw, at):
    """The checks of a two-leg study, then each outcome's best ask and one minimum order's cost.

    Also what the capture is (`native_identity`), or None when it cannot be read. A capture that fails a check, such
    as a stale one, still says what it is.
    """
    identity = None
    if raw is None:
        return {"status": "missing"}, identity
    try:
        status, frame = recorded_leg(provider, terms, raw, at)
        identity = native_identity(frame)
        if status:
            return {"status": status}, identity
        market = frame.market
        minimum = market.quantity_rule.minimum
        unpriced = fee_status(frame.fees, at)
        result = {"status": "current"}
        for side in ("yes", "no"):
            if market.quantity_rule.check(minimum) is not None:
                reason = "quantity_rule"
            else:
                reason = depth_status(provider, market, frame.book, side)
            if reason:
                result[side] = {"status": reason}
                continue
            # A price without size. The recorded size at this ask is never used.
            ask = Decimal(frame.book[side + "_asks"][0]["price"])
            quote = {
                "status": unpriced or "estimated",
                "ask": _text(ask),
                "minimum": _text(minimum),
                "fee": None,
                "cost": None,
                "fee_schedule": None,
                "currency": market.payoff.currency,
            }
            if not unpriced:
                # One order of the minimum, rounded as one paper order is. Not a per-contract rate.
                cost = estimate_buy_cost(frame.fees, ask, minimum)
                # The terms behind the fee, as in the two-leg study, so a waived fee shows when it ends.
                quote.update(fee=_text(cost - minimum * ask), cost=_text(cost), fee_schedule=_fee_terms(frame.fees))
            result[side] = quote
        return result, identity
    except (TypeError, ValueError, KeyError, ArithmeticError, AttributeError, RecursionError):
        return {"status": "invalid"}, identity


def _index(provider, rows, at):
    if not isinstance(rows, list) or len(rows) > 16:
        raise ValueError("Choose at most 16 contracts from each venue.")
    entries = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"title", "terms", "frame"}:
            raise ValueError("Invalid discovery input.")
        title, terms = row["title"], row["terms"]
        # The length limit comes first, so no character of a longer title is read.
        if not isinstance(title, str) or len(title) > 512:
            raise ValueError("Incomplete candidate.")
        # A no-break or other typographic space reads as a space. Control and format characters still refuse.
        title = "".join(" " if unicodedata.category(c) == "Zs" else c for c in title)
        if (
            not title.isprintable()
            or not title.strip()
            or not isinstance(terms, dict)
            or set(terms) != {"market_id", *FIELDS}
        ):
            raise ValueError("Incomplete candidate.")
        key = terms["market_id"]
        if not isinstance(key, str) or not _MARKET_IDS[provider].fullmatch(key) or key in entries:
            raise ValueError("Invalid or duplicate market.")
        try:
            # Refuse what the review digest cannot encode before any pair is tried.
            _canonical(terms)
        except (TypeError, ValueError, RecursionError):
            raise ValueError("Incomplete candidate.") from None
        entries[key] = (terms, *_tokens(title), *_quotes(provider, terms, row["frame"], at))
    return entries


def native_review(home, contracts, observations, at_ms):
    """The version 2 review of one pair, from both captures at the reference time, as the shortlist reviews it.

    A capture that cannot be read leaves its venue without an identity. One that fails a check at the reference time
    blocks approval as unverified_frame, so the review gives the same digest and blocked fields as a shortlist row.
    """
    if type(at_ms) is not int or not 0 <= at_ms <= 253402300799999:
        raise ValueError("Invalid comparison time.")
    if not isinstance(observations, dict) or set(observations) != set(VENUES):
        raise ValueError("Supply both observed contracts.")
    # The contracts first, so each capture is read against valid terms.
    comparison(contracts)
    with localcontext(Context(prec=48)):
        seen = {p: _quotes(p, contracts[p], observations[p], at_ms) for p in VENUES}
    current = all(quotes["status"] == "current" for quotes, _ in seen.values())
    return RuleReview(home, native={p: identity for p, (_, identity) in seen.items()}, current=current)


def scan(home, *, kalshi, polymarket, at_ms, exclude, native=False):
    """Candidate pairs. With `native`, each pair is reviewed with both captures' identities (version 2)."""
    if (
        type(at_ms) is not int
        or not 0 <= at_ms <= 253402300799999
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
    review = RuleReview(home)
    output = []
    with localcontext(Context(prec=48)):
        left = _index("kalshi", kalshi, at_ms)
        right = _index("polymarket", polymarket, at_ms)
        for a, (x, words, nums, k_quotes, k_identity) in left.items():
            for b, (y, other, values, p_quotes, p_identity) in right.items():
                common = words & other
                if (a, b) in excluded or nums != values or not common or len(common) * 2 < len(words | other):
                    continue
                current = k_quotes["status"] == p_quotes["status"] == "current"
                identities = {"kalshi": k_identity, "polymarket": p_identity}
                contracts = {"kalshi": x, "polymarket": y}
                if native:
                    # The review itself blocks a capture that fails a check, so the row reads as the review does.
                    item = RuleReview(home, native=identities, current=current).inspect(contracts)
                    blocked = item["blocked"]
                else:
                    item = review.inspect(contracts)
                    blocked = item["blocked"] + ([] if current else ["unverified_frame"])
                if item["decision"] == "reject":
                    continue
                # An approval names the bet, not a price. One direction needs a quoted ask on each venue: Kalshi
                # YES with Polymarket NO, or Kalshi NO with Polymarket YES. An outcome refused as no_depth,
                # invalid_depth, crossed or quantity_rule has no ask. Size and fee terms do not decide it.
                opposing = current and any(
                    "ask" in k_quotes[k] and "ask" in p_quotes[p] for k, p in (("yes", "no"), ("no", "yes"))
                )
                equivalent = item["equivalent"] and opposing
                output.append(
                    {
                        "kalshi": a,
                        "polymarket": b,
                        "shared_words": sorted(common),
                        # Each contract has one declaration for all its partners, so two declarations prove
                        # neither the same bet nor two sides of one bet. Only an approval of the exact pair
                        # shows the same bet, and rule review cannot approve declarations that differ.
                        "orientation": "same" if equivalent else "unknown",
                        "declared_orientation": {
                            p: r["orientation"] if _known("orientation", r["orientation"]) else None
                            for p, r in zip(VENUES, (x, y))
                        },
                        "review": item["decision"],
                        "review_sha256": item["sha256"],
                        "blocked": blocked,
                        "equivalent": equivalent,
                        "quotes": {"kalshi": k_quotes, "polymarket": p_quotes},
                        "basis": "quote_only",
                        # What each capture is, as the version 2 digest binds it.
                        **({"native": identities} if native else {}),
                    }
                )
    output.sort(key=lambda r: (-len(r["shared_words"]), r["kalshi"], r["polymarket"]))
    return {"candidates": output, "pairs_considered": len(left) * len(right)}
