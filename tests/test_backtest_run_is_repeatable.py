"""A single backtest run twice on the same inputs gives the same records.

``Backtester.run()`` keeps its bar-loop state (``LoopState``: resting stop,
queued fill, round-trip count) and its ledger inside the call. Running the
same ``Backtester`` again starts from the starting cash with no stop, no
queued fill and no trades. Its records, trade count and targets equal both
its first run and a fresh ``Backtester``'s run.

The fixture is the explicitly synthetic trade-excursions series, never market
data. It ends holding a position with a resting stop, so state left over
from a first run would show in the second.
"""

from __future__ import annotations

import dataclasses
from decimal import Decimal

import pytest

from krellbot.backtest.engine import Backtester
from tests.test_backtest_trade_excursions import CASH0
from tests.test_backtest_trade_excursions import _candles as _excursion_candles
from tests.test_backtest_trade_excursions import _pack as _excursion_pack


def _rows(records) -> list[dict]:
    """Every record field as exact text, so a changed exponent counts."""
    rows = []
    for record in records:
        row = {k: (str(v) if isinstance(v, Decimal) else v) for k, v in dataclasses.asdict(record).items()}
        if record.fill is not None:
            row["fill"] = {k: str(v) for k, v in record.fill.items()}
        rows.append(row)
    return rows


def _backtester(cash: Decimal) -> Backtester:
    return Backtester(_excursion_pack(), _excursion_candles(), starting_cash=cash, fee_bps=10, slippage_bps=20)


@pytest.mark.parametrize("cash", [CASH0, Decimal("0.0000001")])
def test_running_one_backtester_twice_gives_identical_records(cash: Decimal) -> None:
    backtester = _backtester(cash)
    first = _rows(backtester.run())
    first_trades = backtester.trade_count
    first_targets = backtester.targets

    second = _rows(backtester.run())
    assert second == first
    assert backtester.trade_count == first_trades
    assert backtester.targets == first_targets

    fresh = _backtester(cash)
    assert _rows(fresh.run()) == first
    assert fresh.trade_count == first_trades


def test_the_repeat_run_fixture_ends_holding_a_position_with_a_resting_stop() -> None:
    # What makes the test above bite: three closed trips and an open long
    # whose entry signal set a stop, all of it in the loop state at the end.
    backtester = _backtester(CASH0)
    records = backtester.run()
    assert backtester.trade_count == 3
    assert records[-1].qty_after > 0
    assert backtester.targets[15].reason == "entry"
    assert backtester.targets[15].stop_price is not None
