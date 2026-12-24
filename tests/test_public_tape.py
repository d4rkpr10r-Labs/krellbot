"""Portable evidence for the published paper workload."""

import json
from copy import deepcopy
from decimal import Decimal

import pytest

from bench.runner import digest
from bench.tape import FIXTURES, load, observe, report, validate
from krellbot.application.research import ResearchRequest, ResearchService, fills_to_json


def test_public_tape_matches_research_and_has_a_reconciled_entry_stop(home):
    tape = load()
    run = observe(tape, clock=iter([7, 20]).__next__)
    assert run["engine_ns"] == 13
    assert run["event_count"] == 24
    expected = json.loads((FIXTURES / "reference.json").read_text())
    assert {key: run[key] for key in expected} == expected
    request = ResearchRequest(
        pack_path=FIXTURES / "strategy.json",
        dataset_csv=FIXTURES / "hourly.csv",
        venue="kraken",
        starting_cash=Decimal(1000),
        fee_bps=10,
        slippage_bps=5,
        slippage_mult=1.0,
    )
    actual = ResearchService(home).run(request)
    assert actual.ok
    assert digest(actual.legacy_receipt) == run["receipt_sha256"]
    assert digest(fills_to_json(actual.fills)) == run["fills_sha256"]
    assert any(len(legs) == 2 and legs[-1]["is_stop"] for legs in actual.fills.values())
    assert digest(actual.detail["trace"]) == run["ordered_event_sha256"]


def test_every_tape_timing_must_have_current_evidence_and_machine():
    output = report("fixture", clock=iter(range(60)).__next__)
    assert len(output["runs"]) == 30
    validate(output)
    for key in (
        "ordered_event_sha256",
        "final_ledger_sha256",
        "ordered_decision_sha256",
        "cash_history_sha256",
        "fills_sha256",
        "receipt_sha256",
        "workload_sha256",
        "machine_sha256",
    ):
        for value in ("0" * 64, None):
            changed = deepcopy(output)
            changed["runs"][5][key] = value
            with pytest.raises(ValueError, match=key):
                validate(changed)
    changed = deepcopy(output)
    for row in changed["runs"]:
        row["final_ledger_sha256"] = "1" * 64
    with pytest.raises(ValueError, match="ledger"):
        validate(changed)


def test_modified_inputs_and_backwards_or_missing_time_are_not_benchmarks(tmp_path):
    for source in FIXTURES.iterdir():
        if source.is_file():
            (tmp_path / source.name).write_bytes(source.read_bytes())
    tape = tmp_path / "hourly.csv"
    data = tape.read_bytes().splitlines(keepends=True)
    data[4], data[5] = data[5], data[4]
    tape.write_bytes(b"".join(data))
    with pytest.raises(ValueError, match="workload"):
        load(tmp_path)
    with pytest.raises(ValueError, match="clock"):
        observe(load(), clock=iter([2, 1]).__next__)
    result = report("fixture", clock=iter(range(60)).__next__)
    result["runs"][0].pop("engine_ns")
    with pytest.raises(ValueError, match="engine_ns"):
        validate(result)


def test_ns20_summary_refuses_dangling_timings():
    from bench.runner import ROOT, summary

    for key in ("ordered_event_sha256", "final_ledger_sha256", "fills_sha256", "receipt_sha256"):
        runs = json.loads((ROOT / "bench/smoke.json").read_text())["runs"]
        runs[0][key] = ""
        with pytest.raises(ValueError, match=key):
            summary(runs)


def test_unversioned_or_unidentified_tape_result_is_not_evidence():
    output = report("fixture", clock=iter(range(60)).__next__)
    for key, value in (("format", "unknown"), ("revision", ""), ("machine", {})):
        with pytest.raises(ValueError):
            validate(dict(output, **{key: value}))


def test_boolean_is_not_a_sample_ordinal():
    output = report("fixture", clock=iter(range(60)).__next__)
    output["runs"][0]["sample"] = False
    with pytest.raises(ValueError, match="sample order"):
        validate(output)


def test_measured_spot_tape_report_matches_published_workload():
    measured = json.loads((FIXTURES / "report.json").read_bytes())
    validate(measured)
    assert len(measured["revision"]) == 40
