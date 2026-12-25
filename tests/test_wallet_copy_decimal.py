"""A frozen wallet replay must not inherit the host's Decimal defaults."""

from decimal import ROUND_DOWN, DefaultContext, Inexact, getcontext

from tests import test_wallet_copy as copy

setup = copy.setup


def test_partial_copy_preserves_outcome_and_digest_under_changed_defaults(tmp_path, setup, monkeypatch):
    query = copy.data(tmp_path, setup, monkeypatch, depth="2")
    status, _, original = copy.request(setup, query)
    assert status == 200
    assert original["receipts"][0]["status"] == "partial"
    caller = getcontext()
    before = repr(caller)
    with monkeypatch.context() as patch:
        patch.setattr(DefaultContext, "rounding", ROUND_DOWN)
        patch.setattr(DefaultContext, "Emax", 0)
        patch.setattr(DefaultContext, "Emin", -3)
        patch.setattr(DefaultContext, "clamp", 1)
        patch.setitem(DefaultContext.traps, Inexact, True)
        prototype = repr(DefaultContext)
        status, _, repeated = copy.request(setup, query)
        assert status == 200
        assert repeated["result_sha256"] == original["result_sha256"]
        assert repeated == original
        assert repr(DefaultContext) == prototype
    assert getcontext() is caller and repr(caller) == before
