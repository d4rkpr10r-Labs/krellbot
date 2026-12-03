"""Kalshi fee estimates: which schedule applies, the model fee, and rounding.

Paper charges these estimates, so they pin Kalshi's documented rounding
exactly (each fill's trade fee rounds up to $0.000001, the cash change rounds
down to the account's precision, and rounding overpayment is accumulated per
order and rebated) and refuse to price a fee type they do not model.
"""

from __future__ import annotations

import itertools
from decimal import Context, Decimal, localcontext

import pytest

from krellbot.predictions import fees
from krellbot.predictions.fees import (
    DIRECT_MEMBER_PRECISION,
    FEE_MODEL_VERSION,
    FLAT,
    MAKER,
    NON_DIRECT_PRECISION,
    QUADRATIC,
    QUADRATIC_WITH_COMBO_MAKER_FEES,
    QUADRATIC_WITH_MAKER_FEES,
    TAKER,
    EventFees,
    FeeChange,
    FeeEstimate,
    FeeSchedule,
    FeeUnavailable,
    OrderFeeState,
    ReportedFee,
    SeriesFees,
    charge_fill,
    estimate_fill,
    model_fee,
    resolve_fee_schedule,
    worst_case_order_fee,
)

D = Decimal
T0 = 1_764_532_800_000
HOUR = 3_600_000

STANDARD = FeeSchedule(fee_type=QUADRATIC, multiplier=D("1"))
WITH_MAKER = FeeSchedule(fee_type=QUADRATIC_WITH_MAKER_FEES, multiplier=D("1"))
COMBO_MAKER = FeeSchedule(fee_type=QUADRATIC_WITH_COMBO_MAKER_FEES, multiplier=D("1"))


# ---- the model fee --------------------------------------------------------------------


def test_kalshi_worked_example_model_fee():
    # docs.kalshi.com fee rounding: 1 contract at $0.055 → model fee $0.00363825.
    assert model_fee(STANDARD, price=D("0.055"), count=D("1"), liquidity=TAKER) == D("0.00363825")


def test_the_fee_is_the_same_for_a_yes_price_and_its_no_complement():
    assert model_fee(STANDARD, price=D("0.37"), count=D("10"), liquidity=TAKER) == model_fee(
        STANDARD, price=D("0.63"), count=D("10"), liquidity=TAKER
    )


@pytest.mark.parametrize(
    ("schedule", "maker_share"),
    [(STANDARD, D("0")), (WITH_MAKER, D("0.25")), (COMBO_MAKER, D("0.5"))],
)
def test_maker_fees_follow_the_fee_type(schedule, maker_share):
    taker = model_fee(schedule, price=D("0.40"), count=D("3"), liquidity=TAKER)
    maker = model_fee(schedule, price=D("0.40"), count=D("3"), liquidity=MAKER)
    assert taker == D("0.07") * D("3") * D("0.40") * D("0.60")
    assert maker == taker * maker_share


def test_the_fee_multiplier_scales_the_fee():
    half = FeeSchedule(fee_type=QUADRATIC, multiplier=D("0.5"))
    full = model_fee(STANDARD, price=D("0.5"), count=D("2"), liquidity=TAKER)
    assert model_fee(half, price=D("0.5"), count=D("2"), liquidity=TAKER) == full / 2


@pytest.mark.parametrize("fee_type", [FLAT, "quadratic_v2", ""])
def test_unmodelled_fee_types_cannot_be_scheduled(fee_type):
    with pytest.raises(ValueError, match="fee type"):
        FeeSchedule(fee_type=fee_type, multiplier=D("1"))


def test_floats_and_unknown_liquidity_are_refused():
    with pytest.raises(TypeError, match="float"):
        model_fee(STANDARD, price=0.5, count=D("1"), liquidity=TAKER)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="liquidity"):
        model_fee(STANDARD, price=D("0.5"), count=D("1"), liquidity="both")
    with pytest.raises(ValueError, match="price"):
        model_fee(STANDARD, price=D("1"), count=D("1"), liquidity=TAKER)
    with pytest.raises(ValueError, match="count"):
        model_fee(STANDARD, price=D("0.5"), count=D("0"), liquidity=TAKER)


# ---- rounding one fill ----------------------------------------------------------------------


def test_kalshi_worked_example_fill_for_a_non_direct_member():
    charge = charge_fill(
        OrderFeeState(precision=NON_DIRECT_PRECISION),
        revenue=D("-0.055000"),
        model_fee=D("0.00363825"),
    )
    assert charge.trade_fee == D("0.003639")
    assert charge.rounding_fee == D("0.001361")
    assert charge.rebate == D("0")
    assert charge.net_fee == D("0.005")
    assert charge.cash_change == D("-0.06")
    assert charge.state_after.carried == D("0.001361")


def test_a_direct_member_aligns_to_a_hundredth_of_a_cent():
    charge = charge_fill(
        OrderFeeState(precision=DIRECT_MEMBER_PRECISION),
        revenue=D("-0.055000"),
        model_fee=D("0.00363825"),
    )
    assert charge.cash_change == D("-0.0587")
    assert charge.rounding_fee == D("0.000061")
    assert charge.net_fee == D("0.003700")


