"""Shared-capital research job (M30.8): several saved revisions on one ledger.

A ``research.portfolio`` request runs 1 to ``MAX_PORTFOLIO_PACKS`` saved
revisions, each over its own dataset, against one Decimal cash balance in
the order the request lists them (decision 21), through the M30.7 engine
(``backtest.portfolio.PortfolioBacktester``). The request is::

    {
      "packs": [{"revision_id", "dataset_csv" | "dataset_id", "venue"?, "pair"?}, ...],
      "starting_capital": "<plain decimal text>",
      "from_ms": <int>, "to_ms": <int>,
      "fee_bps"?: <int>, "slippage_bps"?: <int>, "slippage_mult"?: <number>
    }

This module owns the request's shape, its preparation and the side-car
document; the job layer (``krellbot.api.jobs``) owns the job, the run id,
the file and the route:

  * ``portfolio_request_refusal`` refuses a malformed request before any
    IO: a field the request does not take, no packs or more than eight, a
    revision id that is not a saved revision's sha256, a pack with no
    dataset or two, a venue outside the research whitelist, a starting
    capital that is not plain decimal text or is outside ``0`` to
    ``MAX_STARTING_CAPITAL``, a window that is not two whole milliseconds
    in order, and costs outside their ranges. Its words are fixed text with
    at most a pack number, a count or the validated capital in them.
  * ``prepare_portfolio`` reads what the run needs and refuses what cannot
    share one ledger. Each pack is read and checked exactly as a single
    research run reads it (``ResearchService``): the revision's pack file,
    read once and checked against its id
    (``StrategyDraftService.checked_revision``), the legacy and lint
    checks, its market on the venue, its timeframe, the
    editor keys stripped (``strategy_ir.strip_editor``), so its
    ``pack_sha256`` is the receipt identity its single run carries. Then
    the packs must share one venue and one quote asset (the engine keeps
    one unit-less cash balance), name distinct markets once each venue's
    aliases are resolved (``read_market``: Kraken ``BTC-USD``,
    ``XXBT-ZUSD``, ``XBTUSD`` and ``XXBTZUSD`` are one market, and
    ``BTC-PYUSD`` is quoted in PYUSD, not USD), and run on one
    timeframe. Then each dataset is read, checked for gaps and cut to the
    request's window as a single run cuts it, and each pack meets its
    strategy's holdout lock as a single run does (M29.6). Last, every
    series must carry the same bars inside the window: the window is the
    caller's explicit choice, and nothing is trimmed, filled or resampled
    to make the series agree (``series_misaligned`` names the first bar
    that differs). The API runs it before a job exists and answers 400;
    the runner runs it again on the bytes it reads.
  * ``run_prepared`` builds the engine and runs it. Its construction
    refusals and the engine's known runtime errors (the cash-negative
    ``AssertionError`` at extreme magnitudes, ``NumericRangeExceeded``,
    ``decimal.InvalidOperation``, and a pack rule that cannot evaluate)
    come back as a refusal with a fixed code and fixed words, never the
    exception's text.
  * ``new_portfolio_document`` and ``finished_document`` build the job's
    side-car: the declared order, what each pack resolved to, the run id
    and its inputs, the result when it scored, or the code and fixed words
    of why not.

Every figure is a backtest over the caller's datasets, never market
performance: the document says so in ``basis`` and ``labels``.

The opt-in ``profile: "pools_v1"`` (ADR 0713) replaces the top-level
``packs`` and ``starting_capital`` with ``pools``: up to
``MAX_POOL_PACKS`` packs in all, each pool one ledger with its own capital
in its own quote asset, over the shared window and costs. Every pool is
prepared before any is scored (``prepare_pools``), two pools never share a
venue, quote and timeframe, and the study's id binds every pool's run
inputs in order (``pool_study_inputs``). The scored study holds each pool's
own document and nothing combined: no converted, summed or transferred
amount. ``bound_pools`` refuses a pooled side-car that is not whole.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from krellbot.application.paper import base_quote
from krellbot.application.research_batch import BATCH_VENUES, MAX_WINDOW_MS
from krellbot.backtest.portfolio import (
    INSUFFICIENT_CASH,
    RESULT_KIND,
    PortfolioBacktester,
    PortfolioPack,
    PortfolioRefused,
    PortfolioResult,
)
from krellbot.backtest.receipt import pack_sha256 as receipt_pack_sha256
from krellbot.pack.model import Candle

PORTFOLIO_SCHEMA_VERSION = "1"

# At most this many packs share one ledger in one job (as a batch's members).
MAX_PORTFOLIO_PACKS = 8
# The opt-in profile of separately funded pools (ADR 0713), and the most packs
# all its pools hold together.
POOL_PROFILE = "pools_v1"
MAX_POOL_PACKS = 16
# The research venue whitelist every pack's venue must be in.
PORTFOLIO_VENUES: tuple[str, ...] = BATCH_VENUES
# Starting capital is more than zero and at most this much. One billion keeps
# a portfolio five orders of magnitude below where the engine's quantities
# pass 28 significant digits at sub-cent prices (the cash-negative assertion,
# about 1e14), and far above any research account.
MAX_STARTING_CAPITAL = Decimal(1_000_000_000)
# Plain decimal text: digits, an optional fraction, nothing else; at most this long.
MAX_CAPITAL_TEXT = 40
# Fee and slippage in whole basis points: 0 to 100%.
MAX_COST_BPS = 10_000
# The slippage multiplier, from 0 to this.
MAX_SLIPPAGE_MULT = 100
# The route sends at most this many of each pack's attempts, fills and refusals;
# the side-car keeps them all, and ``pack_counts`` counts them in full.
ROUTE_LIST_CAP = 500
# A portfolio job's progress counts its steps: each pack read and checked, then the backtest.
PORTFOLIO_PROGRESS_UNIT = "step"

# Every figure is a backtest; the label is the agent tools' own word.
PORTFOLIO_BASIS = "backtest"
PORTFOLIO_LABELS: tuple[str, ...] = ("simulated",)

STATUS_NOT_RUN = "not_run"
STATUS_SCORED = "scored"
STATUS_REFUSED = "refused"
STATUS_CANCELLED = "cancelled"

# Refusal codes this module adds. The rest are research's own
# (``invalid_pack``, ``gapped_data``, ...) or the engine's (``duplicate_pair``,
# ``mixed_timeframes``, ``series_misaligned``, ...).
CODE_INVALID_PORTFOLIO = "invalid_portfolio"
CODE_PORTFOLIO_TOO_LARGE = "portfolio_too_large"
CODE_STARTING_CAPITAL_OUT_OF_RANGE = "starting_capital_out_of_range"
CODE_REVISION_NOT_FOUND = "revision_not_found"
CODE_UNKNOWN_VENUE = "unknown_venue"
CODE_INVALID_PAIR = "invalid_pair"
CODE_AMBIGUOUS_PAIR = "ambiguous_pair"
CODE_MIXED_VENUES = "mixed_venues"
CODE_MIXED_QUOTES = "mixed_quotes"
CODE_DUPLICATE_PAIR = "duplicate_pair"
CODE_MIXED_TIMEFRAMES = "mixed_timeframes"
CODE_SERIES_MISALIGNED = "series_misaligned"
CODE_NUMERIC_OUT_OF_RANGE = "numeric_out_of_range"
CODE_PACK_EVALUATION_FAILED = "pack_evaluation_failed"
CODE_ENGINE_FAILED = "engine_failed"
CODE_PORTFOLIO_TIME_LIMIT = "portfolio_time_limit"
CODE_PORTFOLIO_NOT_SAVED = "portfolio_not_saved"
CODE_DUPLICATE_POOL = "duplicate_pool"

PORTFOLIO_TOP_KEYS: frozenset[str] = frozenset(
    {
        "kind",
        "correlation_id",
        "packs",
        "starting_capital",
        "from_ms",
        "to_ms",
        "fee_bps",
        "slippage_bps",
        "slippage_mult",
    }
)
PORTFOLIO_PACK_KEYS: frozenset[str] = frozenset({"revision_id", "dataset_csv", "dataset_id", "venue", "pair"})
PACK_DATASET_KEYS: tuple[str, ...] = ("dataset_csv", "dataset_id")
# A pool holds what one ledger's request holds apart from the window and costs it shares.
POOL_KEYS: frozenset[str] = frozenset({"packs", "starting_capital"})
POOL_TOP_KEYS: frozenset[str] = (PORTFOLIO_TOP_KEYS - POOL_KEYS) | {"profile", "pools"}

# A saved revision's id: the sha256 of its canonical pack bytes. Nothing else
# ever reaches the draft store's lookup, so no request text becomes a path.
_REVISION_ID = re.compile(r"[0-9a-f]{64}")
# Canonical plain decimal text: no sign, no exponent, no leading zero before the
# point (``010000`` would name the same capital as ``10000`` under another run id).
_PLAIN_DECIMAL = re.compile(r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?")

KEYS_MESSAGE = (
    "A portfolio request takes packs, starting_capital, from_ms and to_ms, and may set fee_bps, "
    "slippage_bps and slippage_mult. This one has a field it does not take."
)
PACKS_MESSAGE = f"A portfolio needs a packs list of 1 to {MAX_PORTFOLIO_PACKS} saved revisions, each with its dataset."
CAPITAL_TEXT_MESSAGE = 'Starting capital must be plain decimal text with no leading zero, such as "10000" or "2500.50".'
WINDOW_MESSAGE = (
    "A portfolio needs its window: from_ms and to_ms, whole milliseconds from 0 to "
    f"{MAX_WINDOW_MS}, with from_ms on or before to_ms. Every pack runs over the same bars inside it."
)
FEE_MESSAGE = f"fee_bps must be whole basis points from 0 to {MAX_COST_BPS}."
SLIPPAGE_MESSAGE = f"slippage_bps must be whole basis points from 0 to {MAX_COST_BPS}."
SLIPPAGE_MULT_MESSAGE = f"slippage_mult must be a number from 0 to {MAX_SLIPPAGE_MULT}."
VENUE_WORDS = " or ".join(PORTFOLIO_VENUES)
PROFILE_MESSAGE = f'profile must be "{POOL_PROFILE}" for separately funded pools, or left out for one shared ledger.'
POOL_KEYS_MESSAGE = (
    "A pooled portfolio takes profile, pools, from_ms and to_ms, and may set fee_bps, slippage_bps and "
    "slippage_mult. Each pool's packs and starting_capital go inside its pool. This one has a field it does not take."
)
POOLS_MESSAGE = (
    f"A pooled portfolio needs a pools list of 1 to {MAX_POOL_PACKS} pools, each with its packs and starting_capital."
)
POOL_PACKS_MESSAGE = (
    f"A pool needs a packs list of 1 to {MAX_POOL_PACKS} saved revisions, each with its dataset, and all pools "
    f"together hold at most {MAX_POOL_PACKS}."
)

# The words for a code the runner or the engine refuses with, outside a
# pack-numbered refusal: fixed text only, never an exception's.
_RUN_MESSAGES: dict[str, str] = {
    CODE_NUMERIC_OUT_OF_RANGE: "The portfolio left the supported numeric range, so no result was kept.",
    CODE_PACK_EVALUATION_FAILED: "A pack's rules could not be evaluated on this data, so no result was kept.",
    CODE_ENGINE_FAILED: "The shared-capital engine stopped on one of its own checks, so no result was kept.",
    CODE_PORTFOLIO_NOT_SAVED: "Krellbot could not save this portfolio's result, so the job did not finish.",
    "no_packs": "A portfolio needs at least one pack.",
    "pack_invalid": "A pack could not be sized by the shared-capital engine.",
    "capital_not_decimal": "Starting capital must be a decimal amount.",
    "capital_not_positive": "Starting capital must be more than zero.",
    "costs_invalid": "Fee and slippage must be whole basis points, zero or more.",
    CODE_DUPLICATE_PAIR: "Two packs trade one market; give each pack its own pair.",
    CODE_MIXED_TIMEFRAMES: "Every pack must run on one timeframe.",
    "empty_series": "Every pack needs bars inside the window.",
    "series_invalid": "A dataset has a bar the engine cannot price.",
    CODE_SERIES_MISALIGNED: "Every pack's data must carry the same bars inside the window.",
}
_RUN_REFUSED_MESSAGE = "The shared-capital backtest refused these inputs, so no result was kept."
# How the engine's one known runtime assertion begins: shared cash below zero
# once a quantity passes 28 significant digits (``engine.py``, ``portfolio.py``).
CASH_NEGATIVE_ASSERTION = "cash negative at t="


def run_message(code: str | None) -> str:
    """Fixed words for a runner or engine refusal ``code``."""

    return _RUN_MESSAGES.get(code or "", _RUN_REFUSED_MESSAGE)


def time_limit_message(limit_words: str) -> str:
    return f"The portfolio did not reach its backtest within {limit_words}, so it stopped. No result was kept."


class PortfolioRequestRefused(Exception):
    """The request cannot run as one shared-capital portfolio; ``code`` and fixed ``message`` say why.

    ``order`` is each pack's entry as far as preparation resolved it (see
    ``order_entry``), so a refused job still lists its declared order.
    ``series`` names, for ``series_misaligned`` only, the first bar that
    differs as whole numbers (see ``_check_aligned``). It goes into the
    job's side-car, never into the 400: research-job refusals are exactly
    ``{code, message}``, and the words already name the bar numbers.
    """

    def __init__(self, code: str, message: str, order: list[dict] | None = None, series: dict | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.message = message
        self.order = list(order or [])
        self.series = dict(series) if series is not None else None

    def refusal(self) -> dict:
        """``{"code", "message"}``: the research-job refusal shape, nothing else."""

        return {"code": self.code, "message": self.message}


def _refusal(code: str, message: str) -> dict:
    return {"code": code, "message": message}


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and value != ""


def _is_whole(value: Any) -> bool:
    return type(value) is int


# ---------------------------------------------------------------------------
# Request shape (no IO)
# ---------------------------------------------------------------------------


def _pack_refusal(number: int, entry: Any) -> dict | None:
    """Why pack ``number`` (1-based) is malformed, or ``None``; fixed words, never the request's."""

    if not isinstance(entry, dict):
        return _refusal(CODE_INVALID_PORTFOLIO, f"Pack {number} must be an object with its revision_id and dataset.")
    if any(key not in PORTFOLIO_PACK_KEYS for key in entry):
        return _refusal(CODE_INVALID_PORTFOLIO, f"Pack {number} has a field a portfolio pack does not take.")
    revision_id = entry.get("revision_id")
    if not isinstance(revision_id, str) or _REVISION_ID.fullmatch(revision_id) is None:
        return _refusal(CODE_INVALID_PORTFOLIO, f"Pack {number} needs the revision_id of a saved revision.")
    datasets = [key for key in PACK_DATASET_KEYS if entry.get(key) is not None]
    if len(datasets) != 1 or not _is_text(entry[datasets[0]]):
        return _refusal(CODE_INVALID_PORTFOLIO, f"Pack {number} needs one dataset: dataset_csv or dataset_id.")
    venue = entry.get("venue")
    if venue is not None and venue not in PORTFOLIO_VENUES:
        return _refusal(CODE_UNKNOWN_VENUE, f"Pack {number} venue must be {VENUE_WORDS}.")
    pair = entry.get("pair")
    if pair is not None and not _is_text(pair):
        return _refusal(CODE_INVALID_PORTFOLIO, f"Pack {number} pair must be a non-empty string.")
    return None


