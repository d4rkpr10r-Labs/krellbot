"""A margin close whose fees take all that its collateral holds returns a plain zero to cash."""

from decimal import Decimal

import pytest

from tests.test_margin_replay import plan, recording, run, set_bar


@pytest.mark.parametrize(
    ("reason", "frame", "mark", "left"),
    [
        # 504.5 of collateral less a 500 loss at the opening mark leaves 4.5. The 6.25 of fees due take it all.
        ("liquidation", 112, 125, Decimal("4.5")),
        # A 19.92 short holds 501.984 after funding. At a trade open of 125.1, 1.992 is left for a 2.491992 fee.
        ("stop", Decimal("125.1"), 100, Decimal("1.992")),
    ],
)
def test_a_close_whose_fees_take_all_its_collateral_returns_a_plain_zero(reason, frame, mark, left):
    tape = recording()
    tape["fee_bps"] = 10 if reason == "stop" else 0
    set_bar(tape["frames"], 4, open=frame, high=frame, low=frame, close=frame)
    set_bar(tape["marks"], 4, open=mark, high=mark, low=mark, close=mark)
    closing = run(plan(stop=10), tape)["fills"][-1]
    assert closing["reason"] == reason
    assert Decimal(closing["collateral"]) == left == Decimal(closing["fee"])
    assert (closing["cash_change"], closing["uncovered"]) == ("0", "0")
