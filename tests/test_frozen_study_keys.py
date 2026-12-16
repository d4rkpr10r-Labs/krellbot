"""Local synthetic moderator records only."""

import json
from hashlib import sha256

import pytest

from scripts import competitive_trial, comprehension, study_packet
from tests.test_study_packet import packet, read_sheet, rewrite, synthetic_files


def prepare_inputs(root):
    directory = root / "evidence"
    directory.mkdir()
    keys = read_sheet(root / "keys.csv")
    for n, key in enumerate(keys, start=1):
        data = f"synthetic record {n}".encode()
        (directory / f"{n:02}").write_bytes(data)
        key["result_sha256"] = sha256(data).hexdigest()
    rewrite(root / "keys.csv", keys)
    return directory


@pytest.mark.parametrize("study", ["comprehension", "competitive"])
@pytest.mark.parametrize("change", ["key", "start", "evidence", "missing", "replace_both", "digest", "wording"])
def test_protocol_change_refuses_recheck_timer_and_both_reports(tmp_path, monkeypatch, capsys, study, change):
    kit = study_packet.KITS[study]
    root = packet(tmp_path, study)
    directory = prepare_inputs(root)
    args = [study, str(root)]
    study_packet.main(["check", *args])
    study_packet.main(["check", *args])
    capsys.readouterr()
    keys = read_sheet(root / "keys.csv")
    if change == "key":
        keys[0]["decision"] = "changed"
    elif change == "start":
        keys[0]["start"] = "different build"
    elif change == "missing":
        (directory / "01").unlink()
    elif change == "wording":
        if study == "comprehension":
            monkeypatch.setattr(comprehension, "card", lambda task: "different wording")
        else:
            monkeypatch.setattr(competitive_trial, "EVENT", "different wording")
    elif change == "digest":
        keys[0]["result_sha256"] = sha256(b"alternate").hexdigest()
        directory.rename(root / "hidden")
    else:
        (directory / "01").write_bytes(b"alternate")
        if change == "replace_both":
            keys[0]["result_sha256"] = sha256(b"alternate").hexdigest()
    rewrite(root / "keys.csv", keys)
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("started a timer with changed evidence"))
    with pytest.raises(SystemExit):
        study_packet.main(["check", *args])
    with pytest.raises(SystemExit):
        study_packet.main(["collect", *args, "P01"])
    synthetic_files(root, kit)
    for extra in [[], ["--sheet"]]:
        with pytest.raises(SystemExit):
            study_packet.main(["report", *args, "--verified", *extra])
    captured = capsys.readouterr()
    assert not captured.out and str(root) not in captured.err and "alternate" not in captured.err


@pytest.mark.parametrize("fault", ["empty", "mismatch", "extra", "hardlink", "symlink", "linked_key"])
def test_bad_local_capture_cannot_be_frozen(tmp_path, fault):
    root = packet(tmp_path, "competitive")
    directory = prepare_inputs(root)
    first = directory / "01"
    if fault == "empty":
        first.write_bytes(b"")
        keys = read_sheet(root / "keys.csv")
        keys[0]["result_sha256"] = sha256(b"").hexdigest()
        rewrite(root / "keys.csv", keys)
    elif fault == "mismatch":
        first.write_bytes(b"wrong")
    elif fault == "extra":
        (directory / "13").write_bytes(b"unexpected")
    elif fault == "linked_key":
        (tmp_path / "link").hardlink_to(root / "keys.csv")
    elif fault == "symlink":
        moved = first.rename(tmp_path / "private")
        first.symlink_to(moved)
    else:
        (tmp_path / "link").hardlink_to(first)
    with pytest.raises(SystemExit):
        study_packet.main(["check", "competitive", str(root)])
    assert not (root / ".study-protocol").exists()


@pytest.mark.parametrize("native", [True, False])
def test_collector_binds_the_packet_without_writing_any_grades_on_decline(tmp_path, monkeypatch, capsys, native):
    root = packet(tmp_path, "competitive")
    if native:
        prepare_inputs(root)
    args = ["competitive", str(root)]
    monkeypatch.setattr("builtins.input", lambda _: "no")
    study_packet.main(["collect", *args, "P01"])
    assert not list(root.glob("*.json"))
    frozen = root / ".study-protocol" / "identity.sha256"
    data = frozen.read_text()
    assert len(data.strip()) == 64 and "test" not in data
    synthetic_files(root, competitive_trial)
    capsys.readouterr()
    study_packet.main(["report", *args, "--verified"])
    result = json.loads(capsys.readouterr().out)
    assert result["passed"] and result["n"] == 10
    assert result["preflight"] == ("native-files" if native else "key-sheet")
    frozen.unlink()
    with pytest.raises(SystemExit):
        study_packet.main(["report", *args, "--verified"])


def test_legacy_verified_files_cannot_be_frozen_retroactively(tmp_path, capsys):
    root = packet(tmp_path, "comprehension")
    synthetic_files(root, comprehension)
    args = ["comprehension", str(root)]
    with pytest.raises(SystemExit):
        study_packet.main(["check", *args])
    with pytest.raises(SystemExit):
        study_packet.main(["report", *args, "--verified"])
    with pytest.raises(SystemExit):
        study_packet.main(["report", *args, "--legacy-v1"])
    study_packet.main(["report", *args, "--verified", "--legacy-v1"])
    assert json.loads(capsys.readouterr().out)["preflight"] == "manual-v1"


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("lost", ["hidden-folder", "receipt"])
def test_partial_copy_does_not_downgrade_a_frozen_study_to_legacy(tmp_path, native, lost):
    root = packet(tmp_path, "comprehension")
    if native:
        prepare_inputs(root)
    args = ["comprehension", str(root)]
    study_packet.main(["check", *args])
    synthetic_files(root, comprehension)
    if lost == "hidden-folder":
        (root / ".study-protocol").rename(tmp_path / "hidden")
        if native:
            (root / "evidence").rename(tmp_path / "hidden-evidence")
    else:
        (root / "protocol.txt").unlink()
    with pytest.raises(SystemExit):
        study_packet.main(["report", *args, "--verified"])


@pytest.mark.parametrize("study", ["comprehension", "competitive"])
@pytest.mark.parametrize("native", [False, True])
def test_missing_original_freeze_withholds_both_reports(tmp_path, capsys, monkeypatch, study, native):
    root = packet(tmp_path, study)
    if native:
        prepare_inputs(root)
    kit = study_packet.KITS[study]
    args = [study, str(root)]
    answers = iter(["consent", "save"] * len(comprehension.CODES))
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    monkeypatch.setattr(
        kit,
        "attempt",
        lambda path, prompt: {"path": path, "elapsed_ms": 500, "unaided": True, "parts": [True] * 3},
    )
    for code in comprehension.CODES:
        study_packet.main(["collect", *args, code])
    capsys.readouterr()
    report = ["report", *args, "--verified"]
    study_packet.main(report)
    assert json.loads(capsys.readouterr().out)["preflight"] == ("native-files" if native else "key-sheet")
    with pytest.raises(SystemExit):
        study_packet.main([*report, "--legacy-v1"])
    (root / ".study-protocol").rename(tmp_path / "hidden")
    (root / "protocol.txt").unlink()
    if native:
        (root / "evidence").rename(tmp_path / "original-evidence")
    for fmt in ([], ["--sheet"]):
        with pytest.raises(SystemExit):
            study_packet.main([*report, *fmt])
        assert capsys.readouterr().out == ""