def canonical_capital(text: str) -> str:
    """Starting capital as one spelling per value: trailing fractional zeros dropped, never exponent form.

    ``10000``, ``10000.0`` and ``10000.00`` are all ``10000``; ``2500.50`` is
    ``2500.5``. ``normalize`` writes a whole number as ``1E+4``, so the text
    is formatted back to plain fixed-point. The engine, the side-car and the
    run id all use this text, so one value names one run.
    """

    return format(Decimal(text).normalize(), "f")


def _capital_refusal(value: Any) -> dict | None:
    if not isinstance(value, str) or len(value) > MAX_CAPITAL_TEXT or _PLAIN_DECIMAL.fullmatch(value) is None:
        return _refusal(CODE_INVALID_PORTFOLIO, CAPITAL_TEXT_MESSAGE)
    capital = Decimal(value)
    if capital <= 0 or capital > MAX_STARTING_CAPITAL:
        # The value is validated plain decimal text, so it is safe to show beside the bounds.
        return _refusal(
            CODE_STARTING_CAPITAL_OUT_OF_RANGE,
            f"Starting capital must be more than 0 and at most {MAX_STARTING_CAPITAL}; this request asks for {value}.",
        )
    return None


def _costs_refusal(payload: dict) -> dict | None:
    for key, message in (("fee_bps", FEE_MESSAGE), ("slippage_bps", SLIPPAGE_MESSAGE)):
        value = payload.get(key)
        if value is not None and (not _is_whole(value) or not 0 <= value <= MAX_COST_BPS):
            return _refusal(CODE_INVALID_PORTFOLIO, message)
    mult = payload.get("slippage_mult")
    if mult is not None:
        if type(mult) not in (int, float):
            return _refusal(CODE_INVALID_PORTFOLIO, SLIPPAGE_MULT_MESSAGE)
        # A finite number in range: NaN fails both comparisons, an infinity the upper one.
        if not 0 <= mult <= MAX_SLIPPAGE_MULT:
            return _refusal(CODE_INVALID_PORTFOLIO, SLIPPAGE_MULT_MESSAGE)
    return None


