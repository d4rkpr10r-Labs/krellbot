"""One replay of the 10,000-frame recording, checked against its reference and bound to a clean commit and machine."""

import json
import os
import subprocess

import pytest

from bench import large_replay as bench
from bench.runner import digest, fingerprint
from tests.test_prediction_large_recording import write_recording

COMMIT = "a" * 40


def line(seconds=75.903):
    return {**bench.REFERENCE, "seconds": seconds}


@pytest.fixture
def workloads(monkeypatch):
    """Stand in for the 10,000-frame workload: record how it was called and print the reference line."""
    monkeypatch.setattr(bench, "revision", lambda: COMMIT)
    calls = []

    def workload(home, count, *, compare=True):
        assert not list(home.iterdir())
        calls.append({"home": home, "count": count, "compare": compare, "env": os.environ.get("KRELLBOT_HOME")})
        print(json.dumps(line()))

    monkeypatch.setattr(bench.source, "workload", workload)
    return calls


@pytest.fixture
def receipt(workloads):
    return bench.report()


def test_runs_the_module_command_workload_once_in_a_new_home_it_then_removes(workloads, tmp_path, monkeypatch):
    monkeypatch.setenv("KRELLBOT_HOME", str(tmp_path))
    bench.report()
    [call] = workloads
    # As `python -m tests.test_prediction_large_recording` does: 10,000 frames, without a second full small read.
    assert (call["count"], call["compare"]) == (10_000, False)
    assert call["env"] == str(call["home"]) and not call["home"].exists()
    assert os.environ["KRELLBOT_HOME"] == str(tmp_path)


def test_the_real_route_prints_every_reference_field_and_a_short_run_is_refused(tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE", "KRELLBOT_HOME"):
        monkeypatch.setenv(name, str(tmp_path))
    run = bench.capture(250)
    # No other home was created or written, and the caller's own setting is back.
    assert not list(tmp_path.iterdir()) and os.environ["KRELLBOT_HOME"] == str(tmp_path)
    assert set(run) == {*bench.REFERENCE, "seconds"} and run["frames"] == 250
    # Only the strategy hashes stay the same whatever the number of frames.
    for key in ("levels_per_side", "pack_sha256", "effective_pack_sha256"):
        assert run[key] == bench.REFERENCE[key]
    with pytest.raises(ValueError, match="reference drift in frames: got 250, expected 10000$"):
        bench.document(run, COMMIT, fingerprint(bench.UNUSED))


def test_the_command_uploads_a_recording_of_the_reference_size():
    class Count:
        size = 0

        def write(self, data):
            self.size += len(data)

    upload = Count()
    write_recording(upload, bench.FRAMES)
    assert upload.size == bench.REFERENCE["bytes"]


def test_receipt_names_commit_machine_workload_and_the_replays_own_result_hashes(receipt):
    machine = fingerprint(bench.UNUSED)
    assert receipt == {
        "format": "krellbot.large-replay.v1",
        "revision": COMMIT,
        "machine": machine,
        "machine_sha256": digest(machine),
        "workload_sha256": digest({k: v for k, v in bench.REFERENCE.items() if k not in bench.RESULT}),
        "ordered_event_sha256": bench.REFERENCE["ordered_decisions_sha256"],
        "final_ledger_sha256": bench.REFERENCE["cash_sha256"],
        "run": line(),
    }
    bench.validate(json.loads(json.dumps(receipt)))


def test_an_edited_link_machine_or_format_does_not_validate(receipt):
    for field in ("workload_sha256", "machine_sha256", "ordered_event_sha256", "final_ledger_sha256"):
        with pytest.raises(ValueError):
            bench.validate(dict(receipt, **{field: "1" * 64}))
    for field in ("revision", "machine", "format", "run"):
        with pytest.raises(ValueError):
            bench.validate(dict(receipt, **{field: None}))
    for saved in ([], None, dict(receipt, home="private")):
        with pytest.raises(ValueError):
            bench.validate(saved)


@pytest.mark.parametrize("field", list(bench.REFERENCE))
def test_a_run_that_differs_from_the_reference_is_refused_by_field(field):
    expected = bench.REFERENCE[field]
    for changed in (0 if type(expected) is int else "0" * 64, float(expected) if type(expected) is int else None):
        with pytest.raises(ValueError, match=f"reference drift in {field}: got {changed}, expected {expected}$"):
            bench.document(dict(line(), **{field: changed}), COMMIT, fingerprint(bench.UNUSED))


@pytest.mark.parametrize("run", [{**line(), "path": "private"}, {k: v for k, v in line().items() if k != "bytes"}, {}])
def test_a_line_with_other_fields_is_not_a_run(run):
    with pytest.raises(ValueError, match="Not a large replay run"):
        bench.document(run, COMMIT, fingerprint(bench.UNUSED))


@pytest.mark.parametrize("invalid", [-1, True, 0, None, "1", float("inf"), float("nan")])
def test_invalid_clock_rejected(invalid):
    with pytest.raises(ValueError, match="timing"):
        bench.document(line(invalid), COMMIT, fingerprint(bench.UNUSED))


def test_only_a_checkout_with_nothing_changed_or_untracked_names_its_commit(tmp_path, monkeypatch):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args], text=True).strip()

    git("init", "-q")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Test")
    (tmp_path / ".gitignore").write_bytes(b"ignored/\n")
    (tmp_path / "source.py").write_bytes(b"value = 1\n")
    git("add", ".gitignore", "source.py")
    git("commit", "-qm", "source")
    monkeypatch.setattr(bench, "ROOT", tmp_path)
    (tmp_path / "ignored").mkdir()
    (tmp_path / "ignored" / "cache").write_bytes(b"ignored files do not count")
    assert bench.revision() == git("rev-parse", "HEAD")
    for change in ("untracked", "modified", "staged"):
        if change == "untracked":
            (tmp_path / "new").mkdir()
            (tmp_path / "new" / "file.py").write_bytes(b"")
        else:
            (tmp_path / "source.py").write_bytes(b"value = 2\n")
            if change == "staged":
                git("add", "source.py")
        with pytest.raises(ValueError, match="clean Git checkout"):
            bench.revision()
        git("reset", "-q", "--hard")
        git("clean", "-qfd")
        assert bench.revision() == git("rev-parse", "HEAD")


