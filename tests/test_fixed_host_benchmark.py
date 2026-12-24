"""Synthetic orchestration checks. Never time or substitute a workstation in the actual runner."""

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from bench import runner

CANDIDATE = "a" * 40


def paired():
    from bench import fixed_host as host

    def synthetic(revision, elapsed):
        staged = json.loads((runner.ROOT / "bench/stages-smoke.json").read_bytes())
        staged["revision"] = revision
        staged["runs"] = [dict(row, pair=i, run_ms=elapsed, detail_ms=245) for i in range(30) for row in staged["runs"]]
        staged["summary"] = runner.summary(staged["runs"])
        return staged

    return synthetic(host.CONTROL, 80000), synthetic(CANDIDATE, 60000)


def substitute(monkeypatch, results, fail=False):
    from bench import fixed_host as host

    def restore(root, sha, bundle):
        assert sha == CANDIDATE and bundle is None
        for role in ("control", "candidate"):
            (root / role / "frontend").mkdir(parents=True)
        return {"tree": "0" * 40}

    calls = []

    def execute(cmd, cwd, env, log):
        assert env["KRELLBOT_ENABLE_LIVE"] == "0"
        assert "KRELLBOT_HISTORY_PROBES" not in env and "EXCHANGE_SECRET" not in env
        assert Path(env["KRELLBOT_HOME"]).is_dir() and "FakeKeyring" in env["PYTHON_KEYRING_BACKEND"]
        calls.append((cwd.name, cmd))
        if "bench.runner" in cmd:
            path = Path(cmd[3])
            assert path.stem == cwd.name and "--smoke" not in cmd
            with path.open("xb") as stream:
                stream.write(json.dumps(results[int(cwd.name == "candidate")]).encode())
            link = {"artifact_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            log.write_text("[bench-evidence] " + json.dumps(link) + "\n")
            if fail and cwd.name == "candidate":
                raise subprocess.CalledProcessError(1, cmd)

    monkeypatch.setenv("KRELLBOT_HISTORY_PROBES", "unrelated")
    monkeypatch.setenv("EXCHANGE_SECRET", "private")
    monkeypatch.setattr(host, "restore", restore)
    monkeypatch.setattr(host, "execute", execute)
    return calls


def test_collects_two_serial_full_populations_and_identifies_raw_bytes(tmp_path, monkeypatch):
    from bench import fixed_host as host

    out = tmp_path / "evidence"
    calls = substitute(monkeypatch, paired())
    host.run(out, CANDIDATE)
    assert [name for name, _ in calls] == ["control", "frontend", "candidate", "frontend", "control", "candidate"]
    assert calls[-2][1][1:] == ["-m", "bench.runner", str(out / "control.json")]
    assert calls[-1][1][1:] == [
        "-m",
        "bench.runner",
        str(out / "candidate.json"),
        "--against",
        str(out / "control.json"),
    ]
    text = (out / "comparison.json").read_text()
    assert str(tmp_path) not in text and "private" not in text
    report = json.loads(text)
    assert report["mode"] == "fresh" and report["host_confirmation_required"]
    assert report["reduction_pct"] == {"cold": 25, "warm": 25}
    for role in ("control", "candidate"):
        raw = (out / f"{role}.json").read_bytes()
        assert report[role]["artifact_sha256"] == hashlib.sha256(raw).hexdigest()
        assert report[role]["summary"]["cold"]["count"] == 30
        assert report[role]["summary"]["warm"]["p95_detail_ms"] == 245
    with pytest.raises(FileExistsError):
        host.run(out, CANDIDATE)
    assert len(calls) == 6


def test_failure_keeps_each_original_attempt_without_success_report(tmp_path, monkeypatch):
    from bench import fixed_host as host

    out = tmp_path / "failed"
    results = paired()
    substitute(monkeypatch, results, fail=True)
    with pytest.raises(subprocess.CalledProcessError):
        host.run(out, CANDIDATE)
    assert [(out / f"{role}.json").read_bytes() for role in ("control", "candidate")] == [
        json.dumps(result).encode() for result in results
    ]
    assert not (out / "comparison.json").exists()


@pytest.mark.parametrize(
    "fault",
    [
        "workload",
        "revision",
        "machine_sha256",
        "summary",
        "node",
        "pair",
        "selected_bar_ts",
        "stages_ms",
        "first_summary_ms",
        "both_hashes",
        "detail_ms",
        "bottom_ms",
        "run_ms",
        "too_short",
    ],
)
def test_revalidates_identity_stages_and_unchanged_full_gate_even_after_zero_exit(tmp_path, monkeypatch, fault):
    from bench import fixed_host as host

    control, trial = paired()
    if fault in trial:
        trial[fault] = "unexpected"
    elif fault == "both_hashes":
        for row in trial["runs"] + control["runs"]:
            row["fills_sha256"] = "0" * 64
    elif fault in ("detail_ms", "bottom_ms", "run_ms"):
        for row in trial["runs"]:
            row[fault] = {"detail_ms": 250, "bottom_ms": 10000, "run_ms": 60001}[fault]
        trial["summary"] = runner.summary(trial["runs"])
    elif fault == "too_short":
        trial["runs"] = trial["runs"][:-2]
        trial["summary"] = runner.summary(trial["runs"])
    else:
        trial["runs"][0][fault] = False if fault == "pair" else 0
    substitute(monkeypatch, [control, trial])
    with pytest.raises(ValueError):
        host.run(tmp_path / "out", CANDIDATE)
    assert not (tmp_path / "out/comparison.json").exists()


def test_historical_rehearsal_refuses_unpinned_evidence_and_never_executes_it(tmp_path, monkeypatch):
    from bench import fixed_host as host

    saved = tmp_path / "archive.json"
    saved.write_text(json.dumps(paired()[1]))
    calls = substitute(monkeypatch, paired())
    with pytest.raises(ValueError):
        host.run(tmp_path / "out", CANDIDATE, dry_run=saved)
    assert not calls


@pytest.mark.parametrize("invalid", ["HEAD", "19cf7cae", "19cf7caeca5fe41788a93a7069b1444061490a49", "--version"])
def test_requires_explicit_integrated_commit(tmp_path, invalid):
    from bench import fixed_host as host

    with pytest.raises(ValueError):
        host.run(tmp_path / "out", invalid)


def test_pinned_rehearsal_reports_historical_only_and_cannot_execute_tools(tmp_path, monkeypatch):
    from bench import fixed_host as host

    _, trial = paired()
    for row in trial["runs"]:
        row.update(
            run_ms=16000, first_summary_ms=9, stages_ms=dict.fromkeys(row["stages_ms"], 1), bottom_ms=20, middle_ms=10
        )
    trial["summary"] = runner.summary(trial["runs"])
    saved = tmp_path / "archive.json"
    saved.write_text(json.dumps(trial))
    calls = substitute(monkeypatch, paired())
    monkeypatch.setattr(host, "REHEARSAL", CANDIDATE)
    monkeypatch.setattr(host, "ARCHIVE", hashlib.sha256(saved.read_bytes()).hexdigest())
    out = tmp_path / "rehearsal"
    host.run(out, CANDIDATE, dry_run=saved)
    assert not calls
    assert json.loads((out / "comparison.json").read_bytes())["mode"] == "historical-dry-run"
    assert saved.read_bytes() == (out / "candidate.json").read_bytes()
    saved.write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256"):
        host.run(tmp_path / "tampered", CANDIDATE, dry_run=saved)


def test_offline_collection_isolates_home_and_binds_result_to_saved_log(tmp_path, monkeypatch):
    from bench import fixed_host as host

    substitute(monkeypatch, paired())
    run = host.execute

    def change_log(cmd, cwd, env, log):
        assert env["HOME"] == env["KRELLBOT_HOME"]
        run(cmd, cwd, env, log)
        if log.name == "control.log":
            log.write_text('[bench-evidence] {"artifact_sha256":"unexpected"}\n')

    monkeypatch.setattr(host, "execute", change_log)
    with pytest.raises(ValueError, match="log"):
        host.run(tmp_path / "out", CANDIDATE)


def test_collectors_use_private_disposable_role_directories(tmp_path, monkeypatch):
    import os
    import sys

    from bench import fixed_host as host

    substitute(monkeypatch, paired())
    run = host.execute
    seen = {}
    scratch = {}

    def check_temp(cmd, cwd, env, log):
        role = log.name.split("-")[0].split(".")[0]
        home = cwd.parent if cwd.name == "frontend" else cwd
        assert home.name == role
        tmp = Path(env["TMPDIR"])
        assert tmp == Path(env["TEMP"]) == Path(env["TMP"])
        assert tmp.is_relative_to(home.parent) and not tmp.is_relative_to(home)
        assert tmp.is_dir()
        if os.name == "posix":
            assert not tmp.stat().st_mode & 0o077
        assert Path(env["HOME"]).is_relative_to(home.parent)
        assert seen.setdefault(role, (env["HOME"], tmp)) == (env["HOME"], tmp)
        if role not in scratch:
            assert not (tmp / "private-marker").exists()
            (tmp / "private-marker").touch()
            scratch[role] = tmp
        assert (tmp / "private-marker").is_file()
        reported = subprocess.check_output(
            [sys.executable, "-c", "import tempfile; print(tempfile.gettempdir())"], text=True, env=env
        )
        assert Path(reported.strip()).resolve() == tmp
        run(cmd, cwd, env, log)

    monkeypatch.setenv("TEMP", str(tmp_path / "external"))
    monkeypatch.setenv("TMP", str(tmp_path / "external"))
    monkeypatch.setattr(host, "execute", check_temp)
    host.run(tmp_path / "out", CANDIDATE)
    assert scratch.keys() == {"control", "candidate"}
    assert seen["control"][0] != seen["candidate"][0]
    assert scratch["control"] != scratch["candidate"]
    assert all(not path.exists() for path in scratch.values())


def test_incomplete_control_binds_private_log_without_restarting_or_running_candidate(tmp_path, monkeypatch):
    from bench import fixed_host as host

    out = tmp_path / "unusable"
    calls = substitute(monkeypatch, paired())
    run = host.execute
    failed = []

    def interrupt(cmd, cwd, env, log):
        if log.name == "control.log":
            failed.append(cwd)
            log.write_text("private recorded context\n")
            raise subprocess.CalledProcessError(1, cmd)
        run(cmd, cwd, env, log)

    monkeypatch.setattr(host, "execute", interrupt)
    with pytest.raises(subprocess.CalledProcessError):
        host.run(out, CANDIDATE)
    assert len(failed) == 1
    assert len(calls) == 4
    assert not any((out / file).exists() for file in ("comparison.json", "control.json", "candidate.json"))
    record = (out / "failure.json").read_text()
    assert str(tmp_path) not in record and "private" not in record
    assert json.loads(record) == {
        "format": "krellbot.ns20-incomplete.v1",
        "control": host.CONTROL,
        "candidate": CANDIDATE,
        "log": "control.log",
        "log_sha256": hashlib.sha256((out / "control.log").read_bytes()).hexdigest(),
        "returncode": 1,
    }


def test_windows_runtime_root_survives_without_copying_parent_state(tmp_path, monkeypatch):
    from bench import fixed_host as host

    substitute(monkeypatch, paired())
    invoke = host.execute
    system = r"C:\Windows"
    monkeypatch.setenv("SYSTEMROOT", system)
    monkeypatch.setenv("PYTHONHASHSEED", "0")
    monkeypatch.setenv("EXCHANGE_SECRET", "private")
    monkeypatch.setenv("USERPROFILE", "private")
    calls = []

    def check_runtime(cmd, cwd, env, log):
        assert env.get("SYSTEMROOT") == system
        assert "PYTHONHASHSEED" not in env
        assert "USERPROFILE" not in env
        calls.append(log.name)
        invoke(cmd, cwd, env, log)

    monkeypatch.setattr(host, "execute", check_runtime)
    host.run(tmp_path / "out", CANDIDATE)
    assert len(calls) == 6


def test_startup_error_before_log_preserves_original_failure(tmp_path, monkeypatch):
    from bench import fixed_host as host

    substitute(monkeypatch, paired())
    out = tmp_path / "out"
    failure = subprocess.CalledProcessError(1, ["private-command"])
    attempts = []

    def fail_before_logging(cmd, cwd, env, log):
        attempts.append(log.name)
        raise failure

    monkeypatch.setattr(host, "execute", fail_before_logging)
    with pytest.raises(subprocess.CalledProcessError) as raised:
        host.run(out, CANDIDATE)
    assert raised.value is failure
    assert attempts == ["control-uv.log"]
    assert [p.name for p in out.iterdir()] == ["failure.json"]
    raw = (out / "failure.json").read_text()
    assert "private-command" not in raw and str(tmp_path) not in raw
    assert json.loads(raw) == {
        "format": "krellbot.ns20-incomplete.v1",
        "control": host.CONTROL,
        "candidate": CANDIDATE,
        "log": "control-uv.log",
        "log_sha256": None,
        "returncode": 1,
    }


@pytest.mark.parametrize("use_archive", [False, True])
def test_disposable_fetches_cannot_leave_background_maintenance(tmp_path, monkeypatch, use_archive):
    from bench import fixed_host as host

    commands = []
    bundle = tmp_path / "trial.bundle" if use_archive else None
    if bundle is not None:
        bundle.write_bytes(b"example")
        monkeypatch.setattr(host, "BUNDLE", host.checksum(bundle.read_bytes()))

    class ReachedAncestryCheck(Exception):
        pass

    def capture(command, *, cwd, env, text):
        assert cwd == tmp_path / "objects.git"
        assert env["GIT_ALLOW_PROTOCOL"] == "file"
        if command[1] == "merge-base":
            raise ReachedAncestryCheck()
        if command[1] == "fetch":
            commands.append(command)
        return ""

    monkeypatch.setattr(subprocess, "check_output", capture)
    with pytest.raises(ReachedAncestryCheck):
        host.restore(tmp_path, CANDIDATE, bundle)
    assert len(commands) == 2
    assert commands[0][-1] == host.CONTROL + ":refs/heads/control"
    assert commands[1][-1].endswith(":refs/heads/candidate")
    assert all("--no-auto-maintenance" in cmd for cmd in commands)


def test_command_that_cannot_start_still_leaves_a_failure_record(tmp_path, monkeypatch):
    from bench import fixed_host as host

    calls = substitute(monkeypatch, paired())
    run = host.execute
    out = tmp_path / "out"
    missing = FileNotFoundError(2, "No such file or directory", str(tmp_path / "private" / "npm"))

    def cannot_start_npm(cmd, cwd, env, log):
        if log.name == "control-npm.log":
            log.open("xb").close()
            raise missing
        run(cmd, cwd, env, log)

    monkeypatch.setattr(host, "execute", cannot_start_npm)
    with pytest.raises(FileNotFoundError) as raised:
        host.run(out, CANDIDATE)
    assert raised.value is missing
    assert len(calls) == 1
    assert sorted(p.name for p in out.iterdir()) == ["control-npm.log", "failure.json"]
    raw = (out / "failure.json").read_text()
    assert str(tmp_path) not in raw and "npm" not in raw.replace("control-npm.log", "")
    assert json.loads(raw) == {
        "format": "krellbot.ns20-incomplete.v1",
        "control": host.CONTROL,
        "candidate": CANDIDATE,
        "log": "control-npm.log",
        "log_sha256": hashlib.sha256(b"").hexdigest(),
        "returncode": None,
    }
