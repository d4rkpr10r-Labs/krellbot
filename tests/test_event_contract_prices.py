"""Event-contract prices: grid, quantity, order direction and books.

These pin the coordinate rules a prediction-market integration depends on:
a user's YES or NO leg price, the provider's YES-price book coordinate, and
the executable quote for each intent. Every price is an exact Decimal.
"""

from __future__ import annotations

from decimal import Context, Decimal, localcontext

import pytest

from krellbot.domain import event_prices as ep
from krellbot.domain.event_prices import (
    ASK,
    BID,
    BUY_NO,
    BUY_YES,
    SELL_NO,
    SELL_YES,
    BookOrder,
    EventContractBook,
    Level,
    PriceBand,
    PriceGrid,
    PriceRefusal,
    QuantityRule,
    limit_order,
    parse_fixed_point,
    to_book_order,
)

D = Decimal

CENT_GRID = PriceGrid((PriceBand(D("0.0000"), D("1.0000"), D("0.0100")),))
# A tapered grid: tenth-of-a-cent near the extremes, cents in the middle.
TAPERED_GRID = PriceGrid(
    (
        PriceBand(D("0.0000"), D("0.1000"), D("0.0010")),
        PriceBand(D("0.1000"), D("0.9000"), D("0.0100")),
        PriceBand(D("0.9000"), D("1.0000"), D("0.0010")),
    )
)


# ---- the four intents in the YES-price coordinate ---------------------------


@pytest.mark.parametrize(
    ("intent", "leg_price", "side", "yes_price"),
    [
        (BUY_YES, "0.37", BID, "0.37"),
        (SELL_YES, "0.36", ASK, "0.36"),
        (BUY_NO, "0.64", ASK, "0.36"),
        (SELL_NO, "0.63", BID, "0.37"),
    ],
)
def test_each_intent_maps_to_one_book_side_and_yes_price(intent, leg_price, side, yes_price):
    order = to_book_order(intent, D(leg_price))
    assert order == BookOrder(side=side, yes_price=D(yes_price))
    # And back to the user's leg price, exactly once.
    assert ep.leg_price(intent, order.yes_price) == D(leg_price)


def test_no_leg_conversion_is_never_applied_twice():
    order = to_book_order(BUY_NO, D("0.64"))
    # The book coordinate is already normalized; converting the YES price
    # as if it were a leg price again would flip it back to 0.64.
    assert order.yes_price == D("0.36")
    assert ep.leg_price(BUY_NO, order.yes_price) == D("0.64")
    assert ep.leg_price(BUY_YES, order.yes_price) == D("0.36")


def test_direction_is_not_ownership_buy_yes_and_sell_no_share_a_side():
    # Kalshi's book_side is a directional bit: bid is YES-ward, ask NO-ward.
    # Selling owned NO and buying YES are both bids; whether an order opens
    # or reduces exposure is an ownership question, not a mapping question.
    assert ep.book_side(BUY_YES) == ep.book_side(SELL_NO) == BID
    assert ep.book_side(SELL_YES) == ep.book_side(BUY_NO) == ASK
    assert ep.intent_outcome(SELL_NO) == "no"
    assert ep.intent_is_buy(SELL_NO) is False


def test_unknown_intent_is_refused():
    with pytest.raises(ValueError, match="intent"):
        to_book_order("buy_maybe", D("0.5"))


@pytest.mark.parametrize("price", ["0", "1", "-0.01", "1.01"])
def test_leg_price_must_be_strictly_inside_the_payout(price):
    with pytest.raises(ValueError, match="price"):
        to_book_order(BUY_YES, D(price))


def test_floats_are_refused_everywhere_money_enters():
    with pytest.raises(TypeError, match="float"):
        to_book_order(BUY_YES, 0.37)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="float"):
        Level(price=0.37, qty=D("1"))  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="float"):
        QuantityRule().check(1.5)  # type: ignore[arg-type]


# ---- provider fixed-point strings ------------------------------------------


@pytest.mark.parametrize(
    ("text", "places", "expected"),
    [("0.5600", 6, "0.5600"), ("0.123456", 6, "0.123456"), ("10.00", 2, "10.00"), ("10", 2, "10")],
)
def test_fixed_point_strings_parse_exactly(text, places, expected):
    value = parse_fixed_point("price", text, max_places=places)
    assert value == D(expected)
    assert str(value) == expected


