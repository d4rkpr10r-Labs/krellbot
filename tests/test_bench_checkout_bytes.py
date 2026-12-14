"""A Windows checkout must deliver the same bytes that the fixed-host runner verifies."""

import hashlib
import subprocess
from pathlib import Path

import pytest

from bench import fixed_host

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("conversion", ["true", "false", "input"])
def test_git_checkout_preserves_the_reviewed_control_and_external_archive(tmp_path, conversion):
    def git(*args, source=None):
        return subprocess.check_output(
            ["git", "-c", f"core.autocrlf={conversion}", "-c", "core.attributesFile=", *args],
            cwd=tmp_path,
            input=source,
        )

    git("init", "--quiet")
    original = (ROOT / "bench/baseline.json").read_bytes()
    assert hashlib.sha256(original).hexdigest() == fixed_host.BASELINE
    files = {
        "bench/baseline.json": original,
        "docs/n1/measurements/10f154fd.json": b'{\n  "sample": 1\n}\n',
        "ordinary.txt": b"normal\ntext\n",
    }
    rules = ROOT / ".gitattributes"
    if rules.exists():
        files[".gitattributes"] = rules.read_bytes()
    # Populate the index without the platform's input-side transformations.
    for path, data in files.items():
        oid = git("hash-object", "-w", "--stdin", source=data).decode().strip()
        git("update-index", "--add", "--cacheinfo", "100644", oid, path)
    git("checkout-index", "--all")
    for name in ("bench/baseline.json", "docs/n1/measurements/10f154fd.json"):
        checked_out = tmp_path / name
        digest = hashlib.sha256(files[name]).hexdigest()
        assert fixed_host.pinned(checked_out, digest) == files[name]
        checked_out.write_bytes(files[name] + b" ")
        with pytest.raises(ValueError, match="SHA-256"):
            fixed_host.pinned(checked_out, digest)
    if conversion == "true":
        assert (tmp_path / "ordinary.txt").read_bytes() == b"normal\r\ntext\r\n"


def test_every_compared_observer_reaches_a_crlf_machine_byte_for_byte(tmp_path):
    def git(*args, source=None):
        return subprocess.check_output(
            ["git", "-c", "core.autocrlf=true", "-c", "core.attributesFile=", *args],
            cwd=tmp_path,
            input=source,
        )

    git("init", "--quiet")
    paths = (".gitattributes", *fixed_host.OBSERVERS)
    for name in paths:
        oid = git("hash-object", "-w", "--stdin", source=(ROOT / name).read_bytes()).decode().strip()
        git("update-index", "--add", "--cacheinfo", "100644", oid, name)
    git("checkout-index", "--all")
    for name in fixed_host.OBSERVERS:
        assert (tmp_path / name).read_bytes() == (ROOT / name).read_bytes(), name
        assert b"\r\n" not in (tmp_path / name).read_bytes(), name
