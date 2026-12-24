"""New timing evidence must share an execution with the two-engine proof."""

import json
from copy import deepcopy

import pytest

from bench import conformance, spot_report, tape
from bench.runner import digest


@pytest.fixture
def evidence(monkeypatch):
    monkeypatch.setattr(spot_report, "revision", lambda: "a" * 40)
    return spot_report.report()


def test_report_keeps_both_v1_artifacts_and_binds_each_timing(evidence):
    assert evidence["format"] == "krellbot.spot-execution.v1"
    proof = evidence["conformance"]
    assert proof == json.loads((tape.FIXTURES / "conformance.json").read_bytes())
    assert proof["speed_comparison"] == "not_measured"
    timed = evidence["timing"]
    tape.validate(timed)
    assert evidence["revision"] == timed["revision"] == "a" * 40
    assert digest(timed["machine"]) == evidence["machine_sha256"]
    assert len(timed["runs"]) == 30
    for row in timed["runs"]:
        assert row["machine_sha256"] == evidence["machine_sha256"]
        assert {k: row[k] for k in proof["native"]} == proof["native"] == proof["independent"]
    spot_report.validate(json.loads(json.dumps(evidence)))


@pytest.mark.parametrize("key", ["ordered_event_sha256", "final_ledger_sha256", "workload_sha256", "fill_count"])
def test_false_agreement_cannot_start_timing(monkeypatch, key):
    proof = conformance.report()
    proof["independent"][key] = 9 if key == "fill_count" else "0" * 64
    monkeypatch.setattr(conformance, "report", lambda: proof)
    monkeypatch.setattr(spot_report, "revision", lambda: "b" * 40)
    monkeypatch.setattr(tape, "report", lambda revision: pytest.fail("started before checking both interpreters"))
    with pytest.raises(ValueError, match="conformance"):
        spot_report.report()


def test_rejects_relabelled_or_damaged_run(evidence):
    for key, value in [("revision", "c" * 40), ("machine_sha256", "e" * 64), ("format", "obsolete")]:
        with pytest.raises(ValueError):
            spot_report.validate(dict(evidence, **{key: value}))
    for section, key in [("timing", "revision"), ("conformance", "speed_comparison")]:
        bad = deepcopy(evidence)
        bad[section][key] = "incorrect"
        with pytest.raises(ValueError):
            spot_report.validate(bad)
    bad = deepcopy(evidence)
    bad["timing"]["runs"][29]["receipt_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="receipt"):
        spot_report.validate(bad)


def test_changed_checkout_or_machine_cannot_publish(monkeypatch, tmp_path):
    target = tmp_path / "report.json"
    monkeypatch.setattr(spot_report, "revision", iter(["a" * 40, "b" * 40]).__next__)
    with pytest.raises(ValueError, match="changed"):
        spot_report.write(target)
    assert not target.exists()
    monkeypatch.setattr(spot_report, "revision", lambda: "a" * 40)
    monkeypatch.setattr(spot_report, "fingerprint", lambda _runtime: {"arch": "different"})
    with pytest.raises(ValueError, match="machine"):
        spot_report.write(target)
    assert not target.exists()


def test_never_overwrite_a_report(tmp_path, monkeypatch):
    monkeypatch.setattr(spot_report, "revision", lambda: "a" * 40)
    output = tmp_path / "result.json"
    spot_report.write(output)
    original = output.read_bytes()
    spot_report.validate(json.loads(original))
    with pytest.raises(FileExistsError):
        spot_report.write(output)
    assert output.read_bytes() == original