def pool_requests(payload: dict) -> list[dict]:
    """Each pool of a ``pools_v1`` request as a single-ledger request: the shared window and costs, its own packs and capital.

    A request without the profile is its own one ledger.
    """

    if payload.get("profile") != POOL_PROFILE:
        return [payload]
    common = {key: value for key, value in payload.items() if key not in ("profile", "pools")}
    return [{**common, **pool} for pool in payload["pools"]]


def portfolio_request_refusal(payload: Any) -> dict | None:
    """Why ``payload`` is not a portfolio request that can run, as ``{"code", "message"}``, or ``None``.

    Shape only: it reads no file. The API calls it before a job exists and
    answers 400 with it; the runner calls it again on the stored request.
    A request without ``profile`` is one shared ledger of at most
    ``MAX_PORTFOLIO_PACKS``, checked and worded as it always was. With
    ``profile: "pools_v1"`` (ADR 0713) it is ``_pools_refusal``'s.
    """

    if not isinstance(payload, dict) or "profile" not in payload:
        return _ledger_refusal(payload, MAX_PORTFOLIO_PACKS)
    if payload["profile"] != POOL_PROFILE:
        return _refusal(CODE_INVALID_PORTFOLIO, PROFILE_MESSAGE)
    return _pools_refusal(payload)


def _pools_refusal(payload: dict) -> dict | None:
    """A ``pools_v1`` request's shape: separately funded pools over one shared window and costs.

    Only ``profile``, ``pools``, the window and the costs sit at the top. Each
    pool holds exactly ``packs`` and ``starting_capital``, as a single
    ledger takes them, and all pools together list at most
    ``MAX_POOL_PACKS`` packs. The window and costs are checked once, for the
    whole study; a pack or capital refusal names its pool, and its pack
    number counts within that pool.
    """

    if any(key not in POOL_TOP_KEYS for key in payload):
        return _refusal(CODE_INVALID_PORTFOLIO, POOL_KEYS_MESSAGE)
    pools = payload.get("pools")
    if not isinstance(pools, list) or not 1 <= len(pools) <= MAX_POOL_PACKS:
        return _refusal(CODE_INVALID_PORTFOLIO, POOLS_MESSAGE)
    for number, pool in enumerate(pools, start=1):
        if not isinstance(pool, dict) or set(pool) != POOL_KEYS:
            return _refusal(
                CODE_INVALID_PORTFOLIO, f"Pool {number} must hold its packs and starting_capital, and nothing else."
            )
    count = sum(len(pool["packs"]) for pool in pools if isinstance(pool["packs"], list))
    if count > MAX_POOL_PACKS:
        return _refusal(
            CODE_PORTFOLIO_TOO_LARGE,
            f"These pools list {count} packs; at most {MAX_POOL_PACKS} can run in one study. "
            f"Remove {count - MAX_POOL_PACKS}.",
        )
    refusal = _shared_refusal(payload)
    if refusal is not None:
        return refusal
    for number, request in enumerate(pool_requests(payload), start=1):
        refusal = _ledger_refusal(request, MAX_POOL_PACKS, POOL_PACKS_MESSAGE)
        if refusal is not None:
            return _refusal(refusal["code"], f"Pool {number}. {refusal['message']}")
    return None


def _shared_refusal(payload: dict) -> dict | None:
    """The window and the costs: what every pack, and every pool, shares."""

    from_ms, to_ms = payload.get("from_ms"), payload.get("to_ms")
    if (
        not _is_whole(from_ms)
        or not _is_whole(to_ms)
        or not 0 <= from_ms <= MAX_WINDOW_MS
        or not 0 <= to_ms <= MAX_WINDOW_MS
        or from_ms > to_ms
    ):
        return _refusal(CODE_INVALID_PORTFOLIO, WINDOW_MESSAGE)
    return _costs_refusal(payload)


def _ledger_refusal(payload: Any, limit: int, packs_message: str = PACKS_MESSAGE) -> dict | None:
    """One ledger's shape: at most ``limit`` packs on one starting capital (see ``portfolio_request_refusal``).

    ``packs_message`` answers a missing or empty packs list: a pool's words
    name the pool limit, never the single ledger's eight.
    """

    if not isinstance(payload, dict):
        return _refusal(CODE_INVALID_PORTFOLIO, packs_message)
    if any(key not in PORTFOLIO_TOP_KEYS for key in payload):
        return _refusal(CODE_INVALID_PORTFOLIO, KEYS_MESSAGE)
    packs = payload.get("packs")
    if not isinstance(packs, list) or not packs:
        return _refusal(CODE_INVALID_PORTFOLIO, packs_message)
    if len(packs) > limit:
        return _refusal(
            CODE_PORTFOLIO_TOO_LARGE,
            f"This portfolio lists {len(packs)} packs; at most {limit} can share one ledger. "
            f"Remove {len(packs) - limit}.",
        )
    for number, entry in enumerate(packs, start=1):
        refusal = _pack_refusal(number, entry)
        if refusal is not None:
            return refusal
    refusal = _capital_refusal(payload.get("starting_capital"))
    if refusal is not None:
        return refusal
    return _shared_refusal(payload)


# ---------------------------------------------------------------------------
# Market identity
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# Preparation (reads the revisions and the datasets)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PreparedPack:
    """One pack as the engine runs it, and what it resolved to."""

    index: int
    revision_id: str
    dataset_id: str | None
    pack: dict  # editor keys stripped: what the single research run scores
    pack_id: str
    pack_version: str
    pack_sha256: str
    venue: str
    pair: str
    base: str
    quote: str
    timeframe: str
    data_manifest_sha256: str
    candles: tuple[Candle, ...]


@dataclass(frozen=True)
class PreparedPortfolio:
    """Every pack in declared order, its window cut, and the shared costs and capital."""

    packs: tuple[PreparedPack, ...]
    starting_capital: Decimal
    starting_capital_text: str
    fee_bps: int
    slippage_bps: int
    slippage_mult: float
    from_ms: int
    to_ms: int
    venue: str
    quote: str
    timeframe: str


