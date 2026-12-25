"""A basket replay never writes a negative zero. A 100% stop is written as zero and never sells."""

import pytest

from tests.test_basket_replay import basket, recording, run


def _texts(value):
    """Every string in a result, however deeply it sits."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for child in value.values():
            yield from _texts(child)
    elif isinstance(value, list):
        for child in value:
            yield from _texts(child)


def full_stop(pct=100):
    """A 100% stop over lows that any other stop would reach. Prices are never zero, so a stop at zero never sells."""
    plan = basket()
    plan["risk"]["stop"]["pct"] = pct
    tape = recording()
    tape["series"]["BTCUSD"][3]["low"] = "0.5"
    tape["series"]["ETHUSD"][4]["low"] = "0.000000000001"
    return plan, tape


@pytest.mark.parametrize(("pct", "written"), [(100, "0"), (100.0, "0.0")])
def test_a_full_stop_on_a_held_asset_is_written_as_zero_and_never_sells(pct, written):
    result = run(*full_stop(pct))
    assert {fill["reason"] for fill in result["fills"]} == {"rebalance"}
    # BTC and ETH are still held, since selling a whole holding clears its stop, then USD as cash.
    assert [row["stop"] for row in result["weights"]] == [written, written, None]
    assert not [text for text in _texts(result) if text.startswith("-")]
