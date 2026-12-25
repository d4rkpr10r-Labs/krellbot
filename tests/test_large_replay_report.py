"""One replay of the 10,000-frame recording, checked against its reference and bound to a clean commit and machine."""

import json
import os
import subprocess
import sys
import types

import pytest

from bench import large_replay as bench
from bench.runner import digest, fingerprint
from tests.test_prediction_large_recording import write_recording

COMMIT = "a" * 40
# The line the same route prints for 250 frames, less its seconds. A changed decision, account or model fails CI here.
# If they change on purpose, run `python -m bench.large_replay` too and update `REFERENCE` from its refusal.
SHORT = {
    "frames": 250,
    "levels_per_side": 50,
    "bytes": 2178012,
    "recording_sha256": "e66d888391952209e05d8cd0a519a3e2290d6fea8bbbf0618d2be1b618a043b8",
    "pack_sha256": "9bb3ec099ccbcd164acea8aa57f89e266d43b8489c132d2a9919ceced05ae096",
    "effective_pack_sha256": "9bb3ec099ccbcd164acea8aa57f89e266d43b8489c132d2a9919ceced05ae096",
    "metadata_sha256": "7342e7f1a300a6482e3a60607dda1e53e44c80af1c8169f24787ff0348fd7ee6",
    "scenario_sha256": "2cdb34a06ce95e87d62495b40c80d2bd2581fb8ed7d89adb6008c215fb8d951a",
    "ordered_decisions_sha256": "ffd260901e7b05061a27cef349ec342ee8a98c0e754080f4c83179787308f7d9",
    "cash_sha256": "0a57bc115504833009962d0734a2cf3b8b9dd5d9ffc50a34bdc41d48ae99caef",
}


def line(seconds=75.903):
    return {**bench.REFERENCE, "seconds": seconds}


@pytest.fixture
def workloads(monkeypatch):
    """Stand in for the 10,000-frame workload: record how it was called and print the reference line."""
    monkeypatch.setattr(bench, "revision", lambda: COMMIT)
    monkeypatch.setattr(bench, "check_code", lambda: None)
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


def test_the_real_route_prints_the_pinned_short_line_from_this_checkouts_code(tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE", "KRELLBOT_HOME"):
        monkeypatch.setenv(name, str(tmp_path))
    run = bench.capture(250)
    # No other home was created or written, and the caller's own setting is back.
    assert not list(tmp_path.iterdir()) and os.environ["KRELLBOT_HOME"] == str(tmp_path)
    assert set(run) == {*bench.REFERENCE, "seconds"}
    assert {key: value for key, value in run.items() if key != "seconds"} == SHORT
    # Only the strategy hashes stay the same whatever the number of frames.
    for key in ("levels_per_side", "pack_sha256", "effective_pack_sha256"):
        assert SHORT[key] == bench.REFERENCE[key]
    bench.check_code()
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


@pytest.fixture
def isolated_git(monkeypatch):
    """Neither the developer's global nor the system Git settings apply, in these commands or in the bench's own."""
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)


def tracked(root, *names):
    """A Git checkout at root whose index holds these files."""
    for name in names:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(b"")
    subprocess.check_output(["git", "init", "-q", str(root)])
    subprocess.check_output(["git", "-C", str(root), "add", *names])


def module(path):
    """A loaded module as the import system leaves it: a file, or only a search path for a namespace package."""
    loaded = types.ModuleType("loaded")
    if path is None:
        loaded.__path__ = []
    else:
        loaded.__file__ = str(path)
    return loaded


