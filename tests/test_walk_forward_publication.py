"""Publication refuses a change both walk-forward workers share, which the pair check alone accepts."""

import json
import sys
from pathlib import Path

import pytest

from bench import walk_forward
from bench.runner import digest

REPORT = Path(__file__).resolve().parents[1] / "bench" / "walk-forward.json"


@pytest.fixture
def pair():
    return json.loads(REPORT.read_bytes())


def publish(monkeypatch, output, pair):
    """Run the real ``main`` with ``pair`` standing in for the two measured jobs, its machine and its revision."""
    monkeypatch.setattr(walk_forward, "measure", lambda home, workers: pair["runs"][workers - 1])
    monkeypatch.setattr(walk_forward, "fingerprint", lambda _: pair["machine"])
    monkeypatch.setattr(walk_forward.subprocess, "check_output", lambda *args, **kwargs: pair["revision"] + "\n")
    monkeypatch.setattr(sys, "argv", ["bench.walk_forward", str(output)])
    walk_forward.main()


@pytest.mark.parametrize(
    "field",
    [
        "fills",
        "workload_sha256",
        "ordered_event_sha256",
        "final_ledger_sha256",
        "fills_sha256",
        "receipt_sha256",
        "study_sha256",
    ],
)
def test_both_workers_drifting_together_cannot_publish(tmp_path, monkeypatch, pair, field):
    output = tmp_path / "result.json"
    expected, drifted = pair["runs"][0][field], 41023 if field == "fills" else "0" * 64
    for row in pair["runs"]:
        row[field] = drifted
    walk_forward.validate(pair)  # The two workers still agree, so the pair check alone passes.
    with pytest.raises(ValueError, match=f"reference drift in {field}: got {drifted}, expected {expected}$"):
        publish(monkeypatch, output, pair)
    assert not output.exists()


def test_saved_report_recheck_accepts_the_recorded_pair_and_keeps_the_pair_check(pair):
    walk_forward.validate_for_publication(pair)
    pair["runs"][1]["trials"] -= 1
    with pytest.raises(ValueError, match="Invalid run"):
        walk_forward.validate_for_publication(pair)


def test_another_machine_revision_and_durations_still_publish(tmp_path, monkeypatch, pair):
    output = tmp_path / "result.json"
    pair["machine"]["processor"] = "another host"
    pair["revision"] = "a" * 40
    for row in pair["runs"]:
        row.update(machine_sha256=digest(pair["machine"]), elapsed_ns=row["elapsed_ns"] + 100)
    publish(monkeypatch, output, pair)
    assert json.loads(output.read_bytes()) == pair


@pytest.mark.parametrize("saved", [[], "expanded-walk-forward-v1", None])
def test_saved_report_recheck_refuses_a_file_that_is_not_a_report(saved):
    with pytest.raises(ValueError, match="Not an expanded walk-forward report"):
        walk_forward.validate_for_publication(saved)
