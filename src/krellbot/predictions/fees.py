"""A versioned estimate of Kalshi trading fees.

Paper trading charges these estimates. Provider modes use the fees Kalshi
reports on each fill (:class:`ReportedFee`); the two are separate types and
are never mixed.

**Which schedule applies.** A series has a ``fee_type`` and a
``fee_multiplier``; an event may override both; either may have scheduled
changes. :func:`resolve_fee_schedule` applies them at a given time, and
refuses (:class:`FeeUnavailable`) instead of guessing when the type is not
modelled, an override is malformed, or the time is before what was observed
(a later schedule is never applied to an earlier decision).

**The model fee** for ``count`` contracts at price ``P`` dollars is::

    0.07 × fee_multiplier × share × count × P × (1 − P)

where ``share`` is 1 for a taker, and for a maker 0 (``quadratic``), 0.25
(``quadratic_with_maker_fees``) or 0.5 (``quadratic_with_combo_maker_fees``).
``P × (1 − P)`` is the same for a YES price and its NO complement. ``flat``
fees come from a table this model does not hold, so they are unavailable.

**Rounding** follows Kalshi's fee-rounding page: each fill's trade fee rounds
up to $0.000001; the cash change rounds down to the account's balance
precision ($0.0001 for direct members, $0.01 otherwise); that rounding fee is
carried per order across all fills (taker and maker alike) and rebated in
whole precision steps, capped so no fill's net fee is negative.

**Provenance and limits.** The 0.07 coefficient reproduces Kalshi's own
worked example exactly (1 contract at $0.055 → $0.00363825). The maker shares
come from the series ``fee_type`` definitions and the 2026-08-20 changelog.
The July 7 schedule confirms the general and maker coefficients.
An active market waiver suppresses the trading fee. Cash alignment still
applies. An observation cannot authorize a fill past a known fee change.
See ADR 0505 for the snapshots checked and model boundaries.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Context, Decimal, DivisionByZero, Inexact, InvalidOperation, Overflow, localcontext
from typing import Any, TypeVar

NO_WAIVER_MODEL = "kalshi-fees-2026-11-30"
WAIVER_MODEL = "kalshi-fees-2026-12-13"
FEE_MODEL_VERSION = WAIVER_MODEL

SOURCES = (
    "https://docs.kalshi.com/getting_started/fee_rounding (retrieved 2026-11-30)",
    "https://docs.kalshi.com/api-reference/market/get-series (Series.fee_type, fee_multiplier; OpenAPI 3.38.0)",
    "https://docs.kalshi.com/api-reference/events/get-event-fee-changes (retrieved 2026-11-30)",
    "https://docs.kalshi.com/changelog (2026-08-20: combination maker fee multiplier 0.5)",
    "https://kalshi.com/docs/kalshi-fee-schedule.pdf (2026-07-07 copy checked 2026-12-13)",
    "https://pypi.org/project/kalshi-python-sync/3.40.0/ (Market, Series and EventFeeChange checked 2026-12-13)",
)

QUADRATIC = "quadratic"
QUADRATIC_WITH_MAKER_FEES = "quadratic_with_maker_fees"
QUADRATIC_WITH_COMBO_MAKER_FEES = "quadratic_with_combo_maker_fees"
FLAT = "flat"

TAKER = "taker"
MAKER = "maker"

# These two models share the same quadratic formula and rounding grid.
# Never source an archived coefficient from the current capture default.
_COEFFICIENTS = {NO_WAIVER_MODEL: Decimal("0.07"), WAIVER_MODEL: Decimal("0.07")}
GENERAL_COEFFICIENT = _COEFFICIENTS[FEE_MODEL_VERSION]
_MAKER_SHARE = {
    QUADRATIC: Decimal(0),
    QUADRATIC_WITH_MAKER_FEES: Decimal("0.25"),
    QUADRATIC_WITH_COMBO_MAKER_FEES: Decimal("0.5"),
}
MODELLED_FEE_TYPES = frozenset(_MAKER_SHARE)

FEE_GRANULARITY = Decimal("0.000001")
DIRECT_MEMBER_PRECISION = Decimal("0.0001")
NON_DIRECT_PRECISION = Decimal("0.01")
BALANCE_PRECISIONS = frozenset({DIRECT_MEMBER_PRECISION, NON_DIRECT_PRECISION})

# Fill revenue (price × count) never has more than six places (K7).
_REVENUE_PLACES = 6
_MAX_PLACES = 30
_MAX_INTEGER_DIGITS = 18
_FILL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")

# All arithmetic runs here: anything that would round raises instead.
_EXACT = Context(prec=80, traps=[InvalidOperation, DivisionByZero, Overflow, Inexact])

_F = TypeVar("_F", bound=Callable[..., Any])


def _exact(fn: _F) -> _F:
    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        with localcontext(_EXACT):
            return fn(*args, **kwargs)

    return wrapper  # type: ignore[return-value]


def _decimal(name: str, value: Any) -> Decimal:
    if isinstance(value, float):
        raise TypeError(f"fees: {name} must be decimal.Decimal; got float ({value!r}); do not coerce a float")
    if isinstance(value, bool) or not isinstance(value, Decimal):
        raise TypeError(f"fees: {name} must be decimal.Decimal; got {type(value).__name__}")
    if not value.is_finite():
        raise ValueError(f"fees: {name} must be finite")
    if int(value.as_tuple().exponent) < -_MAX_PLACES:
        raise ValueError(f"fees: {name} has more than {_MAX_PLACES} decimal places")
    if value != 0 and value.adjusted() >= _MAX_INTEGER_DIGITS:
        raise ValueError(f"fees: {name} has more than {_MAX_INTEGER_DIGITS} integer digits")
    return value


def _floor_to(value: Decimal, step: Decimal) -> Decimal:
    remainder = value % step  # carries the sign of value
    if remainder == 0:
        return value
    return value - remainder if value > 0 else value - remainder - step


def _ceil_to(value: Decimal, step: Decimal) -> Decimal:
    remainder = value % step
    if remainder == 0:
        return value
    return value - remainder + step if value > 0 else value - remainder


# ---- the schedule -------------------------------------------------------------------------


@dataclass(frozen=True)
class FeeSchedule:
    """A modelled fee type and its multiplier, as they apply at one time."""

    fee_type: str
    multiplier: Decimal
    waiver_until_ms: int | None = None
    # The next change limits how long this quote can be used. It does not
    # affect the price at this instant. Compare terms() for retained orders.
    valid_until_ms: int | None = field(default=None, compare=False)
    model_version: str = field(default_factory=lambda: FEE_MODEL_VERSION, kw_only=True)

    def current(self, at_ms: int) -> bool:
        return all(t is None or at_ms < t for t in (self.waiver_until_ms, self.valid_until_ms))

    def terms(self) -> dict:
        terms: dict[str, str | int] = {"fee_type": self.fee_type, "multiplier": format(self.multiplier, "f")}
        if self.waiver_until_ms is not None:
            terms["waiver_until_ms"] = self.waiver_until_ms
        if self.valid_until_ms is not None:
            terms["valid_until_ms"] = self.valid_until_ms
        return terms

    @_exact
    def __post_init__(self) -> None:
        if not isinstance(self.model_version, str) or self.model_version not in _COEFFICIENTS:
            raise ValueError("fees: unknown fee model")
        if self.model_version == NO_WAIVER_MODEL and (
            self.waiver_until_ms is not None or self.valid_until_ms is not None
        ):
            raise ValueError("fees: legacy fee model has no deadlines")
        if self.fee_type not in MODELLED_FEE_TYPES:
            raise ValueError(f"fees: fee type {self.fee_type!r} is not modelled")
        if _decimal("fee multiplier", self.multiplier) < 0:
            raise ValueError("fees: fee multiplier cannot be negative")
        for stamp in (self.waiver_until_ms, self.valid_until_ms):
            if stamp is not None and (type(stamp) is not int or not 0 < stamp <= 253402300799999):
                raise ValueError("fees: invalid schedule timestamp")


@dataclass(frozen=True)
class FeeUnavailable:
    """No fee can be estimated; a caller must not trade on a guess."""

    reason: str


@dataclass(frozen=True)
class FeeChange:
    """A scheduled change. For an event, no type and no multiplier clears the override."""

    fee_type: str | None
    multiplier: Decimal | None
    scheduled_ms: int

    def __post_init__(self) -> None:
        if self.fee_type is not None and not isinstance(self.fee_type, str):
            raise TypeError("fees: a scheduled fee type must be text")
        if self.multiplier is not None:
            _decimal("scheduled fee multiplier", self.multiplier)
        if isinstance(self.scheduled_ms, bool) or not isinstance(self.scheduled_ms, int) or self.scheduled_ms < 0:
            raise ValueError("fees: scheduled_ms must be non-negative epoch milliseconds")


def _changes(name: str, changes: Any) -> tuple[FeeChange, ...]:
    if not isinstance(changes, tuple) or not all(isinstance(c, FeeChange) for c in changes):
        raise TypeError(f"fees: {name} changes must be a tuple of FeeChange")
    return changes


@dataclass(frozen=True)
class SeriesFees:
    """A series' fee type and multiplier as observed at ``observed_at_ms``, with its scheduled changes."""

    fee_type: str
    multiplier: Decimal
    observed_at_ms: int
    changes: tuple[FeeChange, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.fee_type, str):
            raise TypeError("fees: series fee type must be text")
        _decimal("series fee multiplier", self.multiplier)
        for change in _changes("series", self.changes):
            if change.fee_type is None or change.multiplier is None:
                raise ValueError("fees: a series fee change names both a type and a multiplier")