def order_entry(index: int, entry: dict, resolved: dict | None = None) -> dict:
    """A pack as the side-car lists it in declared order: what it asked for and what it resolved to.

    Never a dataset path: a pack named by ``dataset_csv`` lists ``dataset_id``
    as null, and the bytes it read are named by ``data_manifest_sha256``.
    """

    dataset_id = entry.get("dataset_id") if isinstance(entry, dict) else None
    revision_id = entry.get("revision_id") if isinstance(entry, dict) else None
    out = {
        "index": index,
        "revision_id": revision_id if isinstance(revision_id, str) else None,
        "dataset_id": dataset_id if isinstance(dataset_id, str) else None,
        "pack_id": None,
        "pack_version": None,
        "pack_sha256": None,
        "venue": None,
        "pair": None,
        "market": None,
        "timeframe": None,
        "data_manifest_sha256": None,
        "bar_count": None,
    }
    if resolved:
        out.update({key: value for key, value in resolved.items() if key in out})
    return out


def _pack_words(number: int, words: str) -> str:
    return f"Pack {number}: {words}"


_PACK_MESSAGES: dict[str, str] = {
    CODE_REVISION_NOT_FOUND: "its saved revision was not found.",
    "revision_changed": (
        "its saved revision's file has changed since it was saved. Move <revision SHA-256>.json out of the drafts "
        "folder in the Krellbot home (keep it if you want to look at it), then save it again as a new draft and add "
        "that."
    ),
    "missing_pack": "its saved revision could not be read as a pack.",
    "legacy_pack_not_runnable": "legacy packs cannot run in research.",
    "invalid_pack": "the pack did not pass validation.",
    "pack_has_no_market": "the strategy has no market for this venue and pair.",
    "pack_has_several_markets": "the strategy trades on several markets; name its pair.",
    CODE_UNKNOWN_VENUE: f"its market's venue is not a research venue; use {VENUE_WORDS}.",
    CODE_INVALID_PAIR: "its pair cannot be read as a base and a quote asset.",
    "unsupported_timeframe": "its timeframe is not supported.",
    "invalid_dataset": "its dataset could not be found or read.",
    # Words for ``invalid_dataset`` when a bar's price is not a positive number.
    "invalid_price": "its dataset has a price that is not a number above zero.",
    "empty_dataset": "no bars of its dataset fall inside the window.",
    "gapped_data": "its dataset has gaps.",
}


def _pack_refused(code: str, number: int, order: list[dict], words: str | None = None) -> PortfolioRequestRefused:
    return PortfolioRequestRefused(code, _pack_words(number, _PACK_MESSAGES[words or code]), order)


def _priced(candle: Candle) -> bool:
    """Whether every price of a bar is a finite Decimal above zero, as the engine needs to price it."""

    return all(
        isinstance(price, Decimal) and price.is_finite() and price > 0
        for price in (candle.open, candle.high, candle.low, candle.close)
    )


def _markets(pack: dict) -> list[tuple[str, str]]:
    markets = pack.get("markets")
    if not isinstance(markets, list):
        return []
    return [
        (market["venue"], market["pair"])
        for market in markets
        if isinstance(market, dict) and _is_text(market.get("venue")) and _is_text(market.get("pair"))
    ]


def _resolve_market(pack: dict, venue: Any, pair: Any) -> tuple[str, str] | str:
    """The pack's ``(venue, pair)`` as a single research run resolves it, or a refusal code.

    A named venue runs the pack's first market there, or the one with the
    named pair (``ResearchService._resolve_pair``). No venue runs the pack's
    only market, or the one market the named pair picks.
    """

    markets = _markets(pack)
    if not markets:
        return "pack_has_no_market"
    if isinstance(venue, str):
        for market_venue, market_pair in markets:
            if market_venue == venue and (pair is None or market_pair == pair):
                return market_venue, market_pair
        return "pack_has_no_market"
    candidates = {market for market in markets if pair is None or market[1] == pair}
    if not candidates:
        return "pack_has_no_market"
    if len(candidates) > 1:
        return "pack_has_several_markets"
    return next(iter(candidates))


def _identify(home: Path, number: int, entry: dict, order: list[dict]) -> dict:
    """Read pack ``number``'s revision and resolve its market; the resolved fields, or raise.

    ``order[number - 1]`` is kept up to date with what resolved, so a refusal lists it.
    """

    from krellbot.application.strategy import (
        RevisionChanged,
        RevisionNotFound,
        RevisionUnreadable,
        StrategyDraftService,
    )
    from krellbot.data import TF_MS
    from krellbot.pack import lint as pack_lint
    from krellbot.strategy_ir.v1 import strip_editor

    try:
        # One read of the revision's file, checked against its id: the pack every step below uses.
        _path, _raw, pack = StrategyDraftService(home=home).checked_revision(entry["revision_id"])
    except RevisionChanged:
        raise _pack_refused("revision_changed", number, order) from None
    except RevisionUnreadable:
        raise _pack_refused("missing_pack", number, order) from None
    except (RevisionNotFound, OSError):
        # A draft store that cannot be walked holds no revision this run can read.
        raise _pack_refused(CODE_REVISION_NOT_FOUND, number, order) from None
    if pack_lint.is_legacy(pack):
        raise _pack_refused("legacy_pack_not_runnable", number, order)
    try:
        errors = pack_lint.check(pack)
    except RecursionError:
        errors = ["nested too deep to lint"]
    if errors:
        raise _pack_refused("invalid_pack", number, order)
    stripped = strip_editor(pack)
    resolved: dict[str, Any] = {
        "pack": stripped,
        "pack_id": pack.get("id") if isinstance(pack.get("id"), str) else "",
        "pack_version": pack.get("version") if isinstance(pack.get("version"), str) else "",
        "pack_sha256": receipt_pack_sha256(stripped),
    }
    order[number - 1] = order_entry(number - 1, entry, resolved)
    market = _resolve_market(pack, entry.get("venue"), entry.get("pair"))
    if isinstance(market, str):
        raise _pack_refused(market, number, order)
    venue, pair = market
    resolved.update({"venue": venue, "pair": pair})
    order[number - 1] = order_entry(number - 1, entry, resolved)
    if venue not in PORTFOLIO_VENUES:
        raise _pack_refused(CODE_UNKNOWN_VENUE, number, order)
    identity = read_market(venue, pair)
    if identity == CODE_AMBIGUOUS_PAIR:
        # The words name the pack's own symbol and its dashed spellings.
        raise PortfolioRequestRefused(identity, _pack_words(number, ambiguous_words(venue, pair)), order)
    if isinstance(identity, str):
        raise _pack_refused(identity, number, order)
    base, quote = identity
    timeframe = pack.get("timeframe")
    resolved.update({"base": base, "quote": quote, "market": f"{base}/{quote}"})
    order[number - 1] = order_entry(number - 1, entry, resolved)
    if not isinstance(timeframe, str) or timeframe not in TF_MS:
        raise _pack_refused("unsupported_timeframe", number, order)
    resolved["timeframe"] = timeframe
    order[number - 1] = order_entry(number - 1, entry, resolved)
    return resolved


def _check_shared(identified: list[dict], order: list[dict]) -> None:
    """Refuse packs that cannot share one ledger: venues, quote assets, markets and timeframes."""

    first = identified[0]
    seen: dict[tuple[str, str, str], int] = {}
    for number, pack in enumerate(identified, start=1):
        if pack["venue"] != first["venue"]:
            raise PortfolioRequestRefused(
                CODE_MIXED_VENUES,
                f"Pack {number} runs on {pack['venue']} and pack 1 on {first['venue']}. Every pack in a "
                "portfolio shares one venue's cash, so they must all run on one venue.",
                order,
            )
        if pack["quote"] != first["quote"]:
            raise PortfolioRequestRefused(
                CODE_MIXED_QUOTES,
                f"Pack {number} is quoted in {pack['quote']} and pack 1 in {first['quote']}. The shared cash is "
                "one quote asset, so every pack must trade against the same one.",
                order,
            )
        key = (pack["venue"], pack["base"], pack["quote"])
        earlier = seen.setdefault(key, number)
        if earlier != number:
            raise PortfolioRequestRefused(
                CODE_DUPLICATE_PAIR,
                f"Pack {number} trades the same market as pack {earlier} ({pack['base']}/{pack['quote']} on "
                f"{pack['venue']}), however each spells it. Give each pack its own pair.",
                order,
            )
        if pack["timeframe"] != first["timeframe"]:
            raise PortfolioRequestRefused(
                CODE_MIXED_TIMEFRAMES,
                f"Pack {number} runs on {pack['timeframe']} bars and pack 1 on {first['timeframe']}. Every pack "
                "must run on one timeframe.",
                order,
            )


