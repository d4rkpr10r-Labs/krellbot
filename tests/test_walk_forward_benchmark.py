"""Bounded serial smoke and negative gates for the expanded walk-forward workload."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from krellbot.backtest import receipt

REPORT = Path(__file__).resolve().parents[1] / "bench" / "walk-forward.json"


def test_actual_smoke_observes_each_trial_and_selected_run(tmp_path, monkeypatch):
    from bench.walk_forward import measure

    # A receipt names the engine version. Fix it so a release does not move the receipt hash below.
    monkeypatch.setattr(receipt, "ENGINE_VERSION", "0.0.0-test")
    row = measure(tmp_path, 1, smoke=True)
    assert row["trials"] == 8 and row["out_of_sample"] == 1
    assert row["fills"] == 84 and row["processes"] == 1
    assert row["ordered_event_sha256"] == "9c6016f34c8f9193e91fa00cf67fec54827662f059e87247aeb2d8441bb87b3a"
    assert row["final_ledger_sha256"] == "1552f5524340bb3c533c1edc7a765e5cd2ff689a5cb9c3f8974715a72a5be4cc"
    assert row["fills_sha256"] == "3e427453c1692d0fc996bf9e640850e914453c82f7e3fc7fe9ddcbf529360616"
    assert row["receipt_sha256"] == "94a6ee6b51ebc71688dc0bd0bacbfcf25494b38cfaec56048c2e6de4662a5502"
    for field in ("receipt_sha256", "ordered_event_sha256", "fills_sha256", "final_ledger_sha256", "study_sha256"):
        assert len(row[field]) == 64


def test_comparison_refuses_incomplete_or_inconsistent_evidence():
    from bench.walk_forward import validate

    machine = {"python": "fixture"}
    from bench.runner import digest

    row = {
        "workers": 1,
        "processes": 1,
        "elapsed_ns": 123,
        "machine_sha256": digest(machine),
        "trials": 4096,
        "out_of_sample": 16,
        "fills": 100,
        "workload_sha256": "a" * 64,
        **{
            field: "f" * 64
            for field in (
                "receipt_sha256",
                "ordered_event_sha256",
                "fills_sha256",
                "final_ledger_sha256",
                "study_sha256",
            )
        },
    }
    report = {
        "format": "expanded-walk-forward-v1",
        "revision": "0" * 40,
        "machine": machine,
        "runs": [row, {**row, "workers": 2, "processes": 2}],
    }
    validate(report)
    for key, invalid in (
        ("machine_sha256", "b" * 64),
        ("trials", 4095),
        ("out_of_sample", 15),
        ("processes", 1),
        ("ordered_event_sha256", "b" * 64),
        ("study_sha256", "b" * 64),
        ("elapsed_ns", False),
        ("fills", 101),
        ("receipt_sha256", 7),
        ("speedup", 1.6),
    ):
        altered = deepcopy(report)
        altered["runs"][1][key] = invalid
        with pytest.raises(ValueError):
            validate(altered)
    for key, invalid in (("format", "expanded-walk-forward-v0"), ("revision", "HEAD"), ("home", "/home/someone")):
        with pytest.raises(ValueError):
            validate({**report, key: invalid})
    for runs in (report["runs"][:1], report["runs"][::-1], report["runs"] + report["runs"][1:]):
        with pytest.raises(ValueError):
            validate({**report, "runs": runs})
    altered = deepcopy(report)
    del altered["runs"][0]["fills_sha256"]
    with pytest.raises(ValueError):
        validate(altered)


def test_windows_newline_translation_cannot_change_benchmark_input(tmp_path, monkeypatch):
    from bench.walk_forward import workload

    write = Path.write_text

    def windows(path, data, *args, **kwargs):
        if kwargs.get("newline") is None:
            data = data.replace("\n", "\r\n")
        return write(path, data, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", windows)
    workload(tmp_path, True)
    assert b"\r" not in (tmp_path / "bars.csv").read_bytes()


def test_measured_pair_passes_all_production_gates():
    from bench.walk_forward import validate

    report = json.loads(REPORT.read_bytes())
    assert report["format"] == "expanded-walk-forward-v1"
    validate(report)


def test_recorded_pair_measured_this_workload_and_names_no_local_path(tmp_path):
    from bench.walk_forward import workload

    report = json.loads(REPORT.read_bytes())
    _payload, identity = workload(tmp_path, False)
    assert [run["workload_sha256"] for run in report["runs"]] == [identity, identity]
    # The fingerprint names hardware and software versions, never a path or a home directory.
    text = json.dumps(report)
    assert not any(mark in text for mark in ("/", "\\\\", "~", "home", "Users"))
