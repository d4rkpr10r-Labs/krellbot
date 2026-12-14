"""The unchanged recording workload produces a machine-bound evidence file."""

import json
from copy import deepcopy

import pytest

from bench import large_replay as bench


@pytest.fixture
def observed(monkeypatch):
    monkeypatch.setattr(bench, "revision", lambda: "a" * 40)
    calls = []

    def workload(home, count):
        assert not list(home.iterdir())
        calls.append((home, count))
        print(json.dumps({**bench.reference(), "seconds": 2.51}))

    monkeypatch.setattr(bench.source, "workload", workload)
    result = bench.report()
    assert len(calls) == 1 and calls[0][1] == 10_000 and not calls[0][0].exists()
    return result


def test_capture_uses_real_authenticated_route_and_refuses_short_run():
    smaller = bench.capture(250)
    assert smaller["frames"] == 250
    assert smaller["levels_per_side"] == 50 and smaller["bytes"] > 2 * 1024**2
    assert len([k for k in smaller if k.endswith("_sha256")]) == 7
    with pytest.raises(ValueError, match="workload"):
        bench.document(smaller, "a" * 40, bench.machine())


def test_carries_machine_and_exact_ordered_decisions_and_account(observed):
    assert observed["format"] == "krellbot.large-replay.v1"
    assert observed["revision"] == "a" * 40
    assert observed["machine_sha256"] == bench.digest(observed["machine"])
    assert observed["workload_sha256"] == bench.digest(bench.inputs())
    assert observed["ordered_event_sha256"] == observed["run"]["ordered_decisions_sha256"]
    assert observed["final_ledger_sha256"] == observed["run"]["cash_sha256"]
    assert observed["run"]["seconds"] == 2.51
    bench.validate(json.loads(json.dumps(observed)))


def test_edited_link_or_machine_does_not_validate(observed):
    for field in ("workload_sha256", "machine_sha256", "ordered_event_sha256", "final_ledger_sha256"):
        with pytest.raises(ValueError):
            bench.validate(dict(observed, **{field: "1" * 64}))
    for field in ("revision", "machine", "format"):
        with pytest.raises(ValueError):
            bench.validate(dict(observed, **{field: None}))


def test_every_hash_count_and_size_must_match_original_workload(observed):
    for key in bench.reference():
        bad = deepcopy(observed)
        bad["run"][key] = "0" * 64 if key.endswith("_sha256") else 0
        with pytest.raises(ValueError, match="workload"):
            bench.validate(bad)
    bad = deepcopy(observed)
    bad["run"]["path"] = "private"
    with pytest.raises(ValueError):
        bench.validate(bad)


@pytest.mark.parametrize("invalid", [-1, True, 0, None, float("inf"), float("nan")])
def test_invalid_clock_rejected(observed, invalid):
    observed["run"]["seconds"] = invalid
    with pytest.raises(ValueError, match="timing"):
        bench.validate(observed)


def test_changed_revision_or_failed_workload_never_writes_output(observed, tmp_path, monkeypatch):
    output = tmp_path / "result.json"
    monkeypatch.setattr(bench, "revision", iter(["a" * 40, "b" * 40]).__next__)
    with pytest.raises(ValueError, match="changed"):
        bench.write(output)
    assert not output.exists()
    monkeypatch.setattr(bench, "revision", lambda: "a" * 40)
    monkeypatch.setattr(bench.source, "workload", lambda *_: print("{}"))
    with pytest.raises(ValueError):
        bench.write(output)
    assert not output.exists()


def test_output_is_exclusive_and_reopens(observed, tmp_path):
    path = tmp_path / "report.json"
    bench.write(path)
    assert json.loads(path.read_bytes()) == observed
    with pytest.raises(FileExistsError):
        bench.write(path)
    assert json.loads(path.read_bytes()) == observed


def test_missing_host_dimensions_cannot_be_resealed(observed):
    host = dict(observed["machine"])
    host.pop("arch")
    with pytest.raises(ValueError, match="machine"):
        bench.validate(dict(observed, machine=host, machine_sha256=bench.digest(host)))
