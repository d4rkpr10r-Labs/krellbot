"""Event-contract prices, quantities, order direction and books.

An event contract pays a fixed ``payout`` (one US dollar for a standard
Kalshi contract) to holders of the outcome that happens. A person thinks in
*leg prices*: what one YES contract costs, or what one NO contract costs.
Kalshi's V2 order API and its unified book quote everything in the *YES-price
coordinate*: a ``bid`` is YES-ward and an ``ask`` NO-ward, both priced as YES.

This module converts between the two exactly once, at one boundary:

=========================  ===========  =================
Intent                     Book side    YES-coordinate
=========================  ===========  =================
Buy YES at ``p``           ``bid``      ``p``
Sell owned YES at ``p``    ``ask``      ``p``
Buy NO at ``n``            ``ask``      ``payout - n``
Sell owned NO at ``n``     ``bid``      ``payout - n``
=========================  ===========  =================

The book side is a direction, not ownership: buying YES and selling owned NO
are both bids. Whether an order opens or reduces exposure is decided by the
ownership checks of whatever submits it, never by this mapping.

Every amount is a ``decimal.Decimal``. A ``float`` raises ``TypeError``.
Amounts are bounded (at most ``MAX_PLACES`` decimal places and
``MAX_INTEGER_DIGITS`` integer digits), and all arithmetic runs in a private
exact context that raises instead of rounding, so no result depends on the
caller's Decimal context. Provider strings are parsed with
:func:`parse_fixed_point`, which accepts plain decimals only (no exponents,
no NaN, no whitespace). Nothing here does IO, reads a clock, or imports a
venue adapter.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from decimal import Context, Decimal, DivisionByZero, Inexact, InvalidOperation, Overflow, localcontext
from typing import Any, TypeVar

YES = "yes"
NO = "no"
OUTCOMES = frozenset({YES, NO})

BID = "bid"
ASK = "ask"
BOOK_SIDES = frozenset({BID, ASK})

BUY_YES = "buy_yes"
SELL_YES = "sell_yes"
BUY_NO = "buy_no"
SELL_NO = "sell_no"
INTENTS = frozenset({BUY_YES, SELL_YES, BUY_NO, SELL_NO})

UNIT_PAYOUT = Decimal(1)

_SIDE_BY_INTENT = {BUY_YES: BID, SELL_NO: BID, SELL_YES: ASK, BUY_NO: ASK}
_OUTCOME_BY_INTENT = {BUY_YES: YES, SELL_YES: YES, BUY_NO: NO, SELL_NO: NO}
_BUYS = frozenset({BUY_YES, BUY_NO})

# Bounds on every amount. Kalshi prices have at most 6 places and counts 2;
# the bounds leave room while keeping all arithmetic exact.
MAX_PLACES = 12
MAX_INTEGER_DIGITS = 18

# Plain decimals only: optional sign, at most 18 integer digits, a bounded
# fraction. Matched against the whole string, so a trailing newline fails.
# The fraction bound is checked separately so the error names it.
_FIXED_POINT = re.compile(r"-?(?:0|[1-9][0-9]{0,17})(?:\.([0-9]+))?")

# Arithmetic on bounded amounts never needs more than 31 digits. Any result
# that would be rounded, and any invalid operation, raises instead.
_EXACT = Context(prec=50, traps=[InvalidOperation, DivisionByZero, Overflow, Inexact])

_F = TypeVar("_F", bound=Callable[..., Any])


def exact(fn: _F) -> _F:
    """Run ``fn`` in the private exact Decimal context, whatever the caller's is."""

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        with localcontext(_EXACT):
            return fn(*args, **kwargs)

    return wrapper  # type: ignore[return-value]


# ---- exact values -------------------------------------------------------------


def require_decimal(name: str, value: Any) -> Decimal:
    """``value`` as a bounded, finite Decimal, or a ``TypeError``/``ValueError`` naming ``name``."""
    if isinstance(value, float):
        raise TypeError(f"event contract: {name} must be decimal.Decimal; got float ({value!r}); do not coerce a float")
    if isinstance(value, bool) or not isinstance(value, Decimal):
        raise TypeError(f"event contract: {name} must be decimal.Decimal; got {type(value).__name__}")
    if not value.is_finite():
        raise ValueError(f"event contract: {name} must be finite; got {value!r}")
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -MAX_PLACES:
        raise ValueError(f"event contract: {name} has more than {MAX_PLACES} decimal places")
    if value != 0 and value.adjusted() >= MAX_INTEGER_DIGITS:
        raise ValueError(f"event contract: {name} has more than {MAX_INTEGER_DIGITS} integer digits")
    return value