@dataclass(frozen=True)
class EventFees:
    """An event's fee override (both ``None``: none) as observed, with its scheduled changes."""

    override_type: str | None
    override_multiplier: Decimal | None
    observed_at_ms: int
    changes: tuple[FeeChange, ...] = ()

    def __post_init__(self) -> None:
        if self.override_type is not None and not isinstance(self.override_type, str):
            raise TypeError("fees: event override type must be text")
        if self.override_multiplier is not None:
            _decimal("event override multiplier", self.override_multiplier)
        _changes("event", self.changes)


def _pending(changes: tuple[FeeChange, ...], observed_at_ms: int, at_ms: int) -> list[FeeChange]:
    # Changes at or before the observation are already in the observed values.
    due = [c for c in changes if observed_at_ms < c.scheduled_ms <= at_ms]
    return sorted(due, key=lambda c: c.scheduled_ms)


def resolve_fee_schedule(
    series: SeriesFees, event: EventFees | None, *, at_ms: int, waiver_until_ms: int | None = None
) -> FeeSchedule | FeeUnavailable:
    """The fee schedule in force at ``at_ms``, or why it cannot be known.

    ``at_ms`` must not be earlier than any observation: values observed later
    may already include changes made after ``at_ms``, so applying them to an
    earlier decision would be look-ahead.
    """
    if isinstance(at_ms, bool) or not isinstance(at_ms, int):
        raise TypeError("fees: at_ms must be epoch milliseconds")
    if at_ms < series.observed_at_ms or (event is not None and at_ms < event.observed_at_ms):
        return FeeUnavailable(reason="fee_history_unknown")

    # The two scopes can change simultaneously. Within a single scope,
    # conflicting terms at the same timestamp have no defined precedence.
    future = []
    for scope in (series, event):
        if scope is None:
            continue
        seen = {}
        for change in scope.changes:
            stamp = change.scheduled_ms
            if seen.setdefault(stamp, change) != change:
                return FeeUnavailable(reason="ambiguous_fee_change")
            if stamp > at_ms:
                future.append(stamp)

    fee_type, multiplier = series.fee_type, series.multiplier
    for change in _pending(series.changes, series.observed_at_ms, at_ms):
        if change.fee_type is not None and change.multiplier is not None:  # SeriesFees guarantees both
            fee_type, multiplier = change.fee_type, change.multiplier

    if event is not None:
        override: tuple[str | None, Decimal | None] = (event.override_type, event.override_multiplier)
        for change in _pending(event.changes, event.observed_at_ms, at_ms):
            override = (change.fee_type, change.multiplier)
        if (override[0] is None) != (override[1] is None):
            return FeeUnavailable(reason="malformed_override")
        if override[0] is not None and override[1] is not None:
            fee_type, multiplier = override[0], override[1]

    if fee_type == FLAT:
        return FeeUnavailable(reason="flat_fee_table_not_modelled")
    if fee_type not in MODELLED_FEE_TYPES:
        return FeeUnavailable(reason="unknown_fee_type")
    if multiplier < 0:
        return FeeUnavailable(reason="malformed_multiplier")
    if waiver_until_ms is not None:
        if type(waiver_until_ms) is not int or not 0 <= waiver_until_ms <= 253402300799999:
            return FeeUnavailable(reason="invalid_waiver")
        if waiver_until_ms <= at_ms:
            waiver_until_ms = None
    return FeeSchedule(fee_type, multiplier, waiver_until_ms, min(future, default=None))


