"""Replays bind their arithmetic to the model, independent of the caller."""

from decimal import ROUND_DOWN, Context, Inexact, getcontext, localcontext

import pytest

from krellbot.application.basket import replay_basket
from krellbot.application.margin_replay import replay_margin
from krellbot.execution.grid import replay_grid
from tests import test_basket as basket
from tests import test_grid_replay as grid
from tests import test_margin_replay as margin


@pytest.fixture(params=["grid", "basket", "margin"])
def replay_case(request):
    # Ordered decision and cash digests from the original default-context runs.
    if request.param == "grid":
        tape = grid.recording()
        for frame in tape["frames"]:
            frame["book"] = {"observed_at_ms": frame["ts_ms"] + 3600000, "asks": [], "bids": []}
        # A partial sale must allocate a repeating 26 / 3 cost per unit.
        tape["frames"][3]["book"]["asks"] = [["8", "1"], ["9", "2"]]
        tape["frames"][5]["book"]["bids"] = [["12", "1"]]
        digests = (
            "591b54c054b62ab382d58fb3ac0a85457ab9afceee5183a8613aa13e06701e78",
            "a92fa90e08205499bfbf95acfd9e549f2b893958ddd5261a108af7b589a1c659",
        )
        return replay_grid, grid.pack("depth_constrained"), tape, digests
    if request.param == "basket":
        digests = (
            "9ee5c59a5ed6ebecd1a085e3e0cdbbed7305b7edd3d59c8181452500712d6e51",
            "5a3b646ed626cec99ab2a4b7671a847a7c8ffe2c94c13056a2f0ee131d37330d",
        )
        return replay_basket, basket.basket(), basket.recording(), digests
    pack = margin.pack()
    pack["execution"]["margin"]["leverage"] = 3
    digests = (
        "32565c4fb7ba83fb60084ebfc972a8f80fb8c43ad8daa271098c1a6749fd3b42",
        "9ef0361461d4f56eb3b77bf156dbb3ac2da2111a2983e3b208e36a9d61052f8c",
    )
    return replay_margin, pack, margin.tape(), digests


@pytest.mark.parametrize("trap", [False, True], ids=["round-down", "trap-inexact"])
def test_replay_preserves_default_receipt_and_callers_arithmetic(replay_case, trap):
    replay, pack, tape, digests = replay_case
    with localcontext(Context()):
        expected = replay(pack, tape)
    assert (expected["sha256"]["decisions"], expected["sha256"]["cash"]) == digests

    with localcontext(Context(prec=4, rounding=ROUND_DOWN)) as caller:
        caller.traps[Inexact] = trap
        actual = replay(pack, tape)
        assert actual == expected
        assert getcontext() is caller
        with pytest.raises(ValueError, match="fixed-point"):
            replay(pack, {**tape, "cash": "-1"})
        assert getcontext() is caller
        assert (caller.prec, caller.rounding, caller.traps[Inexact]) == (4, ROUND_DOWN, trap)
        assert not any(caller.flags.values())


def test_replay_ignores_mutable_decimal_prototype(replay_case, monkeypatch):
    from decimal import DefaultContext, InvalidOperation

    replay, pack, tape, digests = replay_case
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

        actual = replay(pack, tape)
        assert (actual["sha256"]["decisions"], actual["sha256"]["cash"]) == digests
        assert getcontext() is caller and repr(caller) == original
        with pytest.raises(ValueError, match="fixed-point"):
            replay(pack, {**tape, "cash": "-1"})
        assert getcontext() is caller and repr(caller) == original
        assert repr(DefaultContext) == prototype