_decimal = require_decimal


def decimal_text(value: Decimal) -> str:
    """Plain fixed-point text for a bounded Decimal; :func:`parse_fixed_point` reads it back."""
    return format(require_decimal("value", value), "f")


def parse_fixed_point(name: str, text: str, *, max_places: int) -> Decimal:
    """Parse a provider fixed-point string such as ``"0.5600"`` exactly.

    Refuses exponents (``1E+999999``), NaN, infinities, whitespace, grouping
    separators and more than ``max_places`` fractional digits. The returned
    Decimal keeps the string's own digits (``"0.5600"`` stays ``0.5600``).
    """
    if not isinstance(text, str):
        raise TypeError(f"event contract: {name} must be a string; got {type(text).__name__}")
    match = _FIXED_POINT.fullmatch(text)
    if match is None:
        raise ValueError(f"event contract: {name} is not a plain decimal string")
    fraction = match.group(1) or ""
    if len(fraction) > max_places:
        raise ValueError(f"event contract: {name} has more than {max_places} decimal places")
    return Decimal(text)


@exact
def complement(price: Decimal, payout: Decimal = UNIT_PAYOUT) -> Decimal:
    """Return ``payout - price``: the other leg's price for the same contract."""
    price = _decimal("price", price)
    payout = _decimal("payout", payout)
    if price < 0 or price > payout:
        raise ValueError(f"event contract: price {price} is outside [0, {payout}]")
    return payout - price


def _require_tradable(name: str, price: Decimal, payout: Decimal) -> Decimal:
    price = _decimal(name, price)
    if not (Decimal(0) < price < payout):
        raise ValueError(f"event contract: {name} {price} must be strictly between 0 and the payout {payout}")
    return price


# ---- intents --------------------------------------------------------------------


def _require_intent(intent: str) -> str:
    if intent not in INTENTS:
        raise ValueError(f"event contract: unknown intent {intent!r}; expected one of {sorted(INTENTS)}")
    return intent


def book_side(intent: str) -> str:
    """The provider book side for ``intent``: ``bid`` (YES-ward) or ``ask``."""
    return _SIDE_BY_INTENT[_require_intent(intent)]


def intent_outcome(intent: str) -> str:
    """The outcome leg an intent trades: ``yes`` or ``no``."""
    return _OUTCOME_BY_INTENT[_require_intent(intent)]


def intent_is_buy(intent: str) -> bool:
    """True for buys; sells only ever reduce an owned position."""
    return _require_intent(intent) in _BUYS


@dataclass(frozen=True)
class BookOrder:
    """An order in the provider's YES-price coordinate."""

    side: str
    yes_price: Decimal

    def __post_init__(self) -> None:
        if self.side not in BOOK_SIDES:
            raise ValueError(f"event contract: unknown book side {self.side!r}")
        _decimal("yes_price", self.yes_price)


@exact
def to_book_order(intent: str, leg_price: Decimal, *, payout: Decimal = UNIT_PAYOUT) -> BookOrder:
    """Map a person's intent at a leg price to a book side and YES price."""
    side = book_side(intent)
    payout = _decimal("payout", payout)
    leg = _require_tradable("price", leg_price, payout)
    yes_price = leg if intent_outcome(intent) == YES else payout - leg
    return BookOrder(side=side, yes_price=yes_price)


@exact
def leg_price(intent: str, yes_price: Decimal, *, payout: Decimal = UNIT_PAYOUT) -> Decimal:
    """Inverse of :func:`to_book_order`: the leg price for a YES-coordinate price."""
    _require_intent(intent)
    payout = _decimal("payout", payout)
    yes_price = _require_tradable("yes_price", yes_price, payout)
    return yes_price if intent_outcome(intent) == YES else payout - yes_price


# ---- price grid -----------------------------------------------------------------