# ---- the model fee ----------------------------------------------------------------------------


def _share(schedule: FeeSchedule, liquidity: str) -> Decimal:
    if liquidity == TAKER:
        return Decimal(1)
    if liquidity == MAKER:
        return _MAKER_SHARE[schedule.fee_type]
    raise ValueError(f"fees: unknown liquidity {liquidity!r}; expected {TAKER!r} or {MAKER!r}")


@_exact
def model_fee(schedule: FeeSchedule, *, price: Decimal, count: Decimal, liquidity: str) -> Decimal:
    """The unrounded fee for ``count`` contracts filled at ``price`` dollars."""
    if not isinstance(schedule, FeeSchedule):
        raise TypeError("fees: a FeeSchedule is required")
    price = _decimal("price", price)
    count = _decimal("count", count)
    if not (Decimal(0) < price < Decimal(1)):
        raise ValueError("fees: price must be strictly between 0 and 1 dollar")
    if count <= 0:
        raise ValueError("fees: count must be positive")
    share = _share(schedule, liquidity)
    if schedule.waiver_until_ms is not None:
        return Decimal(0)
    return _COEFFICIENTS[schedule.model_version] * schedule.multiplier * share * count * price * (Decimal(1) - price)


# ---- rounding one fill ------------------------------------------------------------------------


