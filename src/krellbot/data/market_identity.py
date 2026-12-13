"""Offline pair identity for paper balances, portfolio research and allocation lint."""

from __future__ import annotations

import re
from typing import Any

CODE_INVALID_PAIR = "invalid_pair"
CODE_AMBIGUOUS_PAIR = "ambiguous_pair"


def base_quote(pair: str) -> tuple[str, str]:
    """Split a venue pair into ``(base, quote)``.

    Mirrors the paper venue's pair split so the owned-position projection
    and the engine agree on which balance is this market's holding.
    Coinbase product ids use ``BASE-QUOTE`` (wave paper arm: ``BTC-USD``);
    Binance-class compact symbols strip longer stablecoin suffixes first
    (``BTCUSDT`` → BTC/USDT); Kraken-style compact pairs like ``SUIUSD``
    strip a trailing ``USD``.
    """
    if not pair:
        return ("", "")
    if "-" in pair:
        base, _, quote = pair.partition("-")
        if base and quote and "-" not in quote:
            return base, quote
    for quote in ("USDT", "USDC", "USD"):
        if pair.endswith(quote) and len(pair) > len(quote):
            return pair[: -len(quote)], quote
    if len(pair) >= 6:
        return pair[:-3], pair[-3:]
    return pair, ""


# Kraken's legacy asset codes: an ``X`` (crypto) or ``Z`` (fiat) before a
# three-letter asset. Kraken lists exactly these; any other asset is written
# plain (``SUI``, ``XTZ``), so no other four-letter code is shortened.
_KRAKEN_LEGACY_CODES: frozenset[str] = frozenset(
    {
        "XETC",
        "XETH",
        "XLTC",
        "XMLN",
        "XREP",
        "XXBT",
        "XXDG",
        "XXLM",
        "XXMR",
        "XXRP",
        "XZEC",
        "ZAUD",
        "ZCAD",
        "ZEUR",
        "ZGBP",
        "ZJPY",
        "ZUSD",
    }
)
# A venue's own bare spot symbol (``SUIUSD``, ``BTCUSDT``, ``XXBTZUSD``).
_BARE_SYMBOL = re.compile(r"[A-Z0-9]{4,20}")
# Quote assets a bare symbol can end in where a shorter one also fits: a
# bare ``XRPRLUSD`` is XRP/RLUSD or XRPRL/USD. Longest first.
_USD_QUOTES: tuple[str, ...] = ("PYUSD", "RLUSD", "FDUSD", "TUSD", "BUSD", "USDT", "USDC", "USD")
# The rarer stablecoin quotes need a base of at least three letters before
# them: ``XBTUSD`` and ``DOTUSD`` are never read as XB/TUSD or DO/TUSD.
_COMMON_QUOTES: frozenset[str] = frozenset({"USD", "USDT", "USDC"})


def _kraken_aliases() -> dict[str, str]:
    """Kraken's names for assets every other venue spells otherwise (``XBT`` is BTC, ``XDG`` is DOGE).

    Read from the table ``data.instruments.native_pair`` writes Kraken
    symbols with, inverted, so the two never disagree.
    """

    from krellbot.data.instruments import _KRAKEN_BASES

    return {kraken: asset for asset, kraken in _KRAKEN_BASES.items()}


def _asset(venue: str, code: str) -> str:
    """One side of a pair as an asset: Kraken's legacy prefix dropped, Kraken's aliases resolved."""

    if venue == "kraken" and code in _KRAKEN_LEGACY_CODES:
        code = code[1:]
    return _kraken_aliases().get(code, code)


def _legacy_era_bases() -> frozenset[str]:
    """The assets Kraken writes before a legacy quote code (``XBTZUSD``, ``ETHZUSD``, ``USDTZUSD``).

    The three-letter halves of ``_KRAKEN_LEGACY_CODES`` (XBT, ETH, XRP, LTC,
    XLM, ETC, ZEC, XMR, REP, MLN, XDG, and the fiat), their names elsewhere
    (``data.instruments._KRAKEN_BASES``: BTC, DOGE) and USDT, the one
    stablecoin Kraken keys this way (``USDTZUSD``). Kraken writes every
    other asset plain: ``AI16ZUSD`` is AI16Z/USD and ``DYDXXBT`` is DYDX/BTC.
    """

    from krellbot.data.instruments import _KRAKEN_BASES

    return frozenset({code[1:] for code in _KRAKEN_LEGACY_CODES} | set(_KRAKEN_BASES) | {"USDT"})