@dataclass(frozen=True)
class PriceBand:
    """One ``price_ranges`` entry: grid points ``start, start+step, …, end``."""

    start: Decimal
    end: Decimal
    step: Decimal

    @exact
    def __post_init__(self) -> None:
        _decimal("band start", self.start)
        _decimal("band end", self.end)
        _decimal("band step", self.step)
        if self.start < 0:
            raise ValueError("event contract: a price band cannot start below 0")
        if self.end <= self.start:
            raise ValueError("event contract: a price band must end after it starts")
        if self.step <= 0:
            raise ValueError("event contract: a price band step must be positive")
        if (self.end - self.start) % self.step != 0:
            raise ValueError("event contract: a price band step must divide the band exactly")

    def _grid_digits(self, value: Decimal) -> Decimal:
        # A grid point has no digits finer than the band's own; show it that way.
        start_exp = int(self.start.as_tuple().exponent)
        step_exp = int(self.step.as_tuple().exponent)
        return value.quantize(Decimal(1).scaleb(min(start_exp, step_exp)))

    @exact
    def floor(self, price: Decimal) -> Decimal | None:
        """The greatest grid point in this band at or below ``price``."""
        if price < self.start:
            return None
        if price >= self.end:
            return self.end
        return self._grid_digits(price - (price - self.start) % self.step)

    @exact
    def ceil(self, price: Decimal) -> Decimal | None:
        """The least grid point in this band at or above ``price``."""
        if price > self.end:
            return None
        if price <= self.start:
            return self.start
        remainder = (price - self.start) % self.step
        return self._grid_digits(price if remainder == 0 else price - remainder + self.step)


@dataclass(frozen=True)
class PriceCheck:
    """Whether a YES-coordinate price is tradable, and its grid neighbours."""

    ok: bool
    code: str | None = None
    lower: Decimal | None = None
    upper: Decimal | None = None


@dataclass(frozen=True)
class PriceGrid:
    """The valid YES-coordinate prices of one market.

    Built from the provider's declared bands (Kalshi ``price_ranges``). Grid
    points at exactly ``0`` or ``payout`` exist on the grid but are not
    tradable prices. Bands must be ordered and may touch but not overlap.
    """

    bands: tuple[PriceBand, ...]
    payout: Decimal = UNIT_PAYOUT

    @exact
    def __post_init__(self) -> None:
        payout = _decimal("payout", self.payout)
        if payout <= 0:
            raise ValueError("event contract: payout must be positive")
        if not isinstance(self.bands, tuple) or not self.bands:
            raise ValueError("event contract: a price grid needs at least one band")
        previous_end: Decimal | None = None
        for band in self.bands:
            if not isinstance(band, PriceBand):
                raise TypeError("event contract: price grid bands must be PriceBand")
            if band.end > payout:
                raise ValueError("event contract: a price band extends beyond the payout")
            if previous_end is not None and band.start < previous_end:
                raise ValueError("event contract: price bands must be ordered and must not overlap")
            previous_end = band.end

    @exact
    def _on_grid(self, price: Decimal) -> bool:
        return any(band.start <= price <= band.end and (price - band.start) % band.step == 0 for band in self.bands)

    def _tradable(self, price: Decimal) -> bool:
        return Decimal(0) < price < self.payout

    @exact
    def floor(self, price: Decimal) -> Decimal | None:
        """The greatest tradable grid price at or below ``price``, if any."""
        price = _decimal("price", price)
        best: Decimal | None = None
        for band in self.bands:
            candidate = band.floor(price)
            if candidate is not None and candidate >= self.payout:
                candidate = candidate - band.step
            if candidate is None or not self._tradable(candidate) or candidate < band.start:
                continue
            if best is None or candidate > best:
                best = candidate
        return best

    @exact
    def ceil(self, price: Decimal) -> Decimal | None:
        """The least tradable grid price at or above ``price``, if any."""
        price = _decimal("price", price)
        best: Decimal | None = None
        for band in self.bands:
            candidate = band.ceil(price)
            if candidate is not None and candidate <= 0:
                candidate = candidate + band.step
            if candidate is None or not self._tradable(candidate) or candidate > band.end:
                continue
            if best is None or candidate < best:
                best = candidate
        return best

    @exact
    def check(self, price: Decimal) -> PriceCheck:
        """Tradable on this grid? Otherwise why, and the nearest tradable prices."""
        price = _decimal("price", price)
        if not self._tradable(price):
            return PriceCheck(ok=False, code="not_tradable", lower=self.floor(price), upper=self.ceil(price))
        if self._on_grid(price):
            return PriceCheck(ok=True)
        return PriceCheck(ok=False, code="off_grid", lower=self.floor(price), upper=self.ceil(price))


