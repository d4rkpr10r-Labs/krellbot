"""Escaping JSON text must not make a prohibited marker portable."""

import hashlib
import io
import json
import tarfile

import pytest

from krellbot.storage import home_backup


def _escape(text):
    return "".join(f"\\u{ord(c):04X}" for c in text)


@pytest.mark.parametrize(
    "marker",
    [
        r"\u006b\u0062_live_" + "a" * 20,
        "kb_live_" + "b" * 19 + r"\u0030",
        _escape("kb_live_" + "C" * 20),
        _escape("-----BEGIN " + "OPENSSH PRIVATE KEY-----"),
    ],
)
def test_export_refuses_escaped_markers_without_altering_the_source_or_previous_backup(tmp_path, marker):
    home = tmp_path / "home"
    home.mkdir()
    wallet = home / "wallet.json"
    raw = ('{"note":"' + marker + '"}').encode()
    wallet.write_bytes(raw)
    out = tmp_path / "backup.tar.gz"
    out.write_bytes(b"previous")
    with pytest.raises(home_backup.BackupError) as error:
        home_backup.create(home, out, now=100)
    assert error.value.code == "secret_detected"
    assert str(error.value) == "wallet.json"
    assert out.read_bytes() == b"previous"
    assert wallet.read_bytes() == raw


def test_restore_refuses_an_escaped_marker_before_publishing_any_files(tmp_path):
    archive = tmp_path / "old.tar.gz"
    data = ('{"note":"' + _escape("kb_live_" + "X" * 20) + '"}\n').encode()
    entry = {"path": "journal/day.jsonl", "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    manifest = json.dumps({"schema": "1", "files": [entry]}).encode()
    with tarfile.open(archive, "w:gz") as tar:
        for name, content in [("manifest.json", manifest), ("files/" + entry["path"], data)]:
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    target = tmp_path / "destination"
    with pytest.raises(home_backup.BackupError) as error:
        home_backup.restore(archive, target)
    assert error.value.code == "secret_detected"
    assert not target.exists()


def test_harmless_escapes_and_short_tokens_round_trip_verbatim(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    data = ('{"name":"\\u00e9","note":"' + _escape("kb_live_" + "A" * 19) + '"}').encode()
    (home / "wallet.json").write_bytes(data)
    out = tmp_path / "backup.tar.gz"
    home_backup.create(home, out, now=100)
    target = tmp_path / "restored"
    home_backup.restore(out, target)
    assert (target / "wallet.json").read_bytes() == data


def test_literal_backslash_is_not_a_unicode_escape():
    literal = json.dumps({"note": r"\u006b" + "b_live_" + "A" * 20}).encode()
    assert not home_backup._detect_secret(literal)


def test_an_earlier_duplicate_json_field_is_still_scanned():
    data = ('{"note":"' + _escape("kb_live_" + "A" * 20) + '","note":"safe"}').encode()
    assert home_backup._detect_secret(data)