def test_every_loaded_engine_workload_bench_and_script_module_must_be_tracked_in_this_checkout(
    tmp_path, monkeypatch, isolated_git
):
    root, other = tmp_path / "checkout", tmp_path / "other"
    files = ("src/krellbot/__init__.py", "src/krellbot/api/predictions.py", "tests/test_prediction_large_recording.py")
    tracked(root, *files, "bench/runner.py", "scripts/freeze.py")
    monkeypatch.setattr(bench, "ROOT", root)
    own = {
        "krellbot": module(root / "src" / "krellbot" / "__init__.py"),
        "krellbot.api.predictions": module(root / "src" / "krellbot" / "api" / "predictions.py"),
        "tests": module(None),
        "tests.test_prediction_large_recording": module(root / "tests" / "test_prediction_large_recording.py"),
        "bench.runner": module(root / "bench" / "runner.py"),
        "scripts.freeze": module(root / "scripts" / "freeze.py"),
        "krellbotx": module(other / "krellbotx.py"),  # Another distribution, not the engine.
        "pytest": module(other / "pytest" / "__init__.py"),
    }
    bench.check_code(own)
    for name, path in (
        ("krellbot", other / "src" / "krellbot" / "__init__.py"),
        ("krellbot.api.predictions", root / "krellbot" / "api" / "predictions.py"),
        ("tests.test_prediction_large_recording", other / "tests" / "test_prediction_large_recording.py"),
        ("bench.runner", root / "src" / "bench" / "runner.py"),
        ("scripts.freeze", other / "scripts" / "freeze.py"),
        # An untracked or ignored file beside the tracked source, such as a sourceless package or an extension.
        ("krellbot.api.predictions", root / "src" / "krellbot" / "api" / "predictions" / "__init__.pyc"),
        ("krellbot.api.predictions", root / "src" / "krellbot" / "api" / "predictions.so"),
    ):
        with pytest.raises(ValueError, match=f"this checkout's own code: {name} loads from "):
            bench.check_code({**own, name: module(path)})
    built = types.ModuleType("krellbot.generated")  # Neither a file nor a package path.
    with pytest.raises(ValueError, match="krellbot.generated loads from None"):
        bench.check_code({**own, "krellbot.generated": built})


def test_a_link_counts_where_it_leads(tmp_path, monkeypatch, isolated_git):
    root, linked, other = tmp_path / "checkout", tmp_path / "linked", tmp_path / "other"
    tracked(root, "src/krellbot/__init__.py")
    tracked(linked, "src/README.md")
    other.joinpath("krellbot").mkdir(parents=True)
    try:
        (tmp_path / "alias").symlink_to(root, target_is_directory=True)
        (linked / "src" / "krellbot").symlink_to(other / "krellbot", target_is_directory=True)
    except OSError:
        pytest.skip("symlinks unavailable")
    # The checkout reached through another name is still this checkout.
    monkeypatch.setattr(bench, "ROOT", tmp_path / "alias")
    bench.check_code({"krellbot": module(root / "src" / "krellbot" / "__init__.py")})
    # A folder inside the checkout that leads elsewhere is elsewhere.
    monkeypatch.setattr(bench, "ROOT", linked)
    with pytest.raises(ValueError, match="this checkout's own code: krellbot loads from "):
        bench.check_code({"krellbot": module(linked / "src" / "krellbot" / "__init__.py")})


def test_another_copy_of_this_command_run_as_a_script_is_refused(tmp_path):
    copy = tmp_path / "bench" / "large_replay.py"
    copy.parent.mkdir()
    copy.write_bytes((bench.ROOT / "bench" / "large_replay.py").read_bytes())
    # Its imports resolve to this checkout, which would then name its own commit for the copy's code.
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(bench.ROOT / "src"), str(bench.ROOT)]))
    env.update(KRELLBOT_HOME=str(tmp_path / "home"), PYTHONDONTWRITEBYTECODE="1")
    # With -O the copy can only stop at a check: it refuses to replay without assertions.
    command = [sys.executable, "-O", str(copy), str(tmp_path / "receipt.json")]
    run = subprocess.run(command, env=env, capture_output=True, timeout=120, check=False)
    assert run.returncode == 1 and not (tmp_path / "receipt.json").exists()
    assert b"own code: bench.large_replay loads from " in run.stderr


def test_code_from_elsewhere_is_refused_before_and_after_the_replay_without_output(workloads, tmp_path, monkeypatch):
    output = tmp_path / "receipt.json"
    checks = []

    def check_code():
        checks.append(len(workloads))
        if len(checks) in (1, 3):
            raise ValueError("Run this checkout's own code")

    monkeypatch.setattr(bench, "check_code", check_code)
    for _ in range(2):
        with pytest.raises(ValueError, match="own code"):
            bench.write(output)
    # Refused once before any replay, then once after the replay that followed.
    assert checks == [0, 0, 1] and len(workloads) == 1 and not output.exists()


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


