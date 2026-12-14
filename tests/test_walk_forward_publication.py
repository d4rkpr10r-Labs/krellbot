"""Publication checks against the recorded 16-fold study, distinct from pair consistency."""

import json
import sys
from pathlib import Path

import pytest

from bench import walk_forward
from bench.runner import digest


@pytest.fixture
def pair():
    return json.loads((Path(__file__).parents[1] / "bench/walk-forward.json").read_bytes())


def publish(monkeypatch, path, pair):
    monkeypatch.setattr(walk_forward, "measure", lambda home, workers: pair["runs"][workers - 1])
    monkeypatch.setattr(walk_forward, "fingerprint", lambda _: pair["machine"])
    monkeypatch.setattr(sys, "argv", ["bench.walk_forward", str(path)])
    walk_forward.main()


@pytest.mark.parametrize(
    "field",
    [
        "workload_sha256",
        "ordered_event_sha256",
        "final_ledger_sha256",
        "fills_sha256",
        "receipt_sha256",
        "study_sha256",
        "fills",
    ],
)
def test_both_workers_drifting_together_cannot_publish(tmp_path, monkeypatch, pair, field):
    output = tmp_path / "result.json"
    for row in pair["runs"]:
        row[field] = 41023 if field == "fills" else "0" * 64
    walk_forward.validate(pair)  # Equal, internally consistent workers alone cannot prove conformance.
    with pytest.raises(ValueError, match=field):
        publish(monkeypatch, output, pair)
    assert not output.exists()


def test_recheck_accepts_original_and_preserves_pair_validation(pair):
    walk_forward.validate_for_publication(pair)
    pair["runs"][1]["trials"] -= 1
    with pytest.raises(ValueError):
        walk_forward.validate_for_publication(pair)


def test_portable_pins_allow_another_machine_revision_and_durations(tmp_path, monkeypatch, pair):
    output = tmp_path / "result.json"
    pair["machine"]["processor"] = "another host"
    for row in pair["runs"]:
        row.update(machine_sha256=digest(pair["machine"]), elapsed_ns=row["elapsed_ns"] + 100)
    publish(monkeypatch, output, pair)
    saved = output.read_bytes()
    report = json.loads(saved)
    assert report["runs"] == pair["runs"]
    report["revision"] = "a" * 40
    walk_forward.validate_for_publication(report)
    with pytest.raises(SystemExit):
        publish(monkeypatch, output, pair)
    assert output.read_bytes() == saved


@pytest.mark.parametrize("field", ["format", "revision", "machine"])
def test_published_measurement_requires_a_recognizable_source(pair, field):
    pair[field] = ""
    if field == "machine":
        for row in pair["runs"]:
            row["machine_sha256"] = digest(pair["machine"])
    with pytest.raises(ValueError):
        walk_forward.validate_for_publication(pair)