@pytest.mark.parametrize(
    "text", ["1E+999999", "NaN", "Infinity", "0x10", " 0.5", "0.56\n", "0.1234567", "", "1,000.00", "--1"]
)
def test_fixed_point_parser_refuses_anything_but_plain_decimals(text):
    with pytest.raises(ValueError, match="price"):
        parse_fixed_point("price", text, max_places=6)


def test_fixed_point_parser_refuses_non_strings():
    with pytest.raises(TypeError):
        parse_fixed_point("price", 0.5, max_places=6)  # type: ignore[arg-type]


# ---- the price grid ----------------------------------------------------------


def test_on_grid_prices_inside_the_payout_are_tradable():
    assert CENT_GRID.check(D("0.37")).ok
    assert CENT_GRID.check(D("0.01")).ok
    assert CENT_GRID.check(D("0.99")).ok


@pytest.mark.parametrize("price", ["0.0000", "1.0000"])
def test_grid_endpoints_at_zero_and_the_payout_are_not_tradable(price):
    result = CENT_GRID.check(D(price))
    assert not result.ok
    assert result.code == "not_tradable"


def test_off_grid_price_reports_its_neighbours():
    result = CENT_GRID.check(D("0.375"))
    assert not result.ok
    assert result.code == "off_grid"
    assert (result.lower, result.upper) == (D("0.37"), D("0.38"))


def test_tapered_grid_allows_subcent_prices_only_where_declared():
    assert TAPERED_GRID.check(D("0.005")).ok
    assert TAPERED_GRID.check(D("0.995")).ok
    assert not TAPERED_GRID.check(D("0.505")).ok
    assert TAPERED_GRID.check(D("0.1")).ok  # a shared band boundary


def test_floor_and_ceil_stay_on_the_tradable_grid():
    assert TAPERED_GRID.floor(D("0.5057")) == D("0.50")
    assert TAPERED_GRID.ceil(D("0.5057")) == D("0.51")
    assert TAPERED_GRID.floor(D("0.0999")) == D("0.099")
    assert TAPERED_GRID.ceil(D("0.0991")) == D("0.1")
    assert CENT_GRID.floor(D("0.004")) is None  # 0 is not tradable
    assert CENT_GRID.ceil(D("0.996")) is None  # 1 is not tradable
    assert CENT_GRID.floor(D("5")) == D("0.99")
    assert CENT_GRID.ceil(D("-1")) == D("0.01")


@pytest.mark.parametrize(
    "bands",
    [
        (),
        ((D("0.5"), D("0.4"), D("0.01")),),  # end before start
        ((D("0"), D("1"), D("0")),),  # zero step
        ((D("0"), D("1"), D("0.03")),),  # step does not divide the band
        ((D("0"), D("0.6"), D("0.01")), (D("0.5"), D("1"), D("0.01"))),  # overlap
        ((D("0"), D("1.5"), D("0.01")),),  # beyond the payout
    ],
)
def test_malformed_grids_are_refused(bands):
    with pytest.raises(ValueError):
        PriceGrid(tuple(PriceBand(*band) for band in bands))


# ---- grid-checked limit orders ----------------------------------------------


def test_off_grid_limit_is_refused_with_a_conservative_suggestion_not_rounded():
    refused = limit_order(BUY_YES, D("0.375"), CENT_GRID)
    assert isinstance(refused, PriceRefusal)
    assert refused.code == "off_grid"
    # Paying at most 0.375 → the nearest price that never pays more.
    assert refused.suggested_leg_price == D("0.37")


@pytest.mark.parametrize(
    ("intent", "leg", "expected_side", "expected_yes", "expected_leg"),
    [
        # Buy YES: pay at most 0.375 → bid 0.37.
        (BUY_YES, "0.375", BID, "0.37", "0.37"),
        # Sell owned YES: receive at least 0.375 → ask 0.38.
        (SELL_YES, "0.375", ASK, "0.38", "0.38"),
        # Buy NO: pay at most 0.625 → ask at YES ≥ 0.375 → 0.38, NO cost 0.62.
        (BUY_NO, "0.625", ASK, "0.38", "0.62"),
        # Sell owned NO: receive at least 0.625 → bid at YES ≤ 0.375 → 0.37.
        (SELL_NO, "0.625", BID, "0.37", "0.63"),
    ],
)
def test_snapping_never_worsens_the_users_limit(intent, leg, expected_side, expected_yes, expected_leg):
    order = limit_order(intent, D(leg), CENT_GRID, snap=True)
    assert order == BookOrder(side=expected_side, yes_price=D(expected_yes))
    snapped_leg = ep.leg_price(intent, order.yes_price)
    assert snapped_leg == D(expected_leg)
    if ep.intent_is_buy(intent):
        assert snapped_leg <= D(leg)
    else:
        assert snapped_leg >= D(leg)