def test_validate_refuses_a_changed_link_digest_and_a_missing_or_extra_field(receipt):
    for field in ("workload_sha256", "machine_sha256", "ordered_event_sha256", "final_ledger_sha256"):
        with pytest.raises(ValueError):
            bench.validate(dict(receipt, **{field: "1" * 64}))
    for field in ("revision", "machine", "format", "run"):
        with pytest.raises(ValueError):
            bench.validate(dict(receipt, **{field: None}))
    for saved in ([], None, dict(receipt, home="private")):
        with pytest.raises(ValueError):
            bench.validate(saved)


def test_validate_cannot_tell_an_edited_revision_time_or_resealed_machine(receipt):
    # What the receipt cannot prove (ADR 1115): it is not signed, so consistent edits still validate.
    edited = json.loads(json.dumps(receipt))
    edited["revision"] = "b" * 40
    edited["run"]["seconds"] = 0.5
    edited["machine"].update(system="Darwin", processor="another computer", cpus=16)
    edited["machine_sha256"] = digest(edited["machine"])
    bench.validate(edited)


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


def test_only_the_top_of_a_checkout_where_git_can_see_every_change_names_its_commit(
    tmp_path, monkeypatch, isolated_git
):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args], text=True).strip()

    git("init", "-q")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Test")
    git("config", "core.autocrlf", "false")
    (tmp_path / ".gitignore").write_bytes(b"ignored/\n")
    (tmp_path / "source.py").write_bytes(b"value = 1\n")
    git("add", ".gitignore", "source.py")
    git("commit", "-qm", "source")
    monkeypatch.setattr(bench, "ROOT", tmp_path)
    (tmp_path / "ignored").mkdir()
    (tmp_path / "ignored" / "cache").write_bytes(b"ignored files do not count")
    assert bench.revision() == git("rev-parse", "HEAD")
    for change in ("untracked", "hidden untracked", "modified", "staged", "assume-unchanged", "skip-worktree"):
        if change.endswith("untracked"):
            if change == "hidden untracked":
                git("config", "status.showUntrackedFiles", "no")
            (tmp_path / "source").mkdir()
            (tmp_path / "source" / "__init__.py").write_bytes(b"value = 'shadow'\n")
        else:
            if change in ("assume-unchanged", "skip-worktree"):
                git("update-index", "--" + change, "source.py")
            (tmp_path / "source.py").write_bytes(b"value = 2\n")
            if change == "staged":
                git("add", "source.py")
        with pytest.raises(ValueError, match="clean Git checkout"):
            bench.revision()
        if change in ("assume-unchanged", "skip-worktree"):
            git("update-index", "--no-" + change, "source.py")
        if change == "hidden untracked":
            git("config", "--unset-all", "status.showUntrackedFiles")
        git("reset", "-q", "--hard")
        git("clean", "-qfd")
        assert bench.revision() == git("rev-parse", "HEAD")
    # A folder inside another checkout, such as an exported copy, is not a checkout of its own.
    monkeypatch.setattr(bench, "ROOT", tmp_path / "ignored")
    with pytest.raises(ValueError, match="clean Git checkout"):
        bench.revision()
    # A linked worktree is, unless Git is pointed at another working tree.
    git("worktree", "add", "-q", "--detach", str(tmp_path / "ignored" / "linked"))
    monkeypatch.setattr(bench, "ROOT", tmp_path / "ignored" / "linked")
    assert bench.revision() == git("rev-parse", "HEAD")
    monkeypatch.setenv("GIT_DIR", str(tmp_path / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(tmp_path))
    with pytest.raises(ValueError, match="clean Git checkout"):
        bench.revision()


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


def test_a_missing_output_folder_is_refused_before_the_replay(workloads, tmp_path):
    with pytest.raises(FileNotFoundError, match="folder"):
        bench.write(tmp_path / "missing" / "receipt.json")
    assert not workloads and not (tmp_path / "missing").exists()


def test_missing_host_dimensions_cannot_be_resealed(receipt):
    host = dict(receipt["machine"])
    host.pop("arch")
    with pytest.raises(ValueError, match="machine"):
        bench.validate(dict(receipt, machine=host, machine_sha256=digest(host)))