def _read_series(
    home: Path,
    number: int,
    entry: dict,
    pack: dict,
    *,
    from_ms: int,
    to_ms: int,
    resolve_dataset: Callable[[Any, Any], tuple[Any, dict | None]],
    order: list[dict],
) -> tuple[str, tuple[Candle, ...]]:
    """Read pack ``number``'s dataset and cut its window as a single research run does; or raise."""

    from krellbot.application.research import holdout_lock_key
    from krellbot.data import GapError, check_gaps
    from krellbot.data.cache import parse_csv_with_counts, sha256_bytes
    from krellbot.research.holdout_locks import HoldoutLockRefusal, check_holdout_lock, refusal_message

    dataset_csv, refusal = resolve_dataset(entry.get("dataset_id"), entry.get("dataset_csv"))
    if refusal is not None or not _is_text(dataset_csv):
        raise _pack_refused("invalid_dataset", number, order)
    try:
        body = Path(dataset_csv).read_bytes()
        candles = parse_csv_with_counts(body).candles
    except (OSError, ValueError, ArithmeticError):
        # ArithmeticError: a price cell Decimal cannot read (``InvalidOperation``).
        raise _pack_refused("invalid_dataset", number, order) from None
    digest = sha256_bytes(body)
    slot = number - 1
    order[slot] = {**order[slot], "data_manifest_sha256": digest}
    if not candles:
        raise _pack_refused("empty_dataset", number, order)
    # ``NaN``, ``Infinity``, ``0`` or ``-5`` parse as Decimals; the engine cannot price them.
    if not all(_priced(candle) for candle in candles):
        raise _pack_refused("invalid_dataset", number, order, words="invalid_price")
    timeframe, pair = pack["timeframe"], pack["pair"]
    try:
        check_gaps(candles, timeframe, pair=pair, allow_gaps=False)
    except GapError:
        raise _pack_refused("gapped_data", number, order) from None
    window = tuple(candle for candle in candles if from_ms <= candle.ts_ms <= to_ms)
    if not window:
        raise _pack_refused("empty_dataset", number, order)
    try:
        check_gaps(list(window), timeframe, pair=pair, allow_gaps=False)
    except GapError:
        raise _pack_refused("gapped_data", number, order) from None
    order[slot] = {**order[slot], "bar_count": len(window)}
    # Every research run of a strategy meets its locked holdout (M29.6): a portfolio never scores one.
    key = holdout_lock_key(pack["pack"], venue=pack["venue"], pair=pair, timeframe=timeframe)
    if key is not None:
        try:
            check_holdout_lock(
                home,
                key,
                declared=None,
                scored_from_ms=window[0].ts_ms,
                scored_to_ms=window[-1].ts_ms,
                confirmation=False,
            )
        except HoldoutLockRefusal as exc:
            raise PortfolioRequestRefused(
                exc.code, _pack_words(number, refusal_message(exc.code, key)), order
            ) from None
    return digest, window


_ALIGN_ADVICE = (
    "Every pack runs over the same bars, and Krellbot never trims one pack's data to fit: pick a window "
    "every dataset covers, bar for bar."
)


def _check_aligned(packs: list[PreparedPack], order: list[dict]) -> None:
    """Every series must carry pack 1's bars inside the window: the same count and the same times.

    The words name bar numbers and counts only. The refusal's ``series``
    names the first bar that differs: ``pack`` and ``bar`` (1-based),
    ``ts_ms`` (that pack's bar, ``None`` when it has none there) and
    ``expected_ts_ms`` (pack 1's, ``None`` when it has none there), and
    both bar counts.
    """

    clock = [candle.ts_ms for candle in packs[0].candles]
    for number, pack in enumerate(packs[1:], start=2):
        stamps = [candle.ts_ms for candle in pack.candles]
        if stamps == clock:
            continue
        series = {"pack": number, "bars": len(stamps), "expected_bars": len(clock)}
        for bar, (want, got) in enumerate(zip(clock, stamps), start=1):
            if want != got:
                raise PortfolioRequestRefused(
                    CODE_SERIES_MISALIGNED,
                    f"Bar {bar} of pack {number} inside the window opens at another time than bar {bar} of "
                    f"pack 1. {_ALIGN_ADVICE}",
                    order,
                    {**series, "bar": bar, "ts_ms": got, "expected_ts_ms": want},
                )
        bar = min(len(stamps), len(clock)) + 1
        raise PortfolioRequestRefused(
            CODE_SERIES_MISALIGNED,
            f"Pack {number} has {len(stamps)} bars inside the window and pack 1 has {len(clock)}. {_ALIGN_ADVICE}",
            order,
            {
                **series,
                "bar": bar,
                "ts_ms": stamps[bar - 1] if len(stamps) >= bar else None,
                "expected_ts_ms": clock[bar - 1] if len(clock) >= bar else None,
            },
        )


def _default_fee(venue: str) -> int:
    from krellbot.application.paper import _PAPER_TAKER_BPS

    # The single research run's default (``ResearchService._default_fee``).
    return _PAPER_TAKER_BPS.get(venue, 120)


def prepare_pools(
    home: Path,
    payload: dict,
    *,
    resolve_dataset: Callable[[Any, Any], tuple[Any, dict | None]],
    pack_done: Callable[[int], Any] | None = None,
    order: list[dict] | None = None,
) -> list[tuple[dict, PreparedPortfolio]]:
    """Read and check every pool of a ``pools_v1`` request before any is scored; ``(request, prepared)`` per pool.

    Each pool is prepared exactly as one ledger is (``prepare_portfolio``):
    its revisions, markets, datasets, gaps, window, holdout locks and
    aligned bars. A refusal anywhere names its pool and stops the study, so
    nothing is scored when the last pool's dataset or holdout refuses. Two
    pools on one venue, quote asset and timeframe are ``duplicate_pool``:
    one balance belongs in one pool. ``order`` is filled with every pack in
    study order (index across pools), as far as preparation resolved it;
    ``pack_done(n)`` counts packs across pools. A misaligned window's
    ``series`` names its ``pool``; its ``pack`` counts within that pool.
    Raises ``ValueError`` for a request ``portfolio_request_refusal`` refuses.
    """

    if payload.get("profile") != POOL_PROFILE or portfolio_request_refusal(payload) is not None:
        raise ValueError("not a well-formed pooled portfolio request")
    entries = order if order is not None else []
    entries[:] = new_portfolio_document("", payload)["declared_order"]
    prepared: list[tuple[dict, PreparedPortfolio]] = []
    seen: dict[tuple[str, str, str], int] = {}
    offset = 0
    for number, request in enumerate(pool_requests(payload), start=1):
        local: list[dict] = []
        counted = None if pack_done is None else (lambda done, base=offset: pack_done(base + done))
        try:
            portfolio = prepare_portfolio(
                home, request, resolve_dataset=resolve_dataset, pack_done=counted, order=local, limit=MAX_POOL_PACKS
            )
        except PortfolioRequestRefused as exc:
            series = None if exc.series is None else {"pool": number, **exc.series}
            raise PortfolioRequestRefused(exc.code, f"Pool {number}. {exc.message}", entries, series) from None
        finally:
            # Whatever this pool resolved, even when it refused or a cancel stopped it.
            for position, entry in enumerate(local):
                entries[offset + position] = {**entry, "index": offset + position}
        offset += len(request["packs"])
        key = (portfolio.venue, portfolio.quote, portfolio.timeframe)
        earlier = seen.setdefault(key, number)
        if earlier != number:
            raise PortfolioRequestRefused(
                CODE_DUPLICATE_POOL,
                f"Pool {number} runs on {portfolio.venue} in {portfolio.quote} on {portfolio.timeframe} bars, as pool "
                f"{earlier} does. Packs that share a venue, quote and interval share one balance: put them in one pool.",
                entries,
            )
        prepared.append((request, portfolio))
    return prepared


