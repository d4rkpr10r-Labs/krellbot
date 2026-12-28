"""Damaged cache bytes never become catalogue metadata or crash its readers."""

import pytest

from krellbot import license


@pytest.mark.parametrize(
    "raw",
    [
        b"\xff",
        b'{"catalogue_version":"1","packs":{}}',
        b'{"catalogue_version":"1","packs":[null]}',
        b"[" * 10000 + b"0" + b"]" * 10000,
    ],
    ids=["invalid-utf8", "non-list-packs", "non-object-entry", "excessive-nesting"],
)
def test_damaged_catalogue_cache_is_absent_without_changing_the_file(home, raw):
    path = license.catalogue_cache_path(home)
    path.parent.mkdir(parents=True)
    path.write_bytes(raw)

    assert license.read_catalogue_cache(home) is None
    assert path.read_bytes() == raw

    valid = {"catalogue_version": "1", "packs": [{"id": "starter", "tier": "free", "permissions": []}]}
    license.write_catalogue_cache(home, valid)
    assert license.read_catalogue_cache(home) == valid