@dataclass(frozen=True)
class PriceRefusal:
    """A limit price that cannot be sent as given.

    ``suggested_leg_price`` is the nearest leg price that never worsens the
    person's limit (pays no more, or receives no less), or ``None``.
    """

    code: str
    intent: str
    leg_price: Decimal
    suggested_leg_price: Decimal | None


@exact
def limit_order(
    intent: str,
    leg_price: Decimal,
    grid: PriceGrid,
    *,
    snap: bool = False,
) -> BookOrder | PriceRefusal:
    """A grid-checked limit order for ``intent`` at ``leg_price``.

    An off-grid price is refused with a conservative suggestion unless
    ``snap`` is true, in which case it moves to that suggestion. Bids snap
    down and asks snap up in the YES coordinate, so the person never pays
    more or receives less than they asked. Nothing is ever rounded toward a
    worse price.
    """
    order = to_book_order(intent, leg_price, payout=grid.payout)
    if grid.check(order.yes_price).ok:
        return order
    snapped = grid.floor(order.yes_price) if order.side == BID else grid.ceil(order.yes_price)
    if snapped is None:
        return PriceRefusal(code="no_conservative_price", intent=intent, leg_price=leg_price, suggested_leg_price=None)
    suggestion = snapped if intent_outcome(intent) == YES else grid.payout - snapped
    if not snap:
        return PriceRefusal(code="off_grid", intent=intent, leg_price=leg_price, suggested_leg_price=suggestion)
    return BookOrder(side=order.side, yes_price=snapped)


# ---- quantities -----------------------------------------------------------------


@dataclass(frozen=True)
class QuantityRule:
    """Contract-count granularity. Kalshi counts in hundredths of a contract."""

    step: Decimal = Decimal("0.01")
    minimum: Decimal = Decimal("0.01")

    @exact
    def __post_init__(self) -> None:
        if _decimal("quantity step", self.step) <= 0:
            raise ValueError("event contract: quantity step must be positive")
        if _decimal("quantity minimum", self.minimum) <= 0:
            raise ValueError("event contract: quantity minimum must be positive")

    @exact
    def check(self, qty: Decimal) -> str | None:
        """``None`` when ``qty`` is valid, else ``not_positive``, ``off_step`` or ``below_minimum``."""
        qty = _decimal("quantity", qty)
        if qty <= 0:
            return "not_positive"
        if qty % self.step != 0:
            return "off_step"
        if qty < self.minimum:
            return "below_minimum"
        return None

    @exact
    def floor(self, qty: Decimal) -> Decimal:
        """Round down to the step. Never rounds a quantity up."""
        qty = _decimal("quantity", qty)
        if qty <= 0:
            return Decimal(0)
        return qty - qty % self.step


# ---- books ------------------------------------------------------------------------


@dataclass(frozen=True)
class Level:
    """One price level: a price in a stated coordinate and its contract count."""

    price: Decimal
    qty: Decimal

    def __post_init__(self) -> None:
        _decimal("level price", self.price)
        if _decimal("level quantity", self.qty) <= 0:
            raise ValueError("event contract: a book level must hold a positive quantity")


def _levels(name: str, rows: Iterable[tuple[Decimal, Decimal]], payout: Decimal) -> list[Level]:
    levels: list[Level] = []
    seen: set[Decimal] = set()
    for row in rows:
        price, qty = row
        level = Level(price=price, qty=qty)
        if not (Decimal(0) < level.price < payout):
            raise ValueError(f"event contract: {name} level {level.price} is outside (0, {payout})")
        if level.price in seen:
            raise ValueError(f"event contract: {name} lists price {level.price} twice")
        seen.add(level.price)
        levels.append(level)
    return levels