@dataclass(frozen=True)
class OrderFeeState:
    """One order's rounding accumulator and its account's balance precision."""

    precision: Decimal
    carried: Decimal = Decimal(0)

    def __post_init__(self) -> None:
        if _decimal("balance precision", self.precision) not in BALANCE_PRECISIONS:
            raise ValueError("fees: balance precision must be $0.0001 (direct member) or $0.01")
        if _decimal("carried rounding", self.carried) < 0:
            raise ValueError("fees: carried rounding cannot be negative")


@dataclass(frozen=True)
class FillCharge:
    """What one fill costs: its fee parts, the cash change, and the order's accumulator after it."""

    trade_fee: Decimal
    rounding_fee: Decimal
    rebate: Decimal
    net_fee: Decimal
    cash_change: Decimal
    state_after: OrderFeeState


@_exact
def charge_fill(state: OrderFeeState, *, revenue: Decimal, model_fee: Decimal) -> FillCharge:
    """Apply Kalshi's fee rounding to one fill.

    ``revenue`` is signed: negative for a buy (price × count paid), positive
    for a sell. ``cash_change`` is always ``revenue - net_fee`` and always on
    the balance-precision grid.
    """
    if not isinstance(state, OrderFeeState):
        raise TypeError("fees: an OrderFeeState is required")
    revenue = _decimal("revenue", revenue)
    if int(revenue.as_tuple().exponent) < -_REVENUE_PLACES:
        raise ValueError(f"fees: revenue has more than {_REVENUE_PLACES} decimal places")
    fee = _decimal("model fee", model_fee)
    if fee < 0:
        raise ValueError("fees: model fee cannot be negative")

    trade_fee = _ceil_to(fee, FEE_GRANULARITY)
    gross = revenue - trade_fee
    aligned = _floor_to(gross, state.precision)
    rounding_fee = gross - aligned
    carried = state.carried + rounding_fee
    rebate = _floor_to(min(carried, trade_fee + rounding_fee), state.precision)
    return FillCharge(
        trade_fee=trade_fee,
        rounding_fee=rounding_fee,
        rebate=rebate,
        net_fee=trade_fee + rounding_fee - rebate,
        cash_change=aligned + rebate,
        state_after=OrderFeeState(precision=state.precision, carried=carried - rebate),
    )