def test_limit_with_no_conservative_grid_price_is_refused():
    refused = limit_order(BUY_YES, D("0.005"), CENT_GRID, snap=True)
    assert isinstance(refused, PriceRefusal)
    assert refused.code == "no_conservative_price"
    assert refused.suggested_leg_price is None


# ---- quantities ---------------------------------------------------------------


def test_quantity_rule_accepts_fractional_hundredths():
    rule = QuantityRule()
    assert rule.check(D("2.50")) is None
    assert rule.check(D("0.01")) is None


@pytest.mark.parametrize(("qty", "code"), [("0", "not_positive"), ("-1", "not_positive"), ("2.505", "off_step")])
def test_quantity_rule_names_what_is_wrong(qty, code):
    assert QuantityRule().check(D(qty)) == code


def test_quantity_floor_never_rounds_up():
    rule = QuantityRule()
    assert rule.floor(D("2.509")) == D("2.50")
    assert rule.floor(D("0.009")) == D("0")
    whole = QuantityRule(step=D("1"), minimum=D("1"))
    assert whole.floor(D("2.99")) == D("2")
    assert whole.check(D("0.5")) == "off_step"


# ---- books: one canonical coordinate -----------------------------------------

# The REST book lists each leg's bids in its own leg price, ascending
# (best last), as Kalshi's `orderbook_fp` does.
REST_YES_BIDS = [(D("0.34"), D("234860.50")), (D("0.35"), D("748639.30")), (D("0.36"), D("644917.63"))]
REST_NO_BIDS = [(D("0.61"), D("2518141.94")), (D("0.62"), D("3911444.79")), (D("0.63"), D("3945560.81"))]


def _rest_book() -> EventContractBook:
    return EventContractBook.from_leg_bids(REST_YES_BIDS, REST_NO_BIDS)


def test_leg_priced_rest_book_and_unified_yes_book_normalize_identically():
    unified = EventContractBook.from_yes_coordinate(
        bids=[(D("0.36"), D("644917.63")), (D("0.35"), D("748639.30")), (D("0.34"), D("234860.50"))],
        asks=[(D("0.37"), D("3945560.81")), (D("0.38"), D("3911444.79")), (D("0.39"), D("2518141.94"))],
    )
    assert _rest_book() == unified


def test_book_round_trips_to_the_rest_leg_shape_without_double_conversion():
    yes_bids, no_bids = _rest_book().leg_bids()
    assert sorted(yes_bids) == sorted(REST_YES_BIDS)
    assert sorted(no_bids) == sorted(REST_NO_BIDS)


def test_executable_quote_for_each_intent_comes_from_the_opposite_side():
    book = _rest_book()
    # Buy YES takes the YES ask, derived from the best NO bid (1 - 0.63).
    assert book.best(BUY_YES) == Level(D("0.37"), D("3945560.81"))
    # Buy NO takes the NO ask, derived from the best YES bid (1 - 0.36).
    assert book.best(BUY_NO) == Level(D("0.64"), D("644917.63"))
    # Selling owned YES hits the best YES bid; selling owned NO the best NO bid.
    assert book.best(SELL_YES) == Level(D("0.36"), D("644917.63"))
    assert book.best(SELL_NO) == Level(D("0.63"), D("3945560.81"))


def test_executable_depth_is_best_first_in_the_intents_leg_price():
    book = _rest_book()
    assert [lvl.price for lvl in book.executable(BUY_YES)] == [D("0.37"), D("0.38"), D("0.39")]
    assert [lvl.price for lvl in book.executable(BUY_NO)] == [D("0.64"), D("0.65"), D("0.66")]
    assert [lvl.price for lvl in book.executable(SELL_YES)] == [D("0.36"), D("0.35"), D("0.34")]
    assert [lvl.price for lvl in book.executable(SELL_NO)] == [D("0.63"), D("0.62"), D("0.61")]


def test_empty_side_has_no_executable_quote():
    book = EventContractBook.from_leg_bids(REST_YES_BIDS, [])
    assert book.best(BUY_YES) is None
    assert book.executable(SELL_NO) == ()
    assert book.best(BUY_NO) == Level(D("0.64"), D("644917.63"))
    assert EventContractBook.from_leg_bids([], []).is_empty


