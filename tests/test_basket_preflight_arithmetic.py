"""Basket approval and refusal use the same arithmetic as simulated fills."""

from decimal import ROUND_DOWN, DefaultContext, Inexact, InvalidOperation, getcontext, localcontext

from krellbot.pack.spot_plan import check_basket_allocation
from tests.test_basket import basket


def test_basket_preflight_isolated_from_decimal_prototype(monkeypatch):
    plan = basket()
    with localcontext() as caller, monkeypatch.context() as patch:
        original = repr(caller)
        patch.setattr(DefaultContext, "rounding", ROUND_DOWN)
        patch.setattr(DefaultContext, "Emin", -3)
        patch.setattr(DefaultContext, "Emax", 0)
        patch.setattr(DefaultContext, "clamp", 1)
        patch.setattr(DefaultContext, "capitals", 0)
        patch.setitem(DefaultContext.flags, Inexact, True)
        patch.setitem(DefaultContext.traps, Inexact, True)
        patch.setitem(DefaultContext.traps, InvalidOperation, False)
        prototype = repr(DefaultContext)

        assert check_basket_allocation(plan) == []
        plan["risk"]["max_account_pct"] = 79
        assert check_basket_allocation(plan) == [
            {"field": "risk.max_account_pct", "message": "the account cap must cover all non-cash targets"}
        ]
        plan["mode"]["targets"][0]["weight_pct"] = 49
        assert check_basket_allocation(plan) == [
            {"field": "mode.targets", "message": "basket weights must total exactly 100%"}
        ]
        assert getcontext() is caller and repr(caller) == original
        assert repr(DefaultContext) == prototype
