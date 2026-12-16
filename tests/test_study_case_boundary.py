"""Case verification must reject extra folders and shared answer directories."""

import os

import pytest

from scripts import study_cases


def test_unexpected_directory_in_participant_material_is_not_verified(tmp_path):
    root = tmp_path / "cases"
    study_cases.main(["prepare", str(root)])
    extra = root / "participant" / "answers"
    extra.mkdir()
    with pytest.raises(SystemExit) as rejected:
        study_cases.main(["verify", str(root)])
    assert rejected.value.code == 1
    assert extra.is_dir()


def test_case_directory_privacy_after_transfer(tmp_path):
    root = tmp_path / "cases"
    study_cases.main(["prepare", str(root)])
    if os.name == "posix":
        root.chmod(0o755)
        with pytest.raises(SystemExit) as rejected:
            study_cases.main(["verify", str(root)])
        assert rejected.value.code == 1
        assert root.stat().st_mode & 0o077
        root.chmod(0o700)
    study_cases.main(["verify", str(root)])
    assert (root / "moderator" / "answers.csv").is_file()