def prepare_portfolio(
    home: Path,
    payload: dict,
    *,
    resolve_dataset: Callable[[Any, Any], tuple[Any, dict | None]],
    pack_done: Callable[[int], Any] | None = None,
    order: list[dict] | None = None,
    limit: int = MAX_PORTFOLIO_PACKS,
) -> PreparedPortfolio:
    """Read and check everything a well-formed request runs; the prepared portfolio, or raise.

    Raises ``PortfolioRequestRefused`` with a fixed code and fixed words
    (see the module docstring). ``resolve_dataset(dataset_id, dataset_csv)``
    returns the dataset CSV path a pack names, or a refusal (the job layer's
    catalog lookup). ``pack_done(n)`` is called once ``n`` packs' datasets
    are read and checked; it may raise to stop (a cancel, a time limit).
    ``order`` is filled with each pack's entry as far as it resolved.
    Raises ``ValueError`` for a request ``portfolio_request_refusal`` refuses.
    """

    if _ledger_refusal(payload, limit) is not None:
        raise ValueError("not a well-formed portfolio request")
    order = order if order is not None else []
    entries: list[dict] = payload["packs"]
    # Every pack is listed as asked first, so a refusal still names the whole declared order.
    order[:] = [order_entry(index, entry) for index, entry in enumerate(entries)]
    identified = [_identify(home, number, entry, order) for number, entry in enumerate(entries, start=1)]
    _check_shared(identified, order)
    from_ms, to_ms = payload["from_ms"], payload["to_ms"]
    prepared: list[PreparedPack] = []
    for number, (entry, pack) in enumerate(zip(entries, identified), start=1):
        digest, window = _read_series(
            home,
            number,
            entry,
            pack,
            from_ms=from_ms,
            to_ms=to_ms,
            resolve_dataset=resolve_dataset,
            order=order,
        )
        prepared.append(
            PreparedPack(
                index=number - 1,
                revision_id=entry["revision_id"],
                dataset_id=entry.get("dataset_id") if isinstance(entry.get("dataset_id"), str) else None,
                pack=pack["pack"],
                pack_id=pack["pack_id"],
                pack_version=pack["pack_version"],
                pack_sha256=pack["pack_sha256"],
                venue=pack["venue"],
                pair=pack["pair"],
                base=pack["base"],
                quote=pack["quote"],
                timeframe=pack["timeframe"],
                data_manifest_sha256=digest,
                candles=window,
            )
        )
        if pack_done is not None:
            pack_done(number)
    _check_aligned(prepared, order)
    first = prepared[0]
    fee_bps = payload.get("fee_bps")
    slippage_bps = payload.get("slippage_bps")
    slippage_mult = payload.get("slippage_mult")
    capital = canonical_capital(payload["starting_capital"])
    return PreparedPortfolio(
        packs=tuple(prepared),
        starting_capital=Decimal(capital),
        starting_capital_text=capital,
        fee_bps=fee_bps if fee_bps is not None else _default_fee(first.venue),
        # The single research run's defaults (``ResearchService._run``).
        slippage_bps=slippage_bps if slippage_bps is not None else 5,
        slippage_mult=float(slippage_mult) if slippage_mult is not None else 1.0,
        from_ms=from_ms,
        to_ms=to_ms,
        venue=first.venue,
        quote=first.quote,
        timeframe=first.timeframe,
    )


def prepared_order(prepared: PreparedPortfolio, payload: dict) -> list[dict]:
    """Every pack's side-car entry once the whole portfolio resolved."""

    return [
        order_entry(
            pack.index,
            payload["packs"][pack.index],
            {
                "pack_id": pack.pack_id,
                "pack_version": pack.pack_version,
                "pack_sha256": pack.pack_sha256,
                "venue": pack.venue,
                "pair": pack.pair,
                "market": f"{pack.base}/{pack.quote}",
                "timeframe": pack.timeframe,
                "data_manifest_sha256": pack.data_manifest_sha256,
                "bar_count": len(pack.candles),
            },
        )
        for pack in prepared.packs
    ]


def run_id_inputs(prepared: PreparedPortfolio, *, engine_version: str) -> dict:
    """What a portfolio's run id hashes: the ordered packs, their data, capital, costs, window, engine.

    The packs are a list, so their order is part of the id. Each names its
    receipt identity (``pack_sha256``), the sha256 of the dataset bytes it
    read and the market it ran. ``starting_capital`` is the canonical
    decimal text the engine ran with (``canonical_capital``: ``10000.00`` is
    ``10000``), so one value names one run. ``slippage_mult`` is a float, as the single
    run id keeps it, so ``1`` and ``1.0`` name one run.
    """

    return {
        "kind": "research.portfolio",
        "engine_version": engine_version,
        "packs": [
            {
                "pack_sha256": pack.pack_sha256,
                "data_manifest_sha256": pack.data_manifest_sha256,
                "venue": pack.venue,
                "pair": pack.pair,
                "tf": pack.timeframe,
            }
            for pack in prepared.packs
        ],
        "starting_capital": prepared.starting_capital_text,
        "fee_bps": prepared.fee_bps,
        "slippage_bps": prepared.slippage_bps,
        "slippage_mult": prepared.slippage_mult,
        "from_ms": prepared.from_ms,
        "to_ms": prepared.to_ms,
    }


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------


def run_prepared(prepared: PreparedPortfolio) -> tuple[PortfolioResult | None, dict | None]:
    """Run the prepared portfolio through the engine; ``(result, None)`` or ``(None, refusal)``.

    ``slippage_mult`` reaches the engine as ``Decimal(str(float))``, the text
    a single research run's ``Backtester`` builds from the same float, so a
    pack alone prices every fill to the same text. A construction refusal
    keeps the engine's code; the engine's known runtime errors are refused
    with a fixed code: the cash-negative assertion, ``NumericRangeExceeded``
    and ``InvalidOperation`` as ``numeric_out_of_range``, a rule that cannot
    evaluate as ``pack_evaluation_failed``, any other assertion (an engine
    invariant) as ``engine_failed``. Nothing here returns an exception's text.
    """

    try:
        engine = PortfolioBacktester(
            [PortfolioPack(pack=pack.pack, pair=pack.pair, candles=pack.candles) for pack in prepared.packs],
            starting_capital=prepared.starting_capital,
            fee_bps=prepared.fee_bps,
            slippage_bps=prepared.slippage_bps,
            slippage_mult=Decimal(str(prepared.slippage_mult)),
        )
    except PortfolioRefused as exc:
        return None, _refusal(exc.code, run_message(exc.code))
    try:
        return engine.run(), None
    except AssertionError as exc:
        # Only the engine's known cash-negative assertion (quantities past 28 significant digits) is a
        # numeric refusal. Any other assertion is one of the engine's own invariants: a fixed engine code.
        # The text is read to tell them apart, and never returned.
        known = str(exc).startswith(CASH_NEGATIVE_ASSERTION)
        code = CODE_NUMERIC_OUT_OF_RANGE if known else CODE_ENGINE_FAILED
        return None, _refusal(code, run_message(code))
    except ArithmeticError:
        # NumericRangeExceeded (an OverflowError) and decimal.InvalidOperation.
        return None, _refusal(CODE_NUMERIC_OUT_OF_RANGE, run_message(CODE_NUMERIC_OUT_OF_RANGE))
    except ValueError:
        # A pack rule the evaluator cannot compute on this data (for example ``power_mean`` with p = 0).
        return None, _refusal(CODE_PACK_EVALUATION_FAILED, run_message(CODE_PACK_EVALUATION_FAILED))


