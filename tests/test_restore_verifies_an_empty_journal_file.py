"""An empty file retains its size and digest through backup and verification."""

from krellbot.storage import home_backup


def test_empty_journal_file_restores_and_verifies(tmp_path):
    source = tmp_path / "source"
    relative = "journal/2026-12-28.jsonl"
    journal = source / relative
    journal.parent.mkdir(parents=True)
    journal.touch()

    archive = tmp_path / "backup.tar.gz"
    manifest = home_backup.create(source, archive, now=1_800_000_000)
    [entry] = [entry for entry in manifest["files"] if entry["path"] == relative]
    assert entry["size"] == 0

    dest = tmp_path / "restored"
    restored = home_backup.restore(archive, dest)
    assert (dest / relative).read_bytes() == b""
    assert home_backup.verify_home(dest, restored) == []

    [restored_entry] = [entry for entry in restored["files"] if entry["path"] == relative]
    for invalid_size in (False, 0.5, None, "unreadable"):
        restored_entry["size"] = invalid_size
        assert home_backup.verify_home(dest, restored) == [f"size mismatch: {relative}"]
    restored_entry["size"] = "0"  # historical integer strings verify too
    assert home_backup.verify_home(dest, restored) == []
    restored_entry["size"] = 0

    (dest / relative).write_bytes(b"x")
    assert home_backup.verify_home(dest, restored) == [f"size mismatch: {relative}"]