def test_rounding_overpayment_is_carried_and_rebated_across_an_orders_fills():
    # Kalshi's accumulator table: three fills each add $0.004 of rounding.
    state = OrderFeeState(precision=NON_DIRECT_PRECISION)
    rows = []
    for _ in range(3):
        charge = charge_fill(state, revenue=D("-1.000000"), model_fee=D("0.006"))
        assert charge.rounding_fee == D("0.004")
        rows.append((charge.rebate, charge.state_after.carried))
        state = charge.state_after
    assert rows == [(D("0"), D("0.004")), (D("0"), D("0.008")), (D("0.01"), D("0.002"))]


def test_a_rebate_never_makes_a_fills_net_fee_negative():
    state = OrderFeeState(precision=NON_DIRECT_PRECISION, carried=D("0.05"))
    charge = charge_fill(state, revenue=D("-0.010000"), model_fee=D("0.000693"))
    assert charge.net_fee >= 0
    assert charge.rebate <= charge.trade_fee + charge.rounding_fee
    assert charge.rebate % NON_DIRECT_PRECISION == 0


def test_a_sell_receives_its_revenue_less_fees_rounded_down():
    charge = charge_fill(
        OrderFeeState(precision=NON_DIRECT_PRECISION),
        revenue=D("0.370000"),
        model_fee=model_fee(STANDARD, price=D("0.37"), count=D("1"), liquidity=TAKER),
    )
    # 0.07 × 0.37 × 0.63 = 0.016317 → trade fee 0.016317; 0.353683 → 0.35.
    assert charge.trade_fee == D("0.016317")
    assert charge.cash_change == D("0.35")
    assert charge.cash_change + charge.net_fee == D("0.37")


def test_every_fill_reconciles_revenue_fee_and_cash():
    state = OrderFeeState(precision=NON_DIRECT_PRECISION)
    for price, count in [(D("0.37"), D("1.5")), (D("0.38"), D("0.25")), (D("0.4"), D("7"))]:
        charge = charge_fill(
            state,
            revenue=-(price * count),
            model_fee=model_fee(STANDARD, price=price, count=count, liquidity=TAKER),
        )
        assert charge.cash_change == -(price * count) - charge.net_fee
        assert charge.cash_change % NON_DIRECT_PRECISION == 0
        state = charge.state_after


def test_revenue_finer_than_a_millionth_is_refused():
    with pytest.raises(ValueError, match="revenue"):
        charge_fill(OrderFeeState(precision=NON_DIRECT_PRECISION), revenue=D("-0.0000001"), model_fee=D("0"))


@pytest.mark.parametrize("precision", [D("0.001"), D("0"), D("-0.01")])
def test_only_documented_balance_precisions_are_accepted(precision):
    with pytest.raises(ValueError, match="precision"):
        OrderFeeState(precision=precision)


def test_results_do_not_depend_on_the_callers_decimal_context():
    with localcontext(Context(prec=3)):
        assert model_fee(STANDARD, price=D("0.055"), count=D("1"), liquidity=TAKER) == D("0.00363825")
        charge = charge_fill(
            OrderFeeState(precision=NON_DIRECT_PRECISION), revenue=D("-0.055000"), model_fee=D("0.00363825")
        )
        assert charge.trade_fee == D("0.003639")


# ---- estimates are labelled, and kept apart from reported fees -------------------------------


def test_an_estimate_names_its_model_version_and_schedule():
    estimate = estimate_fill(
        STANDARD,
        OrderFeeState(precision=NON_DIRECT_PRECISION),
        price=D("0.055"),
        count=D("1"),
        liquidity=TAKER,
        buy=True,
    )
    assert isinstance(estimate, FeeEstimate)
    assert estimate.model_version == FEE_MODEL_VERSION
    assert estimate.schedule == STANDARD
    assert estimate.charge.net_fee == D("0.005")
    assert estimate.charge.cash_change == D("-0.06")


def test_a_reported_fee_is_not_an_estimate():
    reported = ReportedFee(amount=D("0.005"), provider_fill_id="f-1")
    assert not isinstance(reported, FeeEstimate)
    assert not hasattr(reported, "model_version")
    with pytest.raises(ValueError, match="fill id"):
        ReportedFee(amount=D("0.005"), provider_fill_id="")


def test_model_version_and_sources_are_published():
    assert FEE_MODEL_VERSION.startswith("kalshi-fees-")
    assert any("fee_rounding" in source for source in fees.SOURCES)


# ---- which schedule applies ------------------------------------------------------------------


def _series(**overrides) -> SeriesFees:
    fields = {"fee_type": QUADRATIC, "multiplier": D("1"), "observed_at_ms": T0, "changes": ()}
    fields.update(overrides)
    return SeriesFees(**fields)


def test_the_series_schedule_applies_without_an_event_override():
    assert resolve_fee_schedule(_series(), None, at_ms=T0) == STANDARD