def test_crossed_or_locked_book_is_flagged():
    locked = EventContractBook.from_leg_bids([(D("0.40"), D("1"))], [(D("0.60"), D("1"))])
    assert locked.crossed
    crossed = EventContractBook.from_leg_bids([(D("0.45"), D("1"))], [(D("0.60"), D("1"))])
    assert crossed.crossed
    assert not _rest_book().crossed


@pytest.mark.parametrize(
    ("yes_bids", "no_bids"),
    [
        ([(D("0.40"), D("1")), (D("0.40"), D("2"))], []),  # duplicate level
        ([(D("0.40"), D("0"))], []),  # empty level
        ([(D("1.00"), D("1"))], []),  # outside (0, payout)
        ([(D("0"), D("1"))], []),
    ],
)
def test_malformed_book_levels_are_refused_not_merged(yes_bids, no_bids):
    with pytest.raises(ValueError):
        EventContractBook.from_leg_bids(yes_bids, no_bids)


def test_book_offers_no_midpoint_to_fill_from():
    assert not hasattr(EventContractBook, "midpoint")
    assert not hasattr(EventContractBook, "mid")


# ---- exactness: no silent rounding ---------------------------------------------


@pytest.mark.parametrize(
    "price",
    [
        D("0.04") - D("1E-29"),  # more places than any provider price
        D("0.3" + "9" * 30),
        D("1E+30"),
    ],
)
def test_prices_beyond_supported_precision_are_refused_not_rounded(price):
    with pytest.raises(ValueError, match="price"):
        to_book_order(BUY_NO, price)
    with pytest.raises(ValueError, match="price"):
        CENT_GRID.check(price)


@pytest.mark.parametrize("qty", [D("2.50" + "9" * 27), D("1E+30")])
def test_quantities_beyond_supported_precision_are_refused_not_rounded(qty):
    with pytest.raises(ValueError, match="quantity"):
        QuantityRule().floor(qty)
    with pytest.raises(ValueError, match="quantity"):
        QuantityRule().check(qty)


def test_results_do_not_depend_on_the_callers_decimal_context():
    with localcontext(Context(prec=2)):
        # Buy NO paying at most 0.375 → ask at YES 0.63 → NO costs 0.37.
        assert limit_order(BUY_NO, D("0.375"), CENT_GRID, snap=True) == BookOrder(side=ASK, yes_price=D("0.63"))
        assert to_book_order(BUY_NO, D("0.375")) == BookOrder(side=ASK, yes_price=D("0.625"))
        assert QuantityRule().floor(D("123.456")) == D("123.45")
        assert TAPERED_GRID.floor(D("0.5057")) == D("0.50")


def _brute_force_tradable(grid: PriceGrid) -> list[Decimal]:
    points: set[Decimal] = set()
    for band in grid.bands:
        price = band.start
        while price <= band.end:
            if D(0) < price < grid.payout:
                points.add(price)
            price += band.step
    return sorted(points)


@pytest.mark.parametrize("intent", [BUY_YES, SELL_YES, BUY_NO, SELL_NO])
def test_snapping_matches_a_brute_force_reference_on_a_tapered_grid(intent):
    tradable = _brute_force_tradable(TAPERED_GRID)
    leg = D("0.0005")
    while leg < D("1"):
        result = limit_order(intent, leg, TAPERED_GRID, snap=True)
        yes = to_book_order(intent, leg).yes_price
        if ep.book_side(intent) == BID:
            expected = max((p for p in tradable if p <= yes), default=None)
        else:
            expected = min((p for p in tradable if p >= yes), default=None)
        if expected is None:
            assert isinstance(result, PriceRefusal)
        else:
            assert result == BookOrder(side=ep.book_side(intent), yes_price=expected)
            snapped_leg = ep.leg_price(intent, expected)
            assert snapped_leg <= leg if ep.intent_is_buy(intent) else snapped_leg >= leg
        leg += D("0.0005")


# ---- books built directly are validated too -------------------------------------


@pytest.mark.parametrize(
    ("bids", "asks", "error"),
    [
        ((Level(D("1.5"), D("1")),), (), ValueError),  # outside (0, payout)
        ((), (Level(D("0"), D("1")),), ValueError),
        ([Level(D("0.4"), D("1"))], (), TypeError),  # not a tuple
        (((D("0.4"), D("1")),), (), TypeError),  # not a Level
    ],
)
def test_a_book_built_directly_is_validated_like_one_built_from_rows(bids, asks, error):
    with pytest.raises(error):
        EventContractBook(bids=bids, asks=asks)
