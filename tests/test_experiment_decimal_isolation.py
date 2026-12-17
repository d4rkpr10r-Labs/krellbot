"""Experiment v1 reproduces its published arithmetic under other callers' settings."""

from decimal import (
    ROUND_UP,
    DefaultContext,
    Inexact,
    Rounded,
    Underflow,
    getcontext,
    localcontext,
)

import pytest

from krellbot.application import experiment_transfer as transfer
from krellbot.application.experiment_verifier import csv_attachment, record, verify
from krellbot.data.cache import CSV_HEADER
from tests.test_experiment_manifest import options
from tests.test_experiment_verifier import seal
from tests.test_prediction_exact_replay import exact, tape


def _state(ctx):
    return (ctx.prec, ctx.rounding, ctx.Emin, ctx.Emax, ctx.capitals, ctx.clamp, dict(ctx.flags), dict(ctx.traps))


def _rehearse(home, costs=None):
    pack, data = transfer.sample()
    return record(home, pack, data, starting_cash="10000", costs=costs or options(False))


def test_cash_at_step_44_and_both_historical_hashes_survive_twenty_digit_caller(tmp_path):
    body = _rehearse(tmp_path / "source")
    assert body["sequence"][44]["cash"] == "9999.04161752253111268"
    assert body["sequence_sha256"] == "549d1dbb923fd4feae0a66498f25da420e84332a26f8f3c2990b83494ee59991"
    assert body["ledger_sha256"] == "82d83e796408922d9cabb8eab4709c494df8420d4ac18dc4b40bc15436268cd5"
    restored, source = transfer.attach(transfer.export(body))
    fresh = tmp_path / "fresh"
    with localcontext() as caller:
        caller.prec = 20
        result = verify(fresh, restored, source)
        assert result["status"] == "verified", result
        assert _rehearse(fresh) == body

        # A historical non-default answer stays readable and must still disagree.
        restored["sequence"][44]["cash"] = "9999.0416175225311127"
        mismatch = verify(fresh, seal(restored), source)
        assert (mismatch["status"], mismatch["reason"], mismatch["index"]) == ("mismatch", "cash", 44)
        assert mismatch["actual"]["cash"] == body["sequence"][44]["cash"]


def test_rounding_alone_cannot_change_a_fill_even_at_28_digits(tmp_path):
    costs = dict(options(False), slippage_mult="1.000000001")
    body = _rehearse(tmp_path, costs)
    with localcontext() as caller:
        caller.prec = 28
        caller.rounding = ROUND_UP
        assert _rehearse(tmp_path, costs) == body
        assert verify(tmp_path, body, transfer.sample()[1])["status"] == "verified"


@pytest.mark.parametrize("signal", [Inexact, Rounded])
def test_transfer_validation_replay_and_recording_ignore_caller_traps(tmp_path, signal):
    costs = dict(options(False), slippage_mult="1.000000001")
    body = _rehearse(tmp_path, costs)
    raw = transfer.export(body)
    with localcontext() as caller:
        caller.prec = 5
        caller.traps[signal] = True
        caller.clear_flags()
        caller.flags[Underflow] = True
        before = _state(caller)
        restored, source = transfer.attach(raw)
        assert verify(tmp_path, restored, source)["status"] == "verified"
        assert transfer.export(_rehearse(tmp_path, costs)) == raw
        assert getcontext() is caller and _state(caller) == before


def test_mutable_decimal_defaults_cannot_reconfigure_v1(tmp_path, monkeypatch):
    body = _rehearse(tmp_path)
    event_pack, event_data = exact()["pack"], tape()
    event = record(tmp_path, event_pack, event_data)
    assert event["ledger_sha256"] == "a29388559716f88271cf483c915c4e421b485702b62377f724707308e8dc1e2e"
    with localcontext() as caller, monkeypatch.context() as patch:
        for ctx in (caller, DefaultContext):
            patch.setattr(ctx, "prec", 3)
            patch.setattr(ctx, "rounding", ROUND_UP)
            patch.setattr(ctx, "Emin", -2)
            patch.setattr(ctx, "Emax", 2)
            patch.setattr(ctx, "clamp", 1)
            patch.setattr(ctx, "capitals", 0)
            patch.setitem(ctx.traps, Inexact, True)
        before = _state(caller)
        assert record(tmp_path, event_pack, event_data) == event
        assert verify(tmp_path, event, event_data)["status"] == "verified"
        assert _rehearse(tmp_path) == body
        assert getcontext() is caller and _state(caller) == before


def test_failed_recording_does_not_leak_arithmetic_flags(tmp_path):
    pack, _ = transfer.sample()
    costs = dict(options(False), slippage_mult="1.000000001")
    with localcontext() as caller:
        caller.prec = 4
        caller.clear_flags()
        caller.flags[Underflow] = True
        before = _state(caller)
        with pytest.raises(ValueError, match="Invalid experiment data"):
            record(tmp_path, pack, {}, starting_cash="10000", costs=costs)
        assert getcontext() is caller and _state(caller) == before


def test_csv_keeps_cache_exponent_spelling_when_caller_uses_lowercase():
    pack, data = transfer.sample()
    market = {"venue": data["venue"], "pair": data["pair"]}
    raw = CSV_HEADER + "\n0,10,11,9,10,1E-8\n"
    with localcontext() as caller:
        caller.capitals = 0
        source = csv_attachment(pack, market, raw)
        assert source["candles"][0]["volume"] == "0.00000001"
        with pytest.raises(ValueError, match="Invalid experiment CSV"):
            csv_attachment(pack, market, raw.replace("1E-8", "1e-8"))
        assert caller.capitals == 0
