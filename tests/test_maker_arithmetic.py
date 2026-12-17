"""Caller decimal settings must not change the synthetic maker receipt."""

import json
from decimal import ROUND_DOWN, Decimal, Subnormal, localcontext

from tests.test_market_maker import record, run


def test_partial_fill_receipt_ignores_caller_context(home, monkeypatch):
    record(home, monkeypatch)
    expected = run(home)
    assert expected["events"][1]["sequence"] <= 2
    assert any(row["status"] == "partial" and row["sequence"] == 2 for row in expected["events"])
    assert Decimal(expected["ledger"][1]["reserved_cash"]) == Decimal("100.188")
    assert Decimal(expected["cash"]) == Decimal("899.412")
    with localcontext() as caller:
        caller.rounding = ROUND_DOWN
        caller.Emin = 0
        caller.traps[Subnormal] = True
        actual = run(home)
        assert caller.Emin == 0 and caller.traps[Subnormal]
    assert json.dumps(actual, sort_keys=True).encode() == json.dumps(expected, sort_keys=True).encode()