def _bare_splits(venue: str, symbol: str) -> dict[tuple[str, str], tuple[str, str]]:
    """Every reading a bare symbol has: its ``(base, quote)`` assets, each with the letters it split into.

    * A USD-family quote reads after a base of two letters or more (three
      for the rarer stablecoins, so ``XBTUSD`` is never XB/TUSD).
    * On Kraken, a legacy quote code (``ZUSD``, ``XXBT``, ...) reads as that
      asset only after a legacy-era base (``_legacy_era_bases``), and then
      replaces the plain reading of the same letters: ``XBTZUSD`` is
      BTC/USD, ``USDTZUSD`` is USDT/USD. After any other base the plain
      reading stands (``AI16ZUSD`` is AI16Z/USD), unless that base itself
      ends in the code's prefix letter (``AI16ZZUSD``, ``DYDXXXBT``): it then
      reads both ways and is refused, never guessed.
    """

    splits: dict[tuple[str, str], tuple[str, str]] = {}

    def add(base: str, quote: str) -> None:
        splits[(_asset(venue, base), _asset(venue, quote))] = (base, quote)

    for quote in _USD_QUOTES:
        base = symbol[: -len(quote)]
        if symbol.endswith(quote) and len(base) >= (2 if quote in _COMMON_QUOTES else 3):
            add(base, quote)
    if venue == "kraken":
        era = _legacy_era_bases()
        for code in sorted(_KRAKEN_LEGACY_CODES):
            base = symbol[:-4]
            if not symbol.endswith(code) or len(base) < 2:
                continue
            plain = (base + code[0], code[1:])
            if base in era:
                splits.pop((_asset(venue, plain[0]), _asset(venue, plain[1])), None)
                add(base, code)
            elif base.endswith(code[0]):
                add(*plain)
                add(base, code)
    return splits


def _bare_readings(venue: str, symbol: str) -> set[tuple[str, str]]:
    """Every ``(base, quote)`` a bare symbol can be read as, assets resolved (``_bare_splits``)."""

    return set(_bare_splits(venue, symbol))


def ambiguous_words(venue: str, pair: str) -> str:
    """Plain words for a bare symbol that reads two ways, naming it and its dashed spellings.

    ``SHIBUSD reads as SHIB in USD, or SHI in BUSD. Write it with a dash:
    SHIB-USD or SHI-BUSD.`` The pair is the pack's own market text
    (``A-Z`` and ``0-9`` only, the pack lint's pattern).
    """

    text = pair.strip().upper()
    splits = sorted(_bare_splits(venue, text).values(), key=lambda split: (len(split[1]), split))
    readings = ", or ".join(f"{base} in {quote}" for base, quote in splits)
    dashed = " or ".join(f"{base}-{quote}" for base, quote in splits)
    return f"its pair {text} has no dash and reads as {readings}. Write it with a dash: {dashed}."


def read_market(venue: str, pair: Any) -> tuple[str, str] | str:
    """The ``(base, quote)`` assets a pair names on ``venue``, or the refusal code of a pair that names none.

    * A pair written with a separator (``BTC-PYUSD``, ``XXBT/ZUSD``) splits
      there, and each side is read as an asset: on Kraken its legacy codes
      (``XXBT``, ``XETH``, ``ZUSD``, ``ZEUR``, ...) drop their prefix, and
      Kraken's aliases resolve (``XBT`` is BTC, ``XDG`` is DOGE, the table
      ``data.instruments.native_pair`` uses). The separator is never thrown
      away: ``native_pair`` writes ``BTC-PYUSD`` as ``XBTPYUSD``, which no
      longer says where the quote starts.
    * A bare symbol splits where it can only be read one way: Kraken's
      eight-letter legacy names by their two codes (``XXBTZUSD``), then the
      readings ``_bare_splits`` finds (a USD-family quote: ``PYUSD``,
      ``RLUSD``, ``FDUSD``, ``TUSD``, ``BUSD``, ``USDT``, ``USDC``, ``USD``;
      on Kraken a legacy quote code after a legacy-era base). A symbol that
      reads two ways (``XRPRLUSD`` is XRP/RLUSD or XRPRL/USD; ``SHIBUSD`` is
      SHI/BUSD or SHIB/USD) is ``ambiguous_pair``: write it with a dash. A
      symbol none of those fit splits as the paper venue splits it
      (``application.paper.base_quote``: the last three letters, ``ETHXBT``).
    * Anything else is ``invalid_pair``.

    Two packs on one market, however each spells it, read the same; a quote
    asset is compared the same way.

    Known limits, by design: a two-letter base before a rarer stablecoin
    reads as USD (``OPPYUSD`` is OPPY/USD, not OP/PYUSD); a USD-suffixed
    stablecoin this list does not name reads as USD (``BTCAUSD`` is
    BTCA/USD); and a five-letter bare symbol with a quote outside the USD
    family has no reading (``OPEUR``: write ``OP-EUR``). No listed Kraken or
    Coinbase pair hits these.
    """

    from krellbot.data.instruments import _HUMAN_PAIR

    if not isinstance(pair, str):
        return CODE_INVALID_PAIR
    text = pair.strip().upper()
    split = _HUMAN_PAIR.fullmatch(text)
    if split is not None:
        return _asset(venue, split.group(1)), _asset(venue, split.group(2))
    if _BARE_SYMBOL.fullmatch(text) is None:
        return CODE_INVALID_PAIR
    if venue == "kraken" and len(text) == 8 and text[:4] in _KRAKEN_LEGACY_CODES and text[4:] in _KRAKEN_LEGACY_CODES:
        return _asset(venue, text[:4]), _asset(venue, text[4:])
    readings = _bare_readings(venue, text)
    if len(readings) > 1:
        return CODE_AMBIGUOUS_PAIR
    if readings:
        return next(iter(readings))
    base, quote = base_quote(text)
    if not base or not quote:
        return CODE_INVALID_PAIR
    return _asset(venue, base), _asset(venue, quote)


def market_identity(venue: str, pair: Any) -> tuple[str, str] | None:
    """``read_market``'s ``(base, quote)``, or ``None`` for a pair it refuses."""

    market = read_market(venue, pair)
    return None if isinstance(market, str) else market
