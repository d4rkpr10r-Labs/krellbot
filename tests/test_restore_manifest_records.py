"""An ambiguous inventory must fail in preview, before any restored files are installed."""

import io
import json
import tarfile

import pytest

from krellbot.storage import home_backup
from tests.test_home_restore_failure_receipt import _restore
from tests.test_home_restore_fence_honesty import _seed_source


def _rewrite(payload, change):
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
        members = [(m.name, archive.extractfile(m).read()) for m in archive]
    manifest = json.loads(members[0][1])
    files = manifest["files"]
    if change == "extra":
        files.append(None)
    elif change == "unhashable":
        files[0]["path"] = []
    elif change == "size":
        files[0]["size"] += 0.5
    elif change == "duplicate":
        files.append(dict(files[0], size=123456))
    elif change == "member":
        members.append(members[1])
    elif change == "manifest":
        members.append(members[0])
    elif change == "reverse":
        files.reverse()
    members[0] = ("manifest.json", json.dumps(manifest).encode())
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as archive:
        for name, data in members:
            home_backup._add_member(archive, name, data)
    return out.getvalue()


@pytest.mark.parametrize("change", ["extra", "unhashable", "size", "duplicate", "member", "manifest"])
def test_invalid_inventory_refused_before_restore_and_corrected_copy_still_works(home, tmp_path, change):
    source = tmp_path / "source-home"
    _seed_source(source)
    # Verify both byte sequences on every host, independent of native text-mode newlines.
    (source / "packs/lf.txt").write_bytes(b"restore-me\n")
    (source / "packs/crlf.txt").write_bytes(b"restore-me\r\n")
    archive = tmp_path / "original.tar.gz"
    home_backup.create(source, archive, now=1_700_000_400)
    original = archive.read_bytes()
    target = tmp_path / "target"
    target.mkdir()
    status, body = _restore(home, target, _rewrite(original, change))
    assert status == 400
    assert body["code"] == "archive_corrupt"
    assert "untouched" in body["message"]
    assert not body["fence_engaged"]
    assert not list(target.iterdir())

    corrected = tmp_path / "corrected.tar.gz"
    corrected.write_bytes(_rewrite(original, "reverse"))
    home_backup.restore(corrected, target)
    assert (target / "packs/note.txt").read_bytes() == (source / "packs/note.txt").read_bytes()
    assert (target / "packs/lf.txt").read_bytes() == b"restore-me\n"
    assert (target / "packs/crlf.txt").read_bytes() == b"restore-me\r\n"
