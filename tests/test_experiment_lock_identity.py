"""The build's own dependency lock identifies both editable and packaged experiments."""

import hashlib
from pathlib import Path

import pytest

from krellbot.research import experiment_manifest as manifest
from tests.test_f03_freeze_shell import _add_data_entries, _build_args_kwargs, _load_freeze_module


@pytest.mark.parametrize("packaged", [False, True])
def test_engine_identity_canonicalizes_only_checkout_newlines_and_tracks_dependency_changes(tmp_path, packaged):
    root = tmp_path / ("site-packages" if packaged else "src")
    module = root / "krellbot/research/experiment_manifest.py"
    module.parent.mkdir(parents=True)
    module.touch()
    lock = module.with_name("uv.lock") if packaged else tmp_path / "uv.lock"
    with pytest.raises(ValueError):
        manifest.dependency_digest(module)
    original = b'version = 1\n[[package]]\nname = "krellbot"\n'
    lock.write_bytes(original)
    digest = manifest.dependency_digest(module)
    assert digest == hashlib.sha256(original).hexdigest()
    lock.write_bytes(original.replace(b"\n", b"\r\n"))
    assert manifest.dependency_digest(module) == digest
    updated = original + b'[[package]]\nname = "websockets"\nversion = "16.0"\n'
    lock.write_bytes(updated)
    assert manifest.dependency_digest(module) == hashlib.sha256(updated).hexdigest() != digest


def test_source_checkout_uses_its_own_lock_over_a_stray_copy(tmp_path):
    module = tmp_path / "src/krellbot/research/experiment_manifest.py"
    module.parent.mkdir(parents=True)
    module.touch()
    module.with_name("uv.lock").write_bytes(b"stale = true\n")
    checkout = tmp_path / "uv.lock"
    checkout.write_bytes(b"version = 1\n")
    assert manifest.dependency_digest(module) == hashlib.sha256(b"version = 1\n").hexdigest()
    checkout.unlink()
    with pytest.raises(ValueError):
        manifest.dependency_digest(module)


def test_packaged_experiments_bundle_actual_release_lock_and_git_keeps_lf():
    root = Path(__file__).parents[1]
    assert "uv.lock text eol=lf" in (root / ".gitattributes").read_text().splitlines()
    args = _load_freeze_module()._build_args(**_build_args_kwargs())
    pairs = [(Path(a), Path(b)) for a, b in _add_data_entries(args)]
    assert (root / "uv.lock", Path("krellbot/research")) in pairs
    assert '"uv.lock" = "krellbot/research/uv.lock"' in (root / "pyproject.toml").read_text()