# Every key of ``PortfolioResult.to_json()`` that holds Decimal text.
_DECIMAL_KEYS: frozenset[str] = frozenset(
    {
        "starting_capital",
        "slippage_mult",
        "final_cash",
        "final_equity",
        "total_return_pct",
        "price",
        "qty",
        "fee",
        "final_qty",
        "fill_price",
        "wanted_notional",
        "available_cash",
        "cost_minimum",
        "cash",
        "equity",
        "positions",
    }
)


def plain_decimal(text: str) -> str:
    """Decimal text as plain fixed-point (``7E-8`` is ``0.00000007``), as research's side-cars write it."""

    return format(Decimal(text), "f")


def _plain_json(value: Any, key: str | None = None) -> Any:
    if isinstance(value, dict):
        return {k: _plain_json(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain_json(item, key) for item in value]
    if key in _DECIMAL_KEYS and isinstance(value, str):
        return plain_decimal(value)
    return value


def result_json(result: PortfolioResult) -> dict:
    """``result.to_json()`` with every Decimal in plain fixed-point text, never exponent form.

    The engine writes ``str(Decimal)``, which can read ``7E-8`` or ``0E-17``;
    research's fills and costs side-cars write ``format(value, "f")``. The
    value is the same exact Decimal either way; only the spelling changes, so
    one pack alone reads, text for text, as its single research run.
    """

    return _plain_json(result.to_json())


def equity_summary(result: PortfolioResult) -> dict:
    """The equity line in brief: its lowest and highest close, each with its bar and time (exact text)."""

    curve = result.equity_curve
    low = min(curve, key=lambda point: point.equity)
    high = max(curve, key=lambda point: point.equity)
    return {
        "low": {"bar": low.bar, "ts_ms": low.ts_ms, "equity": format(low.equity, "f")},
        "high": {"bar": high.bar, "ts_ms": high.ts_ms, "equity": format(high.equity, "f")},
    }


def pack_counts(result: PortfolioResult) -> list[dict]:
    """Each pack's attempts counted in full: the route sends at most ``ROUTE_LIST_CAP`` of each list."""

    counts = []
    for pack in result.packs:
        entries = [attempt for attempt in pack.attempts if attempt.intent == "entry"]
        counts.append(
            {
                "index": pack.index,
                "attempts": len(pack.attempts),
                "entries_filled": sum(1 for attempt in entries if attempt.outcome != INSUFFICIENT_CASH),
                "entries_not_funded": len(pack.refusals),
                "exits": sum(1 for attempt in pack.attempts if attempt.intent == "exit"),
                "stops": sum(1 for attempt in pack.attempts if attempt.intent == "stop"),
                "fills": len(pack.fills),
            }
        )
    return counts


def refusal_count(result: PortfolioResult) -> int:
    return sum(1 for pack in result.packs for refusal in pack.refusals if refusal.code == INSUFFICIENT_CASH)


# ---------------------------------------------------------------------------
# The side-car document
# ---------------------------------------------------------------------------


def _echo_capital(value: Any) -> Any:
    """A request's capital as the side-car echoes it: canonical when it is well-formed, else as sent."""

    if _capital_refusal(value) is None:
        return canonical_capital(value)
    return value


def new_portfolio_document(job_id: str, payload: dict) -> dict:
    """The side-car for a request before it runs: the declared order as asked, nothing resolved.

    A well-formed ``pools_v1`` request adds ``profile`` and ``pool_sizes``
    (each pool's pack count, in order). Its declared order lists every
    pack across pools, and its capital, venue, quote and timeframe stay
    null: each pool has its own, and the study has none.
    """

    packs = payload.get("packs") if isinstance(payload, dict) else None
    entries = packs if isinstance(packs, list) else []
    extras = {}
    if (
        isinstance(payload, dict)
        and payload.get("profile") == POOL_PROFILE
        and portfolio_request_refusal(payload) is None
    ):
        entries = [entry for pool in payload["pools"] for entry in pool["packs"]]
        extras = {"profile": POOL_PROFILE, "pool_sizes": [len(pool["packs"]) for pool in payload["pools"]]}
    return {
        **extras,
        "schema_version": PORTFOLIO_SCHEMA_VERSION,
        "job_id": job_id,
        "basis": PORTFOLIO_BASIS,
        "labels": list(PORTFOLIO_LABELS),
        "status": STATUS_NOT_RUN,
        "code": None,
        "message": None,
        "run_id": None,
        "run_inputs": None,
        "starting_capital": _echo_capital(payload.get("starting_capital")),
        "from_ms": payload.get("from_ms"),
        "to_ms": payload.get("to_ms"),
        "fee_bps": payload.get("fee_bps"),
        "slippage_bps": payload.get("slippage_bps"),
        "slippage_mult": payload.get("slippage_mult"),
        "venue": None,
        "quote": None,
        "timeframe": None,
        "declared_order": [order_entry(index, entry) for index, entry in enumerate(entries)],
        "series": None,
        "result": None,
        "refusal_count": None,
        "pack_counts": None,
        "equity_summary": None,
    }


def prepared_document(job_id: str, payload: dict, prepared: PreparedPortfolio, *, run_id: str, inputs: dict) -> dict:
    """The side-car once every input resolved: costs as the engine ran them, the run id, no result yet."""

    document = new_portfolio_document(job_id, payload)
    document.update(
        {
            "run_id": run_id,
            "run_inputs": inputs,
            "starting_capital": prepared.starting_capital_text,
            "fee_bps": prepared.fee_bps,
            "slippage_bps": prepared.slippage_bps,
            "slippage_mult": prepared.slippage_mult,
            "venue": prepared.venue,
            "quote": prepared.quote,
            "timeframe": prepared.timeframe,
            "declared_order": prepared_order(prepared, payload),
        }
    )
    return document


def scored_document(document: dict, result: PortfolioResult) -> dict:
    """``document`` with the engine's result: exact Decimal text, every refusal kept."""

    return {
        **document,
        "status": STATUS_SCORED,
        "code": None,
        "message": None,
        "result": result_json(result),
        "refusal_count": refusal_count(result),
        "pack_counts": pack_counts(result),
        "equity_summary": equity_summary(result),
    }


def pool_study_inputs(pools: list[dict]) -> dict:
    """What a pooled study's id hashes: every pool's own run inputs in order, and their packs flattened.

    Each pool's inputs name its packs in order, its data, capital, costs,
    window and engine (``run_id_inputs``), so changing any pool, or the
    order of the pools, changes the study id. ``packs`` lists every pack in
    study order, as a single ledger's inputs do, for readers that ask
    whether a study includes a pack.
    """

    return {
        "kind": "research.portfolio",
        "profile": POOL_PROFILE,
        "pools": pools,
        "packs": [pack for inputs in pools for pack in inputs["packs"]],
    }


def pool_study_order(documents: list[dict]) -> list[dict]:
    """Every pool's resolved declared order, in study order and indexed across pools."""

    entries = [entry for document in documents for entry in document["declared_order"]]
    return [{**entry, "index": index} for index, entry in enumerate(entries)]


def scored_ledgers(document: dict) -> list[dict]:
    """The scored ledgers a side-car holds: each pool of a pooled study, else the document itself."""

    if document.get("profile") == POOL_PROFILE:
        return list(document["result"]["pools"])
    return [document]


# A pooled study carries no single ledger's figures: each pool has its own.
_STUDY_NULL_KEYS: tuple[str, ...] = (
    "starting_capital",
    "venue",
    "quote",
    "timeframe",
    "refusal_count",
    "pack_counts",
    "equity_summary",
)


def bound_pools(document: dict, compute_id: Callable[[dict], str]) -> bool:
    """Whether a side-car reads as the runner writes it; a pooled study is checked whole, never one pool alone.

    A side-car without ``profile`` is one ledger, checked as before, unless
    it carries a pooled study's ``pool_sizes``, or ``pools`` in its run
    inputs or its result. A pooled study must list positive ``pool_sizes``
    that cover its declared order (at most ``MAX_POOL_PACKS`` packs) and no
    single ledger's capital, market or figures. Once it has run inputs they
    must be ``pool_study_inputs`` of one input per pool, under its run id.
    Scored, its result holds exactly ``pools``: one scored ledger per pool,
    in order, each this job's, without a profile of its own, under its own
    run id over the inputs the study names, over the study's window, with
    one pack result and one declared-order entry per pack, the entries
    matching the study's in order, and no two pools on one venue, quote and
    timeframe. Each ledger names exactly what its own inputs ran
    (``_ledger_matches_inputs``). Anything else is unreadable, so no reader
    shows a part of the study as the whole, or one pack's result under
    another.
    """

    if "profile" not in document:
        return "pool_sizes" not in document and not any(
            isinstance(value, dict) and "pools" in value
            for value in (document.get("run_inputs"), document.get("result"))
        )
    if document["profile"] != POOL_PROFILE:
        return False
    try:
        return _study_is_whole(document, compute_id)
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, ArithmeticError, RecursionError):
        # ArithmeticError: decimal.InvalidOperation, for amount text that is no number.
        return False


