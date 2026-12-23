"""A closed, deterministic grammar for local spot drafts. Uses only shipped packs and the public capability table."""

from __future__ import annotations

import re

from krellbot.application.venue_capabilities import coverage
from krellbot.pack import lint
from krellbot.packs.catalogue import list_examples

EXAMPLE = "Mean reversion for ETH/USD on Coinbase with 8% allocation and a 4% stop"
CROSS_EXAMPLE = (
    "Buy BTC/USD on Coinbase when the 9-hour SMA crosses above the 23-hour SMA and sell on the reverse. "
    "Use 5% allocation and a 3% stop."
)
# Refusals never repeat the request: it may hold text the person did not mean to keep.
_EXAMPLES = f"Example: {EXAMPLE}. Or: {CROSS_EXAMPLE}"
GUIDANCE = (
    "Not saved. Name mean reversion, range breakout or dual moving average, or two SMA lengths in hours. "
    "Add a USD or USDT pair, a venue, a whole allocation from 1 to 100% and a whole stop from 1 to 99%. " + _EXAMPLES
)
# Refusals name only ids and pairs from the coverage table, never the words that asked for them.
_UNKNOWN_VENUE = "Not saved. That venue id is unknown. Known ids include {venues}."
_VENUE_EXAMPLES = ("coinbase", "kraken", "binance", "okx")
_NO_PAIR = "Not saved. That venue lists no hourly paper pair by that name. Its hourly pairs: {pairs}."
_NO_HOURLY = "Not saved. That venue has no hourly paper data for that pair."
_BAD_LENGTHS = "Not saved. The first SMA must be at least 2 hours and shorter than the second."
NOTE = (
    "This is an unvalidated draft. The starter's other rules were copied as they are, "
    "not adjusted to this market. Review it, then call validate with its revision_id."
)
_STARTERS = {
    "mean reversion": "starter-mean-reversion-band",
    "range breakout": "starter-range-breakout",
    "dual moving average": "starter-dual-ma-crossover",
}
_MARKET = r"(?P<symbol>[a-z0-9]{2,12}/[a-z0-9]{2,8}) on (?P<venue>[a-z0-9]{2,16})"
_LIMITS = r"(?P<size>[1-9][0-9]?|100)% allocation and (?:a )?(?P<stop>[1-9][0-9]?)% stop[.]?"
_STARTER = re.compile(
    r"(?:draft (?:an? )?)?(?:hourly )?(?P<name>mean reversion|range breakout|dual moving average)"
    r"(?: strategy)? for " + _MARKET + " with " + _LIMITS
)
_CROSS = re.compile(
    "buy " + _MARKET + r" when (?:the )?(?P<fast>[1-9][0-9]{0,2})[ -]hour sma crosses above "
    r"(?:the )?(?P<slow>[1-9][0-9]{0,2})[ -]hour sma and sell on the reverse[.]? use " + _LIMITS
)


def _pair(name: str) -> str | None:
    if name == "XXBTZUSD":
        return "BTC/USD"
    market = re.fullmatch(r"([A-Z0-9]{2,12})[-/]?(USDT|USD)", name)
    return "/".join(market.groups()) if market else None


def _market(venue: str, symbol: str) -> str:
    """The venue's own name for ``symbol`` with hourly paper data. Raises ``ValueError`` with a true refusal."""
    spot = coverage()["spot"]
    if venue not in spot:
        raise ValueError(_UNKNOWN_VENUE.format(venues=", ".join(v for v in _VENUE_EXAMPLES if v in spot)))
    instruments = spot[venue].get("instruments", {})
    named = [name for name in instruments if _pair(name) == symbol]
    market = next((name for name in named if "1h" in instruments[name]), None)
    if market:
        return market
    if named:
        raise ValueError(_NO_HOURLY)
    pairs = [_pair(name) for name, frames in instruments.items() if "1h" in frames and _pair(name)]
    raise ValueError(_NO_PAIR.format(pairs=", ".join(pairs) or "none"))


def draft_pack(sentence: object) -> dict:
    """Resolve every word before constructing a strategy. The draft service assigns its own ID.

    Raises ``ValueError`` with guidance the caller may show as it is.
    """
    if not isinstance(sentence, str) or len(sentence) > 240 or not sentence.isascii():
        raise ValueError(GUIDANCE)
    text = " ".join(sentence.lower().split())
    match = _STARTER.fullmatch(text) or _CROSS.fullmatch(text)
    if not match:
        raise ValueError(GUIDANCE)
    options = match.groupdict()
    venue = options["venue"]
    symbol = options["symbol"].upper()
    market = _market(venue, symbol)
    rule = options.get("name", "dual moving average")
    origin = next(example for example in list_examples() if example["id"] == _STARTERS[rule])
    pack = origin["pack"]
    if "fast" in options:
        fast, slow = int(options["fast"]), int(options["slow"])
        if not 2 <= fast < slow:
            raise ValueError(_BAD_LENGTHS)
        pack["indicators"]["fast_sma"]["len"] = fast
        pack["indicators"]["slow_sma"]["len"] = slow
    size, stop = int(options["size"]), int(options["stop"])
    # Drafts that differ only in size, stop or SMA lengths get labels the person can tell apart.
    label = [f"{rule.capitalize()} {symbol}"]
    if "fast_sma" in pack["indicators"]:
        label.append(f"{pack['indicators']['fast_sma']['len']}h/{pack['indicators']['slow_sma']['len']}h SMA")
    label += [f"{size}% allocation", f"{stop}% stop"]
    pack.update(
        label=", ".join(label),
        author="krell",
        origin="Local draft from the hourly " + rule + " template.",
        markets=[{"venue": venue, "pair": market}],
        risk={"max_account_pct": size, "stop": {"type": "pct", "pct": stop}},
    )
    if pack["timeframe"] != "1h":
        raise ValueError(GUIDANCE)
    if errors := lint.check(pack):
        raise ValueError(f"Not saved. {errors[0]['field']}: {errors[0]['message']}")
    del pack["id"]
    return pack