@dataclass(frozen=True)
class EventContractBook:
    """An order book in the YES-price coordinate.

    ``bids`` are YES-ward interest, best (highest) first. ``asks`` are
    NO-ward interest expressed as YES prices, best (lowest) first. Build one
    with :meth:`from_leg_bids` (Kalshi REST ``orderbook_fp``: each leg's bids
    in its own leg price) or :meth:`from_yes_coordinate` (a unified YES-price
    stream). Both produce the same value for the same market state.

    There is deliberately no midpoint: fills come from executable levels.
    An empty book says nothing about whether a market is open or closed.
    """

    bids: tuple[Level, ...]
    asks: tuple[Level, ...]
    payout: Decimal = UNIT_PAYOUT

    @exact
    def __post_init__(self) -> None:
        payout = _decimal("payout", self.payout)
        for name, side in (("bids", self.bids), ("asks", self.asks)):
            if not isinstance(side, tuple):
                raise TypeError(f"event contract: book {name} must be a tuple of Level")
            for level in side:
                if not isinstance(level, Level):
                    raise TypeError(f"event contract: book {name} must hold Level values")
                if not (Decimal(0) < level.price < payout):
                    raise ValueError(f"event contract: book {name} level {level.price} is outside (0, {payout})")
        if any(a.price <= b.price for a, b in zip(self.bids, self.bids[1:])):
            raise ValueError("event contract: bids must be strictly descending")
        if any(b.price <= a.price for a, b in zip(self.asks, self.asks[1:])):
            raise ValueError("event contract: asks must be strictly ascending")

    @classmethod
    @exact
    def from_leg_bids(
        cls,
        yes_bids: Iterable[tuple[Decimal, Decimal]],
        no_bids: Iterable[tuple[Decimal, Decimal]],
        *,
        payout: Decimal = UNIT_PAYOUT,
    ) -> EventContractBook:
        """From YES bids at YES prices and NO bids at NO prices.

        A NO bid at ``n`` is NO-ward interest at YES price ``payout - n``,
        i.e. a YES ask. This is the one place that complement is taken.
        """
        payout = _decimal("payout", payout)
        bids = _levels("YES bid", yes_bids, payout)
        no_levels = _levels("NO bid", no_bids, payout)
        asks = [Level(price=payout - lvl.price, qty=lvl.qty) for lvl in no_levels]
        return cls(
            bids=tuple(sorted(bids, key=lambda lvl: lvl.price, reverse=True)),
            asks=tuple(sorted(asks, key=lambda lvl: lvl.price)),
            payout=payout,
        )

    @classmethod
    @exact
    def from_yes_coordinate(
        cls,
        *,
        bids: Iterable[tuple[Decimal, Decimal]],
        asks: Iterable[tuple[Decimal, Decimal]],
        payout: Decimal = UNIT_PAYOUT,
    ) -> EventContractBook:
        """From bids and asks already in the YES-price coordinate."""
        payout = _decimal("payout", payout)
        bid_levels = _levels("YES-coordinate bid", bids, payout)
        ask_levels = _levels("YES-coordinate ask", asks, payout)
        return cls(
            bids=tuple(sorted(bid_levels, key=lambda lvl: lvl.price, reverse=True)),
            asks=tuple(sorted(ask_levels, key=lambda lvl: lvl.price)),
            payout=payout,
        )

    @property
    def is_empty(self) -> bool:
        return not self.bids and not self.asks

    @property
    def crossed(self) -> bool:
        """True when the best bid meets or crosses the best ask (locked or crossed)."""
        return bool(self.bids and self.asks and self.bids[0].price >= self.asks[0].price)

    @exact
    def leg_bids(self) -> tuple[list[tuple[Decimal, Decimal]], list[tuple[Decimal, Decimal]]]:
        """Back to the REST shape: (YES bids at YES prices, NO bids at NO prices)."""
        yes_bids = [(lvl.price, lvl.qty) for lvl in self.bids]
        no_bids = [(self.payout - lvl.price, lvl.qty) for lvl in self.asks]
        return yes_bids, no_bids

    @exact
    def executable(self, intent: str) -> tuple[Level, ...]:
        """Levels an order with ``intent`` would trade against, best first, in its leg price.

        Buying YES takes asks; selling owned YES hits bids. Buying NO trades
        against YES bids (NO costs ``payout - bid``); selling owned NO trades
        against YES asks (it receives ``payout - ask``).
        """
        _require_intent(intent)
        if intent == BUY_YES:
            return self.asks
        if intent == SELL_YES:
            return self.bids
        if intent == BUY_NO:
            return tuple(Level(price=self.payout - lvl.price, qty=lvl.qty) for lvl in self.bids)
        return tuple(Level(price=self.payout - lvl.price, qty=lvl.qty) for lvl in self.asks)

    def best(self, intent: str) -> Level | None:
        """The best executable level for ``intent``, or ``None`` when that side is empty."""
        levels = self.executable(intent)
        return levels[0] if levels else None
