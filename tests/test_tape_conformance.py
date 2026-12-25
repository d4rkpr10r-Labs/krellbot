"""Cross-engine proof must account for every decision and accounting leg."""

import inspect
import json
from copy import deepcopy

import pytest

from bench import independent_spot
from bench.conformance import compare, report
from bench.tape import FIXTURES


def test_independent_engine_and_current_engine_agree_on_public_inputs():
    outcome = report()
    assert outcome["state"] == "conformant"
    assert outcome["speed_comparison"] == "not_measured"
    assert outcome["differences"] == []
    assert outcome["native"] == outcome["independent"]
    assert outcome["native"]["event_count"] == 24
    assert outcome["native"]["fill_count"] == 10
    assert "from krellbot" not in inspect.getsource(independent_spot)
    assert "from bench" not in inspect.getsource(independent_spot)


def test_same_candle_entry_and_stop_and_gap_through_stop_are_in_order():
    tape = independent_spot.replay(FIXTURES)
    assert [leg["side"] for leg in tape["fills"]["1704078000000"]] == ["buy", "sell"]
    assert tape["fills"]["1704078000000"][1]["is_stop"]
    assert tape["ledger"][3][2] == "0"
    gap = tape["fills"]["1704114000000"][0]
    assert gap["is_stop"] and gap["price"] == "87.95600"
    assert tape["decisions"][-1][2] == "entry" and tape["ledger"][-1][2] == "0"
    assert tape["ledger"][-1][1] == "875.545803303446260"


def test_changed_digest_or_missing_field_never_passes():
    expected = report()["native"]
    for name in expected:
        altered = deepcopy(expected)
        altered.pop(name)
        assert compare(expected, altered)["state"] == "incomplete"
        altered[name] = "0" * 64 if name.endswith("_sha256") else expected[name] + 1
        result = compare(expected, altered)
        assert result["state"] != "conformant"
        assert name in result["differences"]
    assert compare({}, {})["state"] == "incomplete"
    invalid = dict.fromkeys(expected, "")
    assert compare(invalid, invalid)["state"] == "incomplete"


def test_changed_default_strategy_is_refused_before_replay(tmp_path):
    for name in ("hourly.csv", "strategy.json", "scenario.json"):
        (tmp_path / name).write_bytes((FIXTURES / name).read_bytes())
    spec = tmp_path / "strategy.json"
    changed = json.loads(spec.read_text())
    changed["indicators"]["sma2"]["len"] = 3
    spec.write_text(json.dumps(changed))
    with pytest.raises(ValueError, match="workload"):
        independent_spot.replay(tmp_path)


def test_missing_report_and_bogus_matching_values_are_not_evidence():
    valid = report()["native"]
    assert compare(None, valid)["state"] == "incomplete"
    assert compare(valid, [])["state"] == "incomplete"
    fake = dict(valid, event_count=True)
    assert compare(fake, fake)["state"] == "incomplete"
    fake = dict(valid, workload_sha256="0" * 64)
    assert compare(fake, fake)["state"] == "different_workload"


def test_report_is_reproducible_with_an_isolated_standard_library():
    import subprocess
    import sys

    result = json.loads(subprocess.check_output([sys.executable, "-I", "-S", independent_spot.__file__]))
    published = json.loads((FIXTURES / "conformance.json").read_bytes())
    assert result == published["independent"]
    assert published == report()


@pytest.mark.parametrize("key", ["final_ledger_sha256", "fill_count"])
def test_identical_drift_in_both_interpreters_still_fails_the_public_contract(key):
    altered = report()["native"]
    altered[key] = 9 if key == "fill_count" else "0" * 64
    result = compare(altered, altered)
    assert result["state"] == "reference_drift"
    assert key in result["differences"]


def test_portable_decimal_context_preserves_receipts_under_low_caller_precision(monkeypatch):
    import decimal

    # Python 3.10's localcontext accepts a context, without context attributes as keywords.
    def compatible_context(ctx=None):
        return decimal.localcontext(ctx)

    monkeypatch.setattr(independent_spot, "localcontext", compatible_context)
    with decimal.localcontext(decimal.Context(prec=5)):
        assert independent_spot.replay(FIXTURES)["ledger"][-1][1] == "875.545803303446260"
        assert decimal.getcontext().prec == 5
