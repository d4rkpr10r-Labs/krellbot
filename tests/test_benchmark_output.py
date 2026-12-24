"""Operator output must retain evidence when the CI workspace has gone away."""

import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from bench import runner, spot_report, tape

PROOFS = ("ordered_event_sha256", "final_ledger_sha256", "receipt_sha256", "fills_sha256")


def run_browser_cli(monkeypatch, path, *options, competing_write=False):
    """Use synthetic observation rows to exercise the real command and file ownership."""
    count = 1 if "--smoke" in options else 30
    rows = [
        dict(
            {key: str(i) * 64 for i, key in enumerate(PROOFS, 1)},
            pair=n,
            state=state,
            browser="fixture-browser",
            node="fixture-node",
            selected_bar_ts="1880000000000",
            detail_close="69.6489",
            run_ms=200,
            middle_ms=30,
            bottom_ms=40,
            detail_ms=170,
        )
        for n in range(count)
        for state in ("cold", "warm")
    ]

    def run(args, **kwargs):
        if "env" in kwargs:
            raw = Path(kwargs["env"]["KRELLBOT_BENCH_RESULTS"])
            raw.write_text("".join(json.dumps(r) + "\n" for r in rows))
            if competing_write:
                path.write_bytes(b"other session")

    monkeypatch.setattr(sys, "argv", ["bench.runner", str(path), *options])
    monkeypatch.setattr(runner, "subprocess", SimpleNamespace(run=run, check_output=lambda *_a, **_k: "a" * 40))
    runner.main()


def check_line(stdout, path):
    assert str(path) not in stdout
    line = next((line for line in stdout.splitlines() if line.startswith("[bench-evidence] ")), None)
    assert line is not None
    link = json.loads(line.split(" ", 1)[1])
    doc = json.loads(path.read_bytes())
    timed = doc.get("timing", doc)
    row = timed["runs"][0]
    assert link["format"] == "krellbot.benchmark-output.v1"
    assert link["workload"] == timed.get("workload", row.get("workload_sha256"))
    assert link["revision"] == doc["revision"]
    assert link["artifact_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert link["machine_sha256"] == runner.digest(timed["machine"])
    assert link["count"] == len(timed["runs"])
    assert all(link[k] == row[k] for k in PROOFS)
    return link


@pytest.mark.parametrize("options", [(), ("--smoke",)])
def test_runner_preserves_last_summary_and_logs_recoverable_smoke(tmp_path, monkeypatch, capsys, options):
    path = tmp_path / "run.json"
    run_browser_cli(monkeypatch, path, *options)
    stdout = capsys.readouterr().out
    assert json.loads(stdout.splitlines()[-1]) == json.loads(path.read_bytes())["summary"]
    link = check_line(stdout, path)
    if options:
        assert (json.dumps(link["document"], indent=2) + "\n").encode() == path.read_bytes()
    else:
        assert "document" not in link


def test_failed_comparison_keeps_its_evidence(tmp_path, monkeypatch, capsys):
    reference, candidate = tmp_path / "reference.json", tmp_path / "candidate.json"
    run_browser_cli(monkeypatch, reference)
    capsys.readouterr()
    with pytest.raises(ValueError, match="25%"):
        run_browser_cli(monkeypatch, candidate, "--against", str(reference))
    assert check_line(capsys.readouterr().out, candidate)["count"] == 60


def test_existing_or_racing_output_never_loses_its_bytes(monkeypatch, tmp_path):
    path = tmp_path / "run.json"
    path.write_bytes(b"existing")
    with pytest.raises(SystemExit):
        run_browser_cli(monkeypatch, path, "--smoke")
    assert path.read_bytes() == b"existing"
    other = tmp_path / "other.json"
    with pytest.raises(FileExistsError):
        run_browser_cli(monkeypatch, other, "--smoke", competing_write=True)
    assert other.read_bytes() == b"other session"


@pytest.mark.parametrize("wrapped", [False, True])
def test_direct_and_combined_spot_output_name_the_same_domains(wrapped, monkeypatch, tmp_path, capsys):
    path = tmp_path / "spot.json"
    if wrapped:
        monkeypatch.setattr(spot_report, "revision", lambda: "a" * 40)
        spot_report.write(path)
    else:
        monkeypatch.setattr(sys, "argv", ["bench.tape", str(path)])
        monkeypatch.setattr(tape, "subprocess", SimpleNamespace(check_output=lambda *_a, **_k: "a" * 40))
        tape.main()
    stdout = capsys.readouterr().out
    assert check_line(stdout, path)["count"] == 30
    if not wrapped:
        assert stdout.splitlines()[-1].startswith("30 verified simulations")


@pytest.mark.parametrize("wrapped", [False, True])
def test_a_broken_link_is_refused_before_measuring(wrapped, monkeypatch, tmp_path):
    target, path = tmp_path / "elsewhere.json", tmp_path / "spot.json"
    try:
        path.symlink_to(target)
    except OSError:
        pytest.skip("symlinks unavailable")
    measured = []
    monkeypatch.setattr(tape, "report", lambda *args: measured.append(args))
    monkeypatch.setattr(spot_report, "report", lambda: measured.append(()))
    monkeypatch.setattr(sys, "argv", ["bench.tape", str(path)])
    with pytest.raises(FileExistsError if wrapped else SystemExit):
        spot_report.write(path) if wrapped else tape.main()
    assert not measured
    assert path.is_symlink() and not target.exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["spot.json"]