def _study_is_whole(document: dict, compute_id: Callable[[dict], str]) -> bool:
    sizes, order = document["pool_sizes"], document["declared_order"]
    if (
        not isinstance(sizes, list)
        or not 1 <= len(sizes) <= MAX_POOL_PACKS
        or not all(type(size) is int and size >= 1 for size in sizes)
        or not isinstance(order, list)
        or sum(sizes) != len(order)
        or len(order) > MAX_POOL_PACKS
        or any(document[key] is not None for key in _STUDY_NULL_KEYS)
    ):
        return False
    inputs, status, result = document["run_inputs"], document["status"], document["result"]
    if inputs is None:
        return document["run_id"] is None and status != STATUS_SCORED and result is None
    if (
        not isinstance(inputs.get("pools"), list)
        or len(inputs["pools"]) != len(sizes)
        or inputs != pool_study_inputs(inputs["pools"])
        or document["run_id"] != compute_id(inputs)
    ):
        return False
    if status != STATUS_SCORED:
        return result is None
    if not isinstance(result, dict) or set(result) != {"pools"} or not isinstance(result["pools"], list):
        return False
    pools = result["pools"]
    if len(pools) != len(sizes):
        return False
    seen: set[tuple[Any, Any, Any]] = set()
    offset = 0
    for pool, size, pool_inputs in zip(pools, sizes, inputs["pools"]):
        if (
            not isinstance(pool, dict)
            or "profile" in pool
            or "pool_sizes" in pool
            or pool["job_id"] != document["job_id"]
            or pool["status"] != STATUS_SCORED
            or pool["run_inputs"] != pool_inputs
            or pool["run_id"] != compute_id(pool_inputs)
            or pool["from_ms"] != document["from_ms"]
            or pool["to_ms"] != document["to_ms"]
            or pool["result"].get("kind") != RESULT_KIND
            or not isinstance(pool["result"].get("packs"), list)
            or len(pool["result"]["packs"]) != size
            or not isinstance(pool["declared_order"], list)
            or len(pool["declared_order"]) != size
            or not _ledger_matches_inputs(pool, pool_inputs)
        ):
            return False
        for position, entry in enumerate(pool["declared_order"]):
            if order[offset + position] != {**entry, "index": offset + position}:
                return False
        key = (pool["venue"], pool["quote"], pool["timeframe"])
        if key in seen:
            return False
        seen.add(key)
        offset += size
    return True


# What a pool's ledger repeats of the run inputs its id hashes: its capital, costs and window.
_LEDGER_INPUT_KEYS: tuple[str, ...] = (
    "starting_capital",
    "fee_bps",
    "slippage_bps",
    "slippage_mult",
    "from_ms",
    "to_ms",
)


def _ledger_matches_inputs(ledger: dict, inputs: dict) -> bool:
    """Whether one pool's ledger names exactly what its own hashed inputs ran.

    Its capital, costs and window; its result's capital, costs and interval;
    and at each position, its declared-order entry and its pack result name
    the pack bytes, data, venue, pair, market and interval the inputs list
    there, with the ledger's venue, quote and interval. The market is read
    from the hashed venue and pair as the runner read it
    (``market_identity``). So no figure reads under another pack, market,
    capital or cost than the one that produced it.
    """

    packs, order, result = inputs["packs"], ledger["declared_order"], ledger["result"]
    if (
        any(ledger[key] != inputs[key] for key in _LEDGER_INPUT_KEYS)
        or Decimal(result["starting_capital"]) != Decimal(inputs["starting_capital"])
        or result["fee_bps"] != inputs["fee_bps"]
        or result["slippage_bps"] != inputs["slippage_bps"]
        # The engine ran Decimal(str(float)) (``run_prepared``).
        or Decimal(result["slippage_mult"]) != Decimal(str(inputs["slippage_mult"]))
        or result["timeframe"] != ledger["timeframe"]
        or len(packs) != len(order)
    ):
        return False
    for index, (spec, entry, outcome) in enumerate(zip(packs, order, result["packs"])):
        market = market_identity(spec["venue"], spec["pair"])
        if (
            market is None
            or (ledger["venue"], ledger["quote"], ledger["timeframe"]) != (spec["venue"], market[1], spec["tf"])
            or entry["index"] != index
            or any(entry[key] != spec[key] for key in ("pack_sha256", "data_manifest_sha256", "venue", "pair"))
            or (entry["market"], entry["timeframe"]) != ("/".join(market), spec["tf"])
            or (outcome["index"], outcome["pack_sha256"], outcome["pair"]) != (index, spec["pack_sha256"], spec["pair"])
            or (outcome["pack_id"], outcome["pack_version"]) != (entry["pack_id"], entry["pack_version"])
        ):
            return False
    return True


def route_document(document: dict) -> dict:
    """The side-car as ``GET /api/v1/jobs/{id}/portfolio`` serves it; the side-car itself is not changed.

    The result's per-bar ``equity_curve`` is left out (the screen reads
    ``equity_summary``), and each pack's ``attempts``, ``fills`` and
    ``refusals`` are cut to their first ``ROUTE_LIST_CAP`` entries.
    ``pack_counts`` and ``refusal_count`` still count every one, and
    ``list_cap`` names the cut, so nothing reads as fewer than it was. A
    scored pooled study serves each pool cut the same way, in order.
    """

    served = {**document, "list_cap": ROUTE_LIST_CAP}
    result = document.get("result")
    if not isinstance(result, dict):
        return served
    if document.get("profile") == POOL_PROFILE:
        served["result"] = {"pools": [route_document(pool) for pool in result["pools"]]}
        return served
    packs = result.get("packs")
    cut = {key: value for key, value in result.items() if key != "equity_curve"}
    if isinstance(packs, list):
        cut["packs"] = [
            {
                **pack,
                **{
                    key: pack[key][:ROUTE_LIST_CAP]
                    for key in ("attempts", "fills", "refusals")
                    if isinstance(pack.get(key), list)
                },
            }
            if isinstance(pack, dict)
            else pack
            for pack in packs
        ]
    served["result"] = cut
    return served


def finished_document(document: dict, *, status: str, code: str | None, message: str | None) -> dict:
    """``document`` as a job that did not score leaves it: no result, its code and fixed words."""

    return {
        **document,
        "status": status,
        "code": code,
        "message": message,
        "result": None,
        "refusal_count": None,
        "pack_counts": None,
        "equity_summary": None,
    }
