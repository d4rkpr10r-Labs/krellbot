"""A changed future is a causal error only if it changes the past."""

from copy import deepcopy
from decimal import Decimal

import pytest

from krellbot.application.experiment_causality import diagnose
from krellbot.application.experiment_transfer import sample
from krellbot.application.experiment_verifier import record
from krellbot.pack import indicators
from krellbot.research import experiment_manifest as manifest
from krellbot.research.holdout_locks import HoldoutLockKey, LockedHoldoutOverlap, record_holdout_lock
from tests.test_experiment_manifest import options
from tests.test_experiment_verifier import data, spot


def test_corrected_bar_changes_only_that_bar_and_later_with_input_proof(tmp_path):
    source = data()
    body = spot(tmp_path, source)
    original = deepcopy(body)
    replacement = dict(source["candles"][2], close="90")
    result = diagnose(tmp_path, body, source, future_from=4, drop=1, correction=replacement)
    assert result["causality"] == "no_violation_observed"
    assert result["future"]["compared"] == 4
    assert result["truncation"]["compared"] == 4
    assert result["future"]["changed_decisions"] == 0
    assert result["before_correction"]["compared"] == 2
    assert result["after_correction"]["first_index"] == 2
    assert result["after_correction"]["changed_decisions"] >= 1
    assert result["corrected_sha256"] != body["input"]["sha256"]
    assert result["original_sha256"] == manifest.digest(source)
    assert source == data() and body == original


def test_recursive_warmup_differences_do_not_become_lookahead(tmp_path):
    pack, source = sample()
    pack["indicators"]["sma20"]["fn"] = "ema"
    # The bundled first 24 closes descend linearly, giving equal EMA seeds at this cut.
    source["candles"][0]["close"] = "2.1780"
    body = record(tmp_path, pack, source, starting_cash="1000", costs=options(False))
    result = diagnose(tmp_path, body, source, future_from=33, drop=4)
    assert result["causality"] == "no_violation_observed"
    assert result["warmup"]["state"] == "sensitive"
    assert result["warmup"]["changed_indicators"] > 0
    assert result["warmup"]["excluded"] > 0
    assert result["warmup"]["compared"] > 0
    assert result["warmup"]["first_index"] >= 23


@pytest.mark.parametrize("leak", ["future_price", "series_length"])
def test_planted_lookahead_cannot_hide_behind_unchanged_decisions(tmp_path, monkeypatch, leak):
    compute = indicators.compute

    def reads_the_future(candles, spec):
        values = compute(candles, spec)
        correction = Decimal(len(candles)) if leak == "series_length" else candles[-1].close
        return [None if v is None else v + float(correction / 10**8) for v in values]

    monkeypatch.setattr(indicators, "compute", reads_the_future)
    source = data()
    body = spot(tmp_path, source)
    result = diagnose(tmp_path, body, source, future_from=4, drop=1)
    assert result["causality"] == "violation"
    check = result["truncation" if leak == "series_length" else "future"]
    assert check["first_index"] == 1
    assert check["changed_indicators"] > 0
    assert check["changed_decisions"] == 0


def test_too_short_for_a_common_warmup_is_unknown(tmp_path):
    source = data()
    result = diagnose(tmp_path, spot(tmp_path, source), source, future_from=2, drop=5)
    assert result["warmup"]["state"] == "unknown"
    assert result["warmup"]["compared"] == 0


@pytest.mark.parametrize("bad", ["time", "unchanged", "negative", "wrong_input", "bad_cut", "bad_drop"])
def test_unbound_or_impossible_perturbations_refuse(tmp_path, bad):
    source = data()
    body = spot(tmp_path, source)
    replacement = dict(source["candles"][2], close="90")
    if bad == "time":
        replacement["ts_ms"] = 5
    if bad == "unchanged":
        replacement = source["candles"][2]
    if bad == "negative":
        replacement["low"] = "-1"
    if bad == "wrong_input":
        source["candles"][0]["volume"] = "8"
    with pytest.raises(ValueError):
        diagnose(
            tmp_path,
            body,
            source,
            future_from=True if bad == "bad_cut" else 2,
            drop=0 if bad == "bad_drop" else 1,
            correction=replacement,
        )


def test_receiving_holdout_blocks_diagnostics(tmp_path):
    source = data()
    body = spot(tmp_path, source)
    record_holdout_lock(
        tmp_path,
        HoldoutLockKey(body["pack"]["id"], "kraken", "SUIUSD", "1h"),
        holdout_from_ms=1,
        holdout_to_ms=9_999_999,
        locked_at="2026-12-13T00:00:00Z",
        job_id="x",
        run_id=None,
    )
    with pytest.raises(LockedHoldoutOverlap):
        diagnose(tmp_path, body, source)


def test_one_corrected_close_catches_a_future_decision_read_before_the_correction(tmp_path, monkeypatch):
    compute = indicators.compute

    def leaks_next(candles, spec):
        values = compute(candles, spec)
        if len(candles) >= 4:
            values[2] = float(candles[3].close)
        return values

    monkeypatch.setattr(indicators, "compute", leaks_next)
    source = data()
    body = spot(tmp_path, source)
    correction = dict(source["candles"][3], close="99")
    result = diagnose(tmp_path, body, source, future_from=5, correction=correction)
    assert result["future"]["first_index"] is None
    assert result["before_correction"]["first_index"] == 2
    assert result["before_correction"]["changed_decisions"] == 1
    assert result["causality"] == "violation"
