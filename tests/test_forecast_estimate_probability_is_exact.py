"""An estimate from past outcomes is exact, half-even, strictly between 0 and 1, and blind to Decimal settings."""

import decimal
import threading
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from fractions import Fraction

import pytest

from krellbot.application.forecast_estimate import MAX_CASES, digest, estimate, forecast, probability
from krellbot.application.forecasts import PROBABILITY, ForecastRegistry
from tests.test_event_paper_ledger import NOW

LITERALS = {
    # The prior alone moves an empty-looking count away from 0 and 1.
    (0, 1): "0.333333333333",
    (1, 1): "0.666666666667",
    (8, 10): "0.750000000000",
    (5, 10): "0.500000000000",
    # Very large counts stay strictly inside the range the registry accepts.
    (0, MAX_CASES): "0.000000999998",
    (MAX_CASES, MAX_CASES): "0.999999000002",
    (1, MAX_CASES): "0.000001999996",
    # Exact ties at the twelfth place go to the even neighbour, down or up.
    (0, 8190): "0.000122070312",
    (2, 8190): "0.000366210938",
    (8186, 8190): "0.999389648438",
    (8188, 8190): "0.999633789062",
}
HOSTILE = {
    "two digits, rounding up": Context(prec=2, rounding=decimal.ROUND_UP),
    "traps everything": Context(prec=3, traps=[decimal.Inexact, decimal.Rounded, decimal.FloatOperation]),
    "floor at one digit": Context(prec=1, rounding=decimal.ROUND_FLOOR),
}


def inputs(**change):
    return {
        "provider": "kalshi",
        "market_id": "BINARY",
        "cases": 10,
        "yes": 8,
        "source": "Twelve months of CPI releases in my notes",
        "as_of_ms": NOW,
        "expires_at_ms": NOW + 3_600_000,
        **change,
    }


def half_even(fraction):
    """The reference: Decimal's own half-even rounding of an exact quotient, at a precision that holds it."""
    with localcontext(Context(prec=60, rounding=ROUND_HALF_EVEN)):
        quotient = Decimal(fraction.numerator) / Decimal(fraction.denominator)
        return format(quotient.quantize(Decimal("1e-12")), "f")


@pytest.mark.parametrize(("counts", "expected"), sorted(LITERALS.items()))
def test_literal_estimates(counts, expected):
    yes, cases = counts
    assert probability(yes, cases) == expected
    assert PROBABILITY.fullmatch(expected)
    assert 0 < Fraction(expected) < 1


def test_every_small_count_matches_an_exact_half_even_quotient():
    for cases in range(1, 151):
        for yes in range(cases + 1):
            assert probability(yes, cases) == half_even(Fraction(yes + 1, cases + 2)), (yes, cases)


def test_the_extremes_stay_strictly_inside_the_registry_range():
    for cases in (1, 2, 3, 999_999, MAX_CASES):
        for yes in (0, cases):
            text = probability(yes, cases)
            assert PROBABILITY.fullmatch(text) and text not in {"0.000000000000", "1.000000000000"}
            # Never further than half a unit in the twelfth place from the exact value.
            assert abs(Fraction(text) - Fraction(yes + 1, cases + 2)) <= Fraction(1, 2 * 10**12)


@pytest.mark.parametrize("name", sorted(HOSTILE))
def test_the_callers_decimal_context_changes_nothing(name, tmp_path):
    clock = lambda: NOW + 17
    expected = estimate(ForecastRegistry(tmp_path, clock_ms=clock), {"inputs": inputs()})
    with localcontext(HOSTILE[name]):
        assert estimate(ForecastRegistry(tmp_path, clock_ms=clock), {"inputs": inputs()}) == expected
        assert probability(0, 8190) == LITERALS[(0, 8190)]
    seen = []
    # Another thread starts from the default context, which a caller may also have changed.
    saved = decimal.DefaultContext.prec
    decimal.DefaultContext.prec = 2
    try:
        worker = threading.Thread(target=lambda: seen.append(probability(8, 10)))
        worker.start()
        worker.join()
    finally:
        decimal.DefaultContext.prec = saved
    assert seen == ["0.750000000000"]
    assert expected["forecast"]["probability_yes"] == "0.750000000000"


@pytest.mark.parametrize("name", sorted(HOSTILE))
def test_two_thirds_registers_and_reads_back_exactly_under_the_callers_decimal_context(name, tmp_path):
    # One YES of one case gives 2/3, which no finite decimal holds, so any rounding the caller chose would show.
    registry = ForecastRegistry(tmp_path, clock_ms=lambda: NOW + 17)
    body = {"inputs": inputs(cases=1, yes=1)}
    with localcontext(HOSTILE[name]):
        shown = estimate(registry, body)
        assert shown["forecast"]["probability_yes"] == "0.666666666667"
        assert estimate(registry, {**body, "confirm": shown["sha256"]}) == {"registered": True}
        [row] = registry.rows()
    assert {key: row[key] for key in shown["forecast"]} == shown["forecast"]
    assert row["probability_yes"] == "0.666666666667"
    assert row["input_version"] == "past-outcomes-v1/1-of-1"
    assert row["declared_ms"] == NOW + 17


def test_the_estimate_names_its_method_counts_and_the_owners_source():
    item = forecast(inputs(), NOW + 17)
    assert item == {
        "provider": "kalshi",
        "market_id": "BINARY",
        "horizon": "resolution",
        "probability_yes": "0.750000000000",
        "source": "Twelve months of CPI releases in my notes",
        "input_version": "past-outcomes-v1/8-of-10",
        "as_of_ms": NOW,
        "expires_at_ms": NOW + 3_600_000,
    }
    # The digest covers every value shown, and nothing else.
    assert digest(item) == digest(dict(reversed(list(item.items()))))
    for key in item:
        changed = {**item, key: item[key] + "x" if isinstance(item[key], str) else item[key] + 1}
        assert digest(changed) != digest(item), key


@pytest.mark.parametrize(
    "change",
    [
        {"cases": 0, "yes": 0},
        {"cases": MAX_CASES + 1, "yes": 0},
        {"cases": 10, "yes": 11},
        {"yes": -1},
        {"cases": 10.0},
        {"yes": 8.0},
        {"cases": True, "yes": False},
        {"cases": "10"},
        {"yes": None},
        {"source": ""},
        {"source": "   "},
        {"source": "two\nlines"},
        {"source": "tab\there"},
        {"source": "x" * 201},
        {"source": 7},
        {"provider": "binance"},
        {"provider": "polymarket", "market_id": "not-a-number"},
        {"market_id": " BINARY"},
        {"as_of_ms": NOW + 18},
        {"expires_at_ms": NOW + 17},
        {"expires_at_ms": NOW + 30 * 86_400_000 + 1},
        {"as_of_ms": float(NOW)},
    ],
)
def test_inputs_outside_the_method_or_the_registry_rules_are_refused(change):
    with pytest.raises(ValueError):
        forecast(inputs(**change), NOW + 17)


def test_only_the_named_inputs_are_accepted():
    for wrong in ({**inputs(), "probability_yes": "0.99"}, {**inputs(), "horizon": "1h"}, {"cases": 10}, [], None):
        with pytest.raises(ValueError):
            forecast(wrong, NOW + 17)
    assert forecast(inputs(source="x" * 200), NOW + 17)["source"] == "x" * 200