def test_a_changed_checkout_or_machine_is_refused_before_and_after_the_replay_without_output(
    workloads, tmp_path, monkeypatch
):
    output = tmp_path / "receipt.json"

    def changed():
        raise ValueError("Run from a clean Git checkout")

    monkeypatch.setattr(bench, "revision", changed)
    with pytest.raises(ValueError, match="clean Git checkout"):
        bench.write(output)
    assert not workloads and not output.exists()
    monkeypatch.setattr(bench, "revision", iter([COMMIT, "b" * 40]).__next__)
    with pytest.raises(ValueError, match="changed during the replay"):
        bench.write(output)
    monkeypatch.setattr(bench, "revision", lambda: COMMIT)
    hosts = iter([{"processor": "first"}, {"processor": "second"}])
    monkeypatch.setattr(bench, "fingerprint", lambda _: next(hosts))
    with pytest.raises(ValueError, match="changed during the replay"):
        bench.write(output)
    assert len(workloads) == 2 and not output.exists()


def test_a_failed_workload_line_never_writes_output(workloads, tmp_path, monkeypatch):
    output = tmp_path / "receipt.json"
    monkeypatch.setattr(bench.source, "workload", lambda *_, **__: print("{}"))
    with pytest.raises(ValueError, match="Not a large replay run"):
        bench.write(output)
    assert not output.exists()


def test_output_is_exclusive_and_reopens(workloads, tmp_path):
    path = tmp_path / "receipt.json"
    bench.write(path)
    saved = json.loads(path.read_bytes())
    bench.validate(saved)
    with pytest.raises(FileExistsError):
        bench.write(path)
    # The refusal comes before a second replay, and the first receipt is kept.
    assert len(workloads) == 1 and json.loads(path.read_bytes()) == saved


def test_missing_host_dimensions_cannot_be_resealed(receipt):
    host = dict(receipt["machine"])
    host.pop("arch")
    with pytest.raises(ValueError, match="machine"):
        bench.validate(dict(receipt, machine=host, machine_sha256=digest(host)))
