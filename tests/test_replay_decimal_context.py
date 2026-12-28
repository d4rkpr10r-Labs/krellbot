"""Replays bind their arithmetic to the model, independent of the caller."""

from decimal import ROUND_DOWN, Context, Inexact, getcontext, localcontext

import pytest

from krellbot.application.basket import replay_basket
from krellbot.application.margin_replay import replay_margin
from krellbot.execution.grid import replay_grid
from tests import test_basket_replay as basket
from tests import test_grid_replay as grid
from tests import test_margin_replay as margin


@pytest.fixture(params=["grid", "basket", "margin"])
def replay_case(request):
    # Ordered decision and cash digests pinned on main at 1e7fde6dc, before this regression.
    if request.param == "grid":
        tape = grid.recording()
        for frame in tape["frames"]:
            frame["book"] = {"observed_at_ms": frame["ts_ms"] + 3600000, "asks": [], "bids": []}
        # Three units buy at the recorded limit. A partial sale must leave the rest at that cost.
        tape["frames"][3]["book"]["asks"] = [["8", "1"], ["9", "2"]]
        tape["frames"][5]["book"]["bids"] = [["12", "1"]]
        digests = (
            "9d5ae35bce728f0deb4dd1c485b007388854cd17002cdcf9f05bcf107c2ad8ef",
            "f8015410a665be1d6bc618d8935220cee1328616ff021a437418ea0602a7fc16",
        )
        return replay_grid, grid.pack("depth_constrained"), tape, digests
    if request.param == "basket":
        digests = (
            "261e72acc58867bd4faa2d4cdd59bf37eaddb3fac2a3d80074a524431143e167",
            "cbb8c43f03909a257bffbbe4c2768e9f25249159980d27e5e50917c98a3ea037",
        )
        return replay_basket, basket.basket(), basket.recording(), digests
    pack = margin.plan()
    pack["execution"]["margin"]["leverage"] = 3
    digests = (
        "759fef0dfac050110cdc81f1471d0ea34b10072e5dd7ccb25122dc273dd44db3",
        "b46cd3e16b1db40534b387e54975850d198772621e12d23a7244d8d9c5809a3a",
    )
    return replay_margin, pack, margin.recording(), digests


@pytest.mark.parametrize("trap", [False, True], ids=["round-down", "trap-inexact"])
def test_replay_preserves_default_receipt_and_callers_arithmetic(replay_case, trap):
    replay, pack, tape, digests = replay_case
    with localcontext(Context()):
        expected = replay(pack, tape)
    assert expected["fills"]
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
