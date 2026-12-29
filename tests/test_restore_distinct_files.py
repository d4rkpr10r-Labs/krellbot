"""Every restored file needs its own destination on the staging filesystem."""

import hashlib
import json
import tarfile

import pytest

from krellbot.storage import home_backup
from tests.test_home_restore_failure_receipt import _restore


def _archive(path, names):
    rows = []
    with tarfile.open(path, "w:gz") as archive:
        for n, name in enumerate(names):
            data = f"note {n}".encode()
            rows.append({"path": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
            home_backup._add_member(archive, f"files/{name}", data)
        manifest = {"schema": home_backup.ARCHIVE_SCHEMA, "created_at": 1700000400, "files": rows}
        home_backup._add_member(archive, "manifest.json", json.dumps(manifest).encode())


@pytest.mark.parametrize("reverse", [False, True])
def test_two_records_naming_the_same_file_refuse_preview_in_either_order(home, tmp_path, reverse):
    names = ["packs/note.txt", "packs/./note.txt"]
    archive = tmp_path / "notes.tar.gz"
    _archive(archive, names[::-1] if reverse else names)
    target = tmp_path / "target"
    target.mkdir()
    status, body = _restore(home, target, archive.read_bytes())
    assert status == 400
    assert body["code"] == "archive_corrupt"
    assert not body["fence_engaged"]
    assert not list(target.iterdir())


def test_restore_respects_native_filename_identity_without_folding_distinct_names(tmp_path):
    probe = tmp_path / "note.txt"
    probe.write_bytes(b"check")
    names = ["packs/note.txt", "packs/NOTE.txt"]
    archive = tmp_path / "notes.tar.gz"
    _archive(archive, names)
    target = tmp_path / "target"
    if (tmp_path / "NOTE.txt").exists():
        with pytest.raises(home_backup.BackupError) as error:
            home_backup.restore(archive, target)
        assert error.value.code == "archive_corrupt"
        assert not target.exists()
    else:
        home_backup.restore(archive, target)
        assert [(target / name).read_bytes() for name in names] == [b"note 0", b"note 1"]
