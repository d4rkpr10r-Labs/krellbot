"""Basket approval and refusal use the same arithmetic as simulated fills."""

from decimal import ROUND_DOWN, DefaultContext, Inexact, InvalidOperation, getcontext, localcontext

import pytest

from krellbot.application.basket import check_plan
from krellbot.pack.lint import check_document
from tests.test_basket_replay import basket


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

        check_plan(plan)
        plan["risk"]["max_account_pct"] = 79
        with pytest.raises(ValueError, match="account cap"):
            check_plan(plan)
        plan["mode"]["targets"][0]["weight_pct"] = 49
        assert {"field": "mode.targets", "message": "basket weights must total exactly 100"} in check_document(plan)
        plan["risk"]["max_account_pct"] = 80
        with pytest.raises(ValueError, match="validated basket"):
            check_plan(plan)
        assert getcontext() is caller and repr(caller) == original
        assert repr(DefaultContext) == prototype