# ---- estimates and reported fees ------------------------------------------------------------


@dataclass(frozen=True)
class FeeEstimate:
    """An estimated fill fee, labelled with the model version and schedule it used."""

    model_version: str
    schedule: FeeSchedule
    liquidity: str
    price: Decimal
    count: Decimal
    model_fee: Decimal
    charge: FillCharge


def estimate_fill(
    schedule: FeeSchedule,
    state: OrderFeeState,
    *,
    price: Decimal,
    count: Decimal,
    liquidity: str,
    buy: bool,
) -> FeeEstimate:
    """Estimate one fill's fee and cash change under ``schedule``."""
    if not isinstance(buy, bool):
        raise TypeError("fees: buy must be a boolean")
    fee = model_fee(schedule, price=price, count=count, liquidity=liquidity)
    with localcontext(_EXACT):
        revenue = -(price * count) if buy else price * count
    charge = charge_fill(state, revenue=revenue, model_fee=fee)
    return FeeEstimate(
        model_version=schedule.model_version,
        schedule=schedule,
        liquidity=liquidity,
        price=price,
        count=count,
        model_fee=fee,
        charge=charge,
    )


@dataclass(frozen=True)
class ReportedFee:
    """A fee the provider reported for one of its fills. Never an estimate."""

    amount: Decimal
    provider_fill_id: str

    def __post_init__(self) -> None:
        if _decimal("reported fee", self.amount) < 0:
            raise ValueError("fees: a reported fee cannot be negative")
        if not isinstance(self.provider_fill_id, str) or _FILL_ID.fullmatch(self.provider_fill_id) is None:
            raise ValueError("fees: a reported fee needs the provider's fill id")


# ---- reservations ------------------------------------------------------------------------------


@_exact
def worst_case_order_fee(
    schedule: FeeSchedule,
    *,
    limit_price: Decimal,
    count: Decimal,
    buy: bool,
    max_fills: int,
    precision: Decimal,
) -> Decimal:
    """An upper bound on the total net fee of one order, for reserving cash.

    It holds for any split of ``count`` into at most ``max_fills`` fills, at
    any prices the limit allows (a buy at or below it, a sell at or above),
    taker or maker: the fee at the costliest allowed price, plus, per fill,
    one fee granularity of trade-fee rounding and one precision step of
    rounding fee that may stay carried instead of rebated.
    """
    limit = _decimal("limit price", limit_price)
    if not (Decimal(0) < limit < Decimal(1)):
        raise ValueError("fees: limit price must be strictly between 0 and 1 dollar")
    if isinstance(max_fills, bool) or not isinstance(max_fills, int) or max_fills < 1:
        raise ValueError("fees: max_fills must be a positive integer")
    if not isinstance(buy, bool):
        raise TypeError("fees: buy must be a boolean")
    OrderFeeState(precision=precision)  # validates the precision
    half = Decimal("0.5")
    costliest = min(limit, half) if buy else max(limit, half)
    base = model_fee(schedule, price=costliest, count=count, liquidity=TAKER)
    return _ceil_to(base, FEE_GRANULARITY) + max_fills * (FEE_GRANULARITY + precision)
