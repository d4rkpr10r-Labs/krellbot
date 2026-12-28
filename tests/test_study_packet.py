"""Moderator workflow with invented values only. No participants or live data."""

import csv
import json
from pathlib import Path

import pytest

from scripts import competitive_trial, comprehension, study_packet


def read_sheet(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def rewrite(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def packet(tmp_path, kit):
    root = tmp_path / kit
    study_packet.main(["prepare", kit, str(root)])
    rows = read_sheet(root / "keys.csv")
    for index, row in enumerate(rows):
        for name in ("version", "start", "decision", "execution", "consequence"):
            row[name] = f"test {index}"
        row["result_sha256"] = f"{index:064x}"
        row["lawful"] = row["checked"] = "yes"
    rewrite(root / "keys.csv", rows)
    if kit == "competitive":
        setup = competitive_trial.template()
        setup["krellbot_build"] = "synthetic fixture"
        for slot, candidates in competitive_trial.TOOLS.items():
            setup["slots"][slot] = {
                "tool": candidates[-1],
                "version": "fixture",
                "start": "fixture",
                "card": "synthetic",
                "key": ["one", "two", "three"],
            }
        (root / competitive_trial.SETUP).write_text(json.dumps(setup), encoding="utf-8")
    return root


def synthetic_files(root, module):
    for code in module.CODES:
        attempts = []
        for task in module.order(code):
            attempt = {"elapsed_ms": 1000, "unaided": True, "parts": [True] * 3}
            if module is competitive_trial:
                attempt["slot"], attempt["tool"] = task
                if attempt["tool"] == "krellbot":
                    attempt["elapsed_ms"] = 750
            else:
                attempt["path"] = task
            attempts.append(attempt)
        record = {"code": code, "protocol": module.VERSION, "consented": True, "attempts": attempts}
        if module is competitive_trial:
            record["setup"] = comprehension.digest(module.load_setup(root))
        record["digest"] = comprehension.digest(record)
        (root / f"{code}.json").write_text(json.dumps(record), encoding="utf-8")


@pytest.mark.parametrize(
    "kit,module,n_keys", [("comprehension", comprehension, 3), ("competitive", competitive_trial, 12)]
)
def test_blank_and_reconstructed_scores_follow_every_original_assignment(tmp_path, capsys, kit, module, n_keys):
    root = packet(tmp_path, kit)
    assert len(read_sheet(root / "keys.csv")) == n_keys
    blank = read_sheet(root / "scores.csv")
    expected = [(code, study_packet.task_name(module, task)) for code in module.CODES for task in module.order(code)]
    assert [(a["code"], a["task"]) for a in blank] == expected
    assert all(not a["elapsed_ms"] and not a["unaided"] and not a["part3"] for a in blank)
    with pytest.raises(SystemExit):
        study_packet.main(["prepare", kit, str(root)])
    synthetic_files(root, module)
    args = ["report", kit, str(root)]
    with pytest.raises(SystemExit):
        study_packet.main(args)
    capsys.readouterr()
    study_packet.main([*args, "--verified", "--sheet"])
    done = list(csv.DictReader(capsys.readouterr().out.splitlines()))
    assert [(a["code"], a["task"]) for a in done] == expected
    assert all(a["unaided"] == a["part1"] == a["part2"] == a["part3"] == "yes" for a in done)
    study_packet.main([*args, "--verified"])
    text = capsys.readouterr().out
    assert "P01" not in text and "test 1" not in text and str(root) not in text
    assert json.loads(text)["passed"] is True


@pytest.mark.parametrize(
    "fault", ["missing", "wrong_code", "unavailable", "no_key", "wrong_form", "extra", "duplicate", "changed_setup"]
)
def test_unverified_input_or_withdrawal_withholds_the_entire_trial(tmp_path, capsys, fault):
    root = packet(tmp_path, "competitive")
    synthetic_files(root, competitive_trial)
    keys = read_sheet(root / "keys.csv")
    if fault == "missing":
        (root / "P02.json").unlink()
    elif fault == "wrong_code":
        (root / "P01.json").write_bytes((root / "P02.json").read_bytes())
    elif fault == "unavailable":
        keys[1]["lawful"] = "no"
    elif fault == "no_key":
        keys[-1]["execution"] = ""
    elif fault == "wrong_form":
        keys[2]["task"] = keys[0]["task"]
    elif fault == "extra":
        (root / "copy.json").write_text("{}")
    elif fault == "changed_setup":
        setup_file = root / competitive_trial.SETUP
        setup = comprehension.read(setup_file)
        setup["krellbot_build"] = "changed"
        setup_file.write_text(json.dumps(setup), encoding="utf-8")
    else:
        keys.append(keys[0])
    rewrite(root / "keys.csv", keys)
    capsys.readouterr()
    with pytest.raises(SystemExit):
        study_packet.main(["report", "competitive", str(root), "--verified"])
    assert not capsys.readouterr().out


def test_assisted_and_boundary_failures_stay_in_results(tmp_path, capsys):
    root = packet(tmp_path, "comprehension")
    synthetic_files(root, comprehension)
    faults = [{"elapsed_ms": 300_000}, {"unaided": False}, {"parts": [True, False, True]}]
    for n, fault in enumerate(faults, 1):
        dest = root / f"P{n:02d}.json"
        record = comprehension.read(dest)
        task = next(a for a in record["attempts"] if a["path"] == "spot")
        task.update(fault)
        record["digest"] = comprehension.digest(record)
        dest.write_text(json.dumps(record), encoding="utf-8")
    capsys.readouterr()
    study_packet.main(["report", "comprehension", str(root), "--verified"])
    result = json.loads(capsys.readouterr().out)
    assert result["counts"] == {"spot": 7, "kalshi": 10, "polymarket": 10}
    assert not result["passed"]
    assert result["paths"]["spot"]["unaided_correct_parts"] == [9, 8, 9]
    assert result["venue_first"] == {"spot": 0, "kalshi": 5, "polymarket": 5}
    assert result["paths"]["spot"]["at_or_over_5_minutes"] == 1
    assert result["paths"]["spot"]["mistimed"] == 0


def test_refuses_repo_storage_and_never_starts_a_clock_before_key_review(tmp_path, monkeypatch):
    with pytest.raises(SystemExit):
        study_packet.main(["prepare", "comprehension", str(Path(__file__).parent / "responses")])
    root = tmp_path / "private"
    study_packet.main(["prepare", "comprehension", str(root)])
    monkeypatch.setattr("builtins.input", lambda text: pytest.fail("asked to begin with no key"))
    with pytest.raises(SystemExit):
        study_packet.main(["collect", "comprehension", str(root), "P01"])


def test_declining_a_prepared_session_does_not_save(tmp_path, monkeypatch):
    root = packet(tmp_path, "competitive")
    monkeypatch.setattr("builtins.input", lambda text: "decline")
    study_packet.main(["collect", "competitive", str(root), "P01"])
    assert [p.name for p in root.glob("*.json")] == [competitive_trial.SETUP]


def test_synthetic_run_creates_no_sessions_and_no_reusable_report(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("builtins.input", lambda text: pytest.fail("requested consent on a dry run"))
    study_packet.main(["dry-run"])
    out = capsys.readouterr().out
    assert "0 participants" in out and "synthetic" in out and "passed" not in out and "P01" not in out
    assert not list(tmp_path.iterdir())


def test_preflight_rejects_same_native_result_for_both_forms(tmp_path):
    root = packet(tmp_path, "competitive")
    keys = read_sheet(root / "keys.csv")
    first = next(row for row in keys if row["task"].endswith("/A"))
    second = next(row for row in keys if row["task"] == first["task"][:-1] + "B")
    second["result_sha256"] = first["result_sha256"]
    rewrite(root / "keys.csv", keys)
    with pytest.raises(SystemExit):
        study_packet.main(["check", "competitive", str(root)])


def test_no_mutually_correct_pairs_cannot_generate_a_time_advantage(tmp_path, capsys):
    root = packet(tmp_path, "competitive")
    synthetic_files(root, competitive_trial)
    for code in competitive_trial.CODES:
        path = root / f"{code}.json"
        record = comprehension.read(path)
        for task in record["attempts"]:
            if task["slot"] == "homerun":
                task["unaided"] = False
        record["digest"] = comprehension.digest(record)
        path.write_text(json.dumps(record), encoding="utf-8")
    capsys.readouterr()
    study_packet.main(["report", "competitive", str(root), "--verified"])
    data = json.loads(capsys.readouterr().out)
    assert not data["passed"]
    assert data["comparisons"]["homerun"]["both_correct_reduction_pct"] is None
    assert data["comparisons"]["jesse-or-freqtrade"]["both_correct_reduction_pct"] == 25
    assert data["comparisons"]["bot-for-kalshi"]["full_reduction_pct"] == 25


def test_competitive_preflight_refuses_an_unfinished_scored_setup(tmp_path):
    root = packet(tmp_path, "competitive")
    setup = competitive_trial.template()
    (root / competitive_trial.SETUP).write_text(json.dumps(setup), encoding="utf-8")
    with pytest.raises(SystemExit):
        study_packet.main(["check", "competitive", str(root)])


def test_the_packet_reports_the_official_and_stricter_verdicts_separately(tmp_path, capsys):
    root = packet(tmp_path, "competitive")
    synthetic_files(root, competitive_trial)
    # The competitor misses seven tasks, but takes the same time on the shared correct tasks.
    for index, code in enumerate(competitive_trial.CODES):
        path = root / f"{code}.json"
        row = comprehension.read(path)
        for task in row["attempts"]:
            if task["slot"] == "homerun" and task["tool"] == "competitor" and index > 4:
                task["parts"] = [False] * 3
            if task["slot"] == "homerun" and task["tool"] == "krellbot" and index <= 4:
                task["elapsed_ms"] = 1000
        row["digest"] = comprehension.digest(row)
        path.write_text(json.dumps(row), encoding="utf-8")
    capsys.readouterr()
    study_packet.main(["report", "competitive", str(root), "--verified"])
    report = json.loads(capsys.readouterr().out)
    assert report["protocol_passed"] is True
    assert report["passed"] is False
    assert report["comparisons"]["homerun"]["both_correct_reduction_pct"] == 0