def test_an_event_override_takes_precedence():
    event = EventFees(
        override_type=QUADRATIC_WITH_MAKER_FEES, override_multiplier=D("0.5"), observed_at_ms=T0, changes=()
    )
    assert resolve_fee_schedule(_series(), event, at_ms=T0) == FeeSchedule(
        fee_type=QUADRATIC_WITH_MAKER_FEES, multiplier=D("0.5")
    )


def test_a_scheduled_change_applies_from_its_time_and_never_before():
    change = FeeChange(fee_type=QUADRATIC_WITH_MAKER_FEES, multiplier=D("2"), scheduled_ms=T0 + HOUR)
    series = _series(changes=(change,))
    assert resolve_fee_schedule(series, None, at_ms=T0 + HOUR - 1) == STANDARD
    assert resolve_fee_schedule(series, None, at_ms=T0 + HOUR) == FeeSchedule(
        fee_type=QUADRATIC_WITH_MAKER_FEES, multiplier=D("2")
    )


def test_scheduled_changes_apply_in_time_order_whatever_order_they_arrive_in():
    later = FeeChange(fee_type=QUADRATIC, multiplier=D("3"), scheduled_ms=T0 + 2 * HOUR)
    sooner = FeeChange(fee_type=QUADRATIC, multiplier=D("2"), scheduled_ms=T0 + HOUR)
    series = _series(changes=(later, sooner))
    assert resolve_fee_schedule(series, None, at_ms=T0 + 3 * HOUR).multiplier == D("3")


def test_an_event_change_with_no_values_clears_the_override():
    clear = FeeChange(fee_type=None, multiplier=None, scheduled_ms=T0 + HOUR)
    event = EventFees(
        override_type=QUADRATIC_WITH_MAKER_FEES, override_multiplier=D("0.5"), observed_at_ms=T0, changes=(clear,)
    )
    assert resolve_fee_schedule(_series(), event, at_ms=T0 + HOUR) == STANDARD


@pytest.mark.parametrize(
    ("series", "event", "at_ms", "reason"),
    [
        (_series(fee_type=FLAT), None, T0, "flat_fee_table_not_modelled"),
        (_series(fee_type="quadratic_v2"), None, T0, "unknown_fee_type"),
        (
            _series(),
            EventFees(override_type=QUADRATIC, override_multiplier=None, observed_at_ms=T0, changes=()),
            T0,
            "malformed_override",
        ),
        (_series(), None, T0 - 1, "fee_history_unknown"),
        (
            _series(),
            EventFees(override_type=None, override_multiplier=None, observed_at_ms=T0 + HOUR, changes=()),
            T0,
            "fee_history_unknown",
        ),
    ],
)
def test_a_schedule_that_cannot_be_known_is_unavailable_never_guessed(series, event, at_ms, reason):
    assert resolve_fee_schedule(series, event, at_ms=at_ms) == FeeUnavailable(reason=reason)


def test_a_change_to_an_unmodelled_type_makes_the_fee_unavailable_from_then_on():
    change = FeeChange(fee_type=FLAT, multiplier=D("1"), scheduled_ms=T0 + HOUR)
    series = _series(changes=(change,))
    assert resolve_fee_schedule(series, None, at_ms=T0) == STANDARD
    assert resolve_fee_schedule(series, None, at_ms=T0 + HOUR) == FeeUnavailable(reason="flat_fee_table_not_modelled")


# ---- the worst case for a reservation ----------------------------------------------------------


@pytest.mark.parametrize(("limit", "buy"), [(D("0.30"), True), (D("0.60"), True), (D("0.70"), False)])
@pytest.mark.parametrize("precision", [NON_DIRECT_PRECISION, DIRECT_MEMBER_PRECISION])
def test_worst_case_fee_bounds_any_split_of_the_order_into_fills(limit, buy, precision):
    count = D("3")
    max_fills = 3
    bound = worst_case_order_fee(
        WITH_MAKER, limit_price=limit, count=count, buy=buy, max_fills=max_fills, precision=precision
    )
    # Fill prices a buy could get at or below its limit, or a sell at or above.
    prices = [p for p in (D("0.01"), D("0.25"), D("0.5"), limit, D("0.99")) if (p <= limit if buy else p >= limit)]
    splits = [(D("3"),), (D("1"), D("2")), (D("1"), D("1"), D("1")), (D("0.01"), D("0.01"), D("2.98"))]
    for split in splits:
        for fill_prices in itertools.product(prices, repeat=len(split)):
            for liquidity in (TAKER, MAKER):
                state = OrderFeeState(precision=precision)
                total = D(0)
                for qty, price in zip(split, fill_prices):
                    sign = -1 if buy else 1
                    charge = charge_fill(
                        state,
                        revenue=sign * price * qty,
                        model_fee=model_fee(WITH_MAKER, price=price, count=qty, liquidity=liquidity),
                    )
                    total += charge.net_fee
                    state = charge.state_after
                assert total <= bound, (split, fill_prices, liquidity)
