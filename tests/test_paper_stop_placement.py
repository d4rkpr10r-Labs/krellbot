"""New paper protection must be readable when the wallet is reopened."""

from decimal import Decimal

import pytest

from krellbot.data.instruments import METADATA_UNAVAILABLE, InstrumentMetadataError
from tests.test_paper_pair_cursors import PAIRS, Reader, bar, venue_at


def unavailable(pair):
    raise InstrumentMetadataError(METADATA_UNAVAILABLE, "kraken", pair, "offline")


@pytest.mark.parametrize("kind", ["entry", "repair", "missing_rules"])
@pytest.mark.parametrize("trigger", ["0", "-1", "NaN", "Infinity", "0.00001"])
def test_only_readable_protection_reaches_the_wallet(tmp_path, kind, trigger):
    pair = PAIRS[0]
    reader = Reader({pair: [bar(100)]})
    wallet = venue_at(tmp_path, reader)
    if kind != "entry":
        wallet.place_entry_with_stop("held", Decimal(5), Decimal(8), pair=pair)
        wallet.cancel_stops(pair)
        wallet = venue_at(tmp_path, reader)
    if kind == "missing_rules":
        wallet = venue_at(tmp_path, reader, unavailable)
    place = wallet.place_entry_with_stop if kind == "entry" else wallet.place_stop
    path = tmp_path / "run/paper-kraken.json"
    before = path.read_bytes()
    truth = wallet.snapshot()
    if kind == "missing_rules" and trigger == "0.00001":
        # The engine's positive supplied precision survives a metadata outage.
        place("stop", Decimal(5), Decimal(trigger), pair=pair)
        assert venue_at(tmp_path, reader).resting_stop(pair) == Decimal(trigger)
        return
    with pytest.raises(ValueError):
        place("stop", Decimal(5), Decimal(trigger), pair=pair)
    assert path.read_bytes() == before
    assert wallet.snapshot() == truth
    assert venue_at(tmp_path, reader).snapshot() == truth
    place("stop", Decimal(5), Decimal(8), pair=pair)
    reopened = venue_at(tmp_path, reader)
    assert reopened.owned_qty(pair) == 5
    assert reopened.resting_stop(pair) == 8


@pytest.mark.parametrize("quantity", ["0", "-1", "NaN", "Infinity"])
def test_repair_without_metadata_requires_valid_quantity(tmp_path, quantity):
    pair = PAIRS[0]
    reader = Reader({pair: [bar(100)]})
    wallet = venue_at(tmp_path, reader, unavailable)
    path = tmp_path / "run/paper-kraken.json"
    before = path.read_bytes()
    with pytest.raises(ValueError):
        wallet.place_stop("repair", Decimal(quantity), Decimal(8), pair=pair)
    assert path.read_bytes() == before
    assert wallet.resting_stop(pair) is None


def test_scheduled_buy_validates_replacement_before_removing_older_stop(tmp_path):
    from krellbot.execution.recurring import Installment

    pair = PAIRS[0]
    reader = Reader({pair: [bar(100)]})
    wallet = venue_at(tmp_path, reader)
    wallet.place_entry_with_stop("first", Decimal(5), Decimal(8), pair=pair)
    order = Installment(
        "arm",
        pair,
        Decimal(5),
        0,
        1,
        1,
        0,
        Decimal(200),
        Decimal(60),
        Decimal(60),
        "due",
        stop_coid="first",
        coid="second",
    )
    path = tmp_path / "run/paper-kraken.json"
    before = path.read_bytes()
    truth = wallet.snapshot()
    with pytest.raises(ValueError):
        wallet.place_entry_with_stop("second", Decimal(5), Decimal("NaN"), pair=pair, order=order)
    assert path.read_bytes() == before
    assert wallet.snapshot() == truth
    assert (order.stop_coid, order.allocated, order.reason) == ("first", Decimal(60), "due")
    wallet.place_entry_with_stop("second", Decimal(5), Decimal(7), pair=pair, order=order)
    reopened = venue_at(tmp_path, reader)
    assert reopened.resting_stop(pair) == 8
    assert reopened.order_by_coid("second").qty == 10
    assert reopened.order_by_coid("first") is None


@pytest.mark.parametrize("kind", ["entry", "repair"])
def test_rounding_to_nan_without_a_decimal_trap_preserves_the_wallet(tmp_path, kind):
    from decimal import InvalidOperation, localcontext

    pair = PAIRS[0]
    reader = Reader({pair: [bar(100)]})
    wallet = venue_at(tmp_path, reader)
    place = wallet.place_entry_with_stop if kind == "entry" else wallet.place_stop
    path = tmp_path / "run/paper-kraken.json"
    before = path.read_bytes()
    truth = wallet.snapshot()
    with localcontext() as context:
        context.traps[InvalidOperation] = False
        with pytest.raises(ValueError):
            place("stop", Decimal(5), Decimal("1e100"), pair=pair)
    assert path.read_bytes() == before
    assert wallet.snapshot() == truth
    assert venue_at(tmp_path, reader).snapshot() == truth
